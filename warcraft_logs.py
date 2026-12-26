"""Optional, public-only Warcraft Logs v2 client and control-center configuration."""
import base64
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import abort, flash, g, redirect, request, url_for

from security import audit
from database import begin_consistent_read

TOKEN_URL = "https://www.warcraftlogs.com/oauth/token"
API_URL = "https://www.warcraftlogs.com/api/v2/client"
CONFIG_KEY = "warcraft_logs"
# Onyxia's Forever zone is independently documented on the official website.
FOREVER_PROBE_ZONE = 3001
QUOTA_FIELDS = "rateLimitData { limitPerHour pointsSpentThisHour pointsResetIn }"
PROBE = "query ForeverProbe($code: String!) { " + QUOTA_FIELDS + " reportData { report(code: $code, allowUnlisted: false) { code visibility zone { id name } } } }"
MAX_RESPONSE = 2 * 1024 * 1024
# Keep untrusted JSON quota numbers within an interoperable, bounded range.
MAX_QUOTA_POINTS = (1 << 53) - 1


class WarcraftLogsError(Exception):
    """Only fixed, non-sensitive error codes may cross the client boundary."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_json(url, auth, body, content_type):
    # Fixed endpoints, no redirects, bounded responses, no response body in errors.
    if url not in (TOKEN_URL, API_URL):
        raise WarcraftLogsError("endpoint")
    req = Request(url, data=body, headers={
        "Authorization": auth, "Accept": "application/json",
        "Content-Type": content_type, "User-Agent": "Guildwatch/WarcraftLogs",
    }, method="POST")
    try:
        with build_opener(NoRedirect()).open(req, timeout=8) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise WarcraftLogsError("response_size")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise WarcraftLogsError("response")
        return data
    except HTTPError as exc:
        code = exc.code
        exc.close()
        raise WarcraftLogsError("unauthorized" if code == 401 else
                               "rate_limit" if code == 429 else "http") from None
    except (OSError, URLError, ValueError):
        raise WarcraftLogsError("network_or_response") from None


def config(db):
    row = db.execute("SELECT value FROM portal_config WHERE name=%s", (CONFIG_KEY,)).fetchone()
    return json.loads(row[0]) if row else dict(enabled=False, client="", secret="", verified_at=0)


def public_config(cfg):
    return dict(enabled=bool(cfg["enabled"]), client=cfg["client"],
                has_secret=bool(cfg["secret"]), verified_at=cfg.get("verified_at", 0))


def validate_credentials(client, secret):
    if not re.fullmatch(r"[!-~]{1,256}", client) or ":" in client:
        raise WarcraftLogsError("credentials")
    if not re.fullmatch(r"[!-~]{1,512}", secret):
        raise WarcraftLogsError("credentials")


class Client:
    """Short-lived server-side client; tokens are never persisted or serialized."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.token = ""
        self.expires = 0
        self.blocked_until = 0

    def _access_token(self):
        if not self.cfg.get("enabled"):
            raise WarcraftLogsError("disabled")
        if time.monotonic() < self.blocked_until:
            raise WarcraftLogsError("rate_limit")
        if self.token and time.monotonic() < self.expires:
            return self.token
        validate_credentials(self.cfg["client"], self.cfg["secret"])
        basic = base64.b64encode((self.cfg["client"] + ":" + self.cfg["secret"]).encode()).decode("ascii")
        data = post_json(TOKEN_URL, "Basic " + basic, b"grant_type=client_credentials",
                         "application/x-www-form-urlencoded")
        token, expires = data.get("access_token"), data.get("expires_in")
        if (not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token)
                or type(expires) is not int or expires <= 0):
            raise WarcraftLogsError("token")
        self.token = token
        self.expires = time.monotonic() + max(0, min(expires, 86400) - 30)
        return token

    def query(self, query, variables):
        if not self.cfg.get("enabled"):
            raise WarcraftLogsError("disabled")
        if time.monotonic() < self.blocked_until:
            raise WarcraftLogsError("rate_limit")
        body = json.dumps(dict(query=query, variables=variables)).encode()
        for attempt in range(2):
            try:
                payload = post_json(API_URL, "Bearer " + self._access_token(), body, "application/json")
                break
            except WarcraftLogsError as exc:
                if str(exc) == "unauthorized" and attempt == 0:
                    self.token = ""
                    self.expires = 0
                    continue
                if str(exc) == "rate_limit":
                    self.blocked_until = time.monotonic() + 3600
                raise
        data = payload.get("data")
        if not isinstance(data, dict):
            raise WarcraftLogsError("graphql")
        quota = data.get("rateLimitData")
        if not isinstance(quota, dict):
            raise WarcraftLogsError("quota")
        limit, used, reset = (quota.get(k) for k in ("limitPerHour", "pointsSpentThisHour", "pointsResetIn"))
        if (type(limit) is not int or not 0 < limit <= MAX_QUOTA_POINTS
                or type(reset) is not int or not 0 <= reset <= 3600
                or type(used) not in (int, float) or not 0 <= used <= MAX_QUOTA_POINTS):
            raise WarcraftLogsError("quota")
        if used >= limit * .9:
            self.blocked_until = time.monotonic() + max(1, reset)
        if payload.get("errors"):
            raise WarcraftLogsError("graphql")
        return data

    def verify_forever(self, code):
        if not re.fullmatch(r"[A-Za-z0-9]{16}", code):
            raise WarcraftLogsError("report_code")
        data = self.query(PROBE, {"code": code})
        container = data.get("reportData")
        report = container.get("report") if isinstance(container, dict) else None
        if not isinstance(report, dict) or report.get("code") != code or report.get("visibility") != "public":
            raise WarcraftLogsError("public_report_required")
        zone = report.get("zone")
        if not isinstance(zone, dict) or zone.get("id") != FOREVER_PROBE_ZONE:
            raise WarcraftLogsError("forever_onyxia_required")
        return True


