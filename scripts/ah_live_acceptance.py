"""Operator-only, opt-in AH transport acceptance (not installed in the app image).

Default prints the plan; no DB connection, worker, activation, or credential read.
Live checks use dedicated test credentials, fixed destinations, no automatic retry.
"""
import argparse
import json
import os
import re
import stat
import sys
import time
from datetime import datetime, timedelta, timezone

from auctionhouse import settings
from auctionhouse.blizzard import Blizzard
from auctionhouse.catalog import load_catalog
from auctionhouse.config import Settings
from auctionhouse.http import TransportError, json_request
from auctionhouse.item_visuals import forever_icon_url
from auctionhouse.news import forum_posts, hotfix_post
from auctionhouse.statistics import summarize

MARKET = "Forever:EU:PvE:Alliance"
IDENTITY = ("eu", 2, 111, "alliance")
SAMPLE_ITEM = 13444
MAX_AI_TOKENS = 128


class ProbeError(RuntimeError):
    pass


def require_locked():
    if settings.RUNTIME_READY is not False or settings.DEFAULT["enabled"] is not False:
        raise ProbeError("QA requires the existing activation lock and disabled default")
    if settings.MARKETS.get(MARKET) != IDENTITY:
        raise ProbeError("Supported market changed; review QA before executing")


def no_database():
    raise ProbeError("Database access forbidden in isolated transport QA")


def read_credentials(path, keys):
    """Use owner-only POSIX files, no symlinks, no dotenv or production settings."""
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ProbeError("Use a POSIX host with owner-only credential files")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ProbeError("Credential file must be regular, owned by caller and mode 0600 or stricter")
            raw = handle.read(8193)
        if len(raw) > 8192:
            raise ProbeError("Credential file exceeds size limit")
        def unique_pairs(pairs):
            result = {}
            for k, v in pairs:
                if k in result:
                    raise ProbeError("Duplicate credential field")
                result[k] = v
            return result
        values = json.loads(raw, object_pairs_hook=unique_pairs)
    except (OSError, ValueError, UnicodeError):
        raise ProbeError("Cannot read valid protected credential JSON") from None
    if not isinstance(values, dict) or set(values) != set(keys) or any(
        not isinstance(v, str) or not v or not v.isascii() or any(not 33 <= ord(c) <= 126 for c in v)
        for v in values.values()
    ):
        raise ProbeError("Missing or invalid credential fields")
    return values


class IsolatedBlizzard(Blizzard):
    """Exercise the production parser and authenticating adapter without any DB."""
    def __init__(self, cfg, item_id):
        super().__init__(cfg)
        base = f"/data/wow/ruleset/{cfg.ruleset}/auctions"
        self.allowed = {
            (base + "/", "dynamic", None),
            (f"{base}/{cfg.house}", "dynamic", None),
            (f"{base}/{cfg.house}/commodities", "dynamic", None),
            (f"/data/wow/item/{item_id}", "static", "de_DE"),
            (f"/data/wow/item/{item_id}", "static", "en_GB"),
            (f"/data/wow/media/item/{item_id}", "static", "de_DE"),
        }
        self.calls = []
        self.auth_attempts = 0

    def authenticate(self):
        require_locked()
        if not self.token or time.monotonic() >= self.expires:
            if self.auth_attempts:
                raise ProbeError("OAuth retry/refresh forbidden in one-shot QA")
            self.auth_attempts += 1
        return super().authenticate()

    def get(self, path, namespace="dynamic", locale=None):
        require_locked()
        descriptor = (path, namespace, locale)
        # item_visual reads German metadata once more, then its media resource.
        allowed_count = 2 if path.startswith("/data/wow/item/") and locale == "de_DE" else 1
        if descriptor not in self.allowed or len(self.calls) >= 7 or self.calls.count(descriptor) >= allowed_count:
            raise ProbeError("Unexpected or repeated Blizzard probe request")
        self.calls.append(descriptor)
        return super().get(path, namespace, locale)


def utc_now():
    return datetime.now(timezone.utc)


def check_blizzard(credentials, item_id, catalog):
    cfg = Settings(no_database, *IDENTITY, blizzard_id=credentials["client_id"],
                   blizzard_secret=credentials["client_secret"], activation_check=require_locked)
    client = IsolatedBlizzard(cfg, item_id)
    offers, source_at = client.fetch(catalog)
    observed = utc_now()
    if source_at and source_at > observed + timedelta(minutes=5):
        raise ProbeError("Source timestamp is implausibly in the future")
    sample = summarize([o for o in offers if o.item_id == item_id])
    # Missing static Forever metadata is possible. Record fallback review rather
    # than claiming complete localization/media success.
    names = {locale: bool(client.item_name(item_id, locale)) for locale in ("de_DE", "en_GB")}
    icon, tooltip = client.item_visual(item_id, "de_DE")
    require_locked()
    return {
        "status": "review_required",
        "market": cfg.market,
        "index_house_faction_verified": client.validated,
        "observed_at_utc": observed.isoformat(),
        "source_at_utc": source_at.isoformat() if source_at else None,
        "freshness_verified": bool(source_at and observed-timedelta(hours=2) <= source_at),
        "tracked_items_with_offers": len({o.item_id for o in offers}),
        "tracked_listings": len(offers),
        "item_id": item_id,
        "sample_minimum_copper": sample["minimum"],
        "sample_market_copper": sample["market"],
        "sample_units": sample["units"],
        "localized_name_present": names,
        "validated_media_url_present": bool(icon),
        "media_status": client.item_media_status,
        "pinned_icon_available": bool(forever_icon_url(item_id)),
        "tooltip_present": bool(tooltip and (tooltip.get("lines") or tooltip.get("quality"))),
        "data_requests": len(client.calls),
        "oauth_attempts": client.auth_attempts,
        "manual_market_comparison_required": True,
    }


def check_news():
    budget = 0
    def guard():
        nonlocal budget
        require_locked()
        if budget >= 26:
            raise ProbeError("Public source request budget reached")
        budget += 1
    # The production collectors themselves fetch only official content.
    forum = forum_posts(guard)
    hotfix = hotfix_post(guard)
    require_locked()
    return {"status": "review_required" if not forum or not hotfix else "transport_pass",
            "forum_staff_records": len(forum), "hotfix_records": len(hotfix),
            "request_attempts": budget, "body_or_post_ids_logged": False}


def check_ai(credentials):
    # Deliberately separate from the production spend()/DB path. Validate
    # transport only with a fixed synthetic payload and an explicit token cap.
    from auctionhouse.ai import ENDPOINTS, completion_cap
    cfg = Settings(no_database, *IDENTITY, provider=credentials["provider"], model=credentials["model"],
                   ai_key=credentials["api_key"], activation_check=require_locked)
    if not cfg.ai_enabled or cfg.provider not in ENDPOINTS:
        raise ProbeError("Select one supported AI provider and model")
    body = {"model": cfg.model, "messages": [
        {"role": "system", "content": "Return only a JSON object with the key ok and boolean value true."},
        {"role": "user", "content": "Synthetic transport test. No game or user data."}],
        **completion_cap(cfg.provider, MAX_AI_TOKENS), "stream": False}
    require_locked()
    doc, _ = json_request(ENDPOINTS[cfg.provider], headers={"Authorization": "Bearer " + cfg.ai_key,
                           "Content-Type": "application/json"}, data=json.dumps(body).encode(), limit=1024*1024, timeout=60)
    require_locked()
    # Never print arbitrary model replies, metadata, or untrusted provider errors.
    try:
        content = doc["choices"][0]["message"]["content"]
        if not isinstance(content, str) or len(content) > 1000:
            raise ValueError()
        answer = json.loads(content)
        if not isinstance(answer, dict) or set(answer) != {"ok"} or answer["ok"] is not True:
            raise ValueError()
    except (ValueError, KeyError, TypeError, IndexError):
        raise ProbeError("Synthetic AI response did not match JSON contract") from None
    return {"status": "transport_pass", "provider": cfg.provider, "requests": 1,
            "requested_output_token_cap": MAX_AI_TOKENS, "synthetic_only": True,
            "production_budget_and_model_review_required": True}


def plan():
    require_locked()
    return {"status": "plan_only", "market": MARKET, "activation_locked": True,
            "runtime_enabled": False, "database_access": False,
            "checks": {"blizzard": "one OAuth plus at most seven fixed data requests; manual in-game comparison",
                       "news": "at most 26 public source requests",
                       "ai": "optional; one synthetic completion with explicit paid consent and output cap"},
            "activation_authorized": False}


def error_category(exc):
    # TransportError has fixed, locally controlled messages, but do not expose
    # arbitrary exception text (which may contain input, credentials or URLs).
    if isinstance(exc, TransportError):
        value = str(exc)
        if re.fullmatch(r"Upstream HTTP [1-5][0-9]{2}", value):
            return value
        return "upstream_transport_or_validation_error"
    if isinstance(exc, ProbeError):
        return "probe_precondition_or_response_failed"
    return "unexpected_or_invalid_response"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", choices=("plan", "blizzard", "news", "ai"), default="plan")
    parser.add_argument("--execute", action="store_true", help="Explicitly authorize one bounded upstream probe")
    parser.add_argument("--credentials-file", help="Dedicated test credential JSON; never production environment or DSN")
    parser.add_argument("--sample-item", type=int, default=SAMPLE_ITEM, help="Pinned catalog item for in-game comparison")
    parser.add_argument("--allow-paid-ai", action="store_true", help="Explicit operator consent to one potentially billable completion")
    a = parser.parse_args(argv)
    try:
        result = plan()
        if a.check == "plan":
            if a.execute or a.credentials_file or a.allow_paid_ai:
                raise ProbeError("Plan must not be combined with live or credential flags")
        elif not a.execute:
            raise ProbeError("A live check requires --execute")
        elif a.check == "blizzard":
            if not a.credentials_file or a.allow_paid_ai:
                raise ProbeError("Blizzard requires dedicated test credentials")
            catalog = load_catalog()
            if a.sample_item not in catalog:
                raise ProbeError("Sample item not in the pinned catalog")
            result = check_blizzard(read_credentials(a.credentials_file, ("client_id", "client_secret")), a.sample_item, catalog)
        elif a.check == "news":
            if a.credentials_file or a.allow_paid_ai:
                raise ProbeError("News does not require credentials or paid consent")
            result = check_news()
        elif a.check == "ai":
            if not a.credentials_file or not a.allow_paid_ai:
                raise ProbeError("AI requires an explicit paid-operation opt-in and dedicated test credentials")
            result = check_ai(read_credentials(a.credentials_file, ("provider", "model", "api_key")))
        require_locked()
        print(json.dumps({**result, "check": a.check, "activation_authorized": False}, ensure_ascii=False, sort_keys=True))
        # Review-required evidence deliberately must not be mistaken for acceptance.
        return 2 if result["status"] == "review_required" else 0
    except Exception as exc:
        print(json.dumps({"status": "failed", "check": a.check, "reason": error_category(exc),
                          "activation_authorized": False}, sort_keys=True))
        return 1


if __name__ == "__main__":
    sys.exit(main())