def install(bp, connect, rate, write_user, session_record):
    @bp.post("/admin/warcraft-logs")
    @bp.post("/settings/admin/warcraft-logs")
    def warcraft_logs_settings():
        if not g.site_id or not g.user or not g.user["admin"]:
            abort(403)
        rate("warcraft-logs-admin", 6, 600)
        with connect() as db:
            begin_consistent_read(db)
            user=session_record(db)
            if not user or not user["admin"]:abort(403)
            site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
            if not site or site[0]!=g.site_id:abort(409)
            previous = config(db)
        client = request.form.get("wcl_client", "").strip()
        secret = request.form.get("wcl_secret", "") or (previous["secret"] if client == previous["client"] else "")
        enabled = request.form.get("wcl_enabled") == "1"
        candidate = dict(client=client, secret=secret, enabled=enabled, verified_at=0)
        try:
            if enabled:
                validate_credentials(client, secret)
                Client(candidate).verify_forever(request.form.get("wcl_report", "").strip())
                candidate["verified_at"] = int(time.time())
            elif client or secret:
                validate_credentials(client, secret)
        except WarcraftLogsError as exc:
            from diagnostics import record
            with connect() as db:
                user=write_user(db)
                if not user["admin"]:abort(403)
                site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
                if not site or site[0]!=g.site_id or config(db)!=previous:abort(409)
                record(db,g.site_id,"wcl_probe","error")
            # The prior settings are preserved, including when a rotation fails.
            flash("Warcraft Logs: " + ("Test fehlgeschlagen: " if g.ui_language == "de" else "Test failed: ") + {
                "credentials": "Client ID / Secret",
                "report_code": "Forever Onyxia report code",
                "public_report_required": "Public report required",
                "forever_onyxia_required": "Forever Onyxia report required",
                "rate_limit": "API rate limit",
            }.get(str(exc), "API unavailable or credentials rejected"))
            return redirect(url_for("portal.admin_section", section="warcraft-logs", _anchor="warcraft-logs"))
        with connect() as db:
            user = write_user(db)
            if not user["admin"]:
                abort(403)
            site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
            if not site or site[0]!=g.site_id or config(db) != previous:
                abort(409)
            db.execute("INSERT INTO portal_config VALUES (%s,%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                       (CONFIG_KEY, json.dumps(candidate)))
            audit(db, user["id"], "warcraft_logs.settings", g.site_id)
            from diagnostics import record
            record(db,g.site_id,"wcl_probe","ok" if enabled else "disabled")
        flash("Warcraft Logs: " + ("Gespeichert." if g.ui_language == "de" else "Saved."))
        return redirect(url_for("portal.admin_section", section="warcraft-logs", _anchor="warcraft-logs"))
