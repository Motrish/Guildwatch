# Controlled AH basis release and isolated target acceptance (#229)

**Code integration only.** Default `GUILDWATCH_AH_BASE_READY=0` keeps the hard lock, no AH worker thread, no AH routes and HTTP 409 on activation requests. Only the exact value `1` on both web and worker makes the reviewed basis activation available, without activating AH or importing history. A separate admin review/confirmation issues a revision- and context-bound v2 receipt. Version-1 receipts and enabled-only flags cannot activate the release. AI and news require a separate release and are blocked even if stored optional settings have a matching receipt. Rank/Tracker/Release locks are unchanged. New installations default to 30-minute capture; existing settings are unchanged.

## Before readiness: isolated target host only

Use a dedicated staging Compose project with separate empty PostgreSQL/volumes, test Blizzard credentials and approved Forever EU PvE Alliance test guild. Verify exact reviewed checkout/build SHA, no production mounts, proxy/HTTPS and isolated test identities. Check `git rev-parse HEAD`, `docker compose ps`, authenticated system diagnostics and /health; confirm PostgreSQL and ordinary worker jobs healthy. Do not dump Compose config, environment or credentials.

The following read-only check on the locked staging build reports only state, no IDs, secret values or hashes, and performs no external calls. Run in both app containers (replace SERVICE with guildwatch, then worker).

```sh
docker compose exec -T SERVICE python - <<'PY'
import json
from database import application_backend
from auctionhouse import settings
from worker_service import worker_mode
with application_backend() as backend, backend.connect() as db:
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    value = settings.load(db)
    context, blocker = settings.activation_context(db)
    receipt_present = db.execute("SELECT 1 FROM portal_config WHERE name=%s", (settings.RECEIPT,)).fetchone() is not None
    status = dict(
        runtime_ready=settings.RUNTIME_READY,
        optional_ready=settings.OPTIONAL_RUNTIME_READY,
        enabled=value["enabled"], provider_none=value["provider"]=="none",
        key_present=bool(value["ai_key"]), model_present=bool(value["model"]),
        news_enabled=value["news_enabled"], receipt_present=receipt_present,
        revision=value["revision"], poll_minutes=value["poll_minutes"],
        context_blocker=blocker, external_worker=worker_mode()=="external",
        ah_jobs=db.execute("SELECT count(*) FROM worker_jobs WHERE name LIKE 'ah-%'").fetchone()[0],
        pending_item_jobs=db.execute("SELECT count(*) FROM ah_item_jobs WHERE state='pending'").fetchone()[0],
    )
    print(json.dumps(status, sort_keys=True))
    assert not any(status[k] for k in ("runtime_ready","optional_ready","enabled","key_present","model_present","news_enabled","receipt_present","ah_jobs","pending_item_jobs"))
    assert status["provider_none"] and status["external_worker"] and blocker is None
PY
```

Record UTC time, SHA, two redacted outputs, health/worker screenshots, environment isolation and UI state in #229. Any failure is a blocker; do not bypass by editing database rows or forging receipts. The context check verifies credential syntax, not API reachability or worker health. Re-run the [isolated Blizzard transport probe](AUCTIONHOUSE_LIVE_ACCEPTANCE.md) with dedicated test credentials and verify freshness and timely Ingame price comparison. No optional AI/news probe is required for basis acceptance.

## Isolated enablement after target evidence and operator decision

Only on staging: set `GUILDWATCH_AH_BASE_READY=1` in the project .env; recreate web and worker together with `docker compose up -d --build guildwatch worker`. Do not modify the production host. Verify both report readiness true, optional readiness false, stored enabled false, no receipt and no AH jobs. Authenticated AH pages and history must remain unavailable before activation. In admin AH settings save disabled with provider none, key empty, news disabled and 30-minute interval; reload. Verify preflight eligibility, valid CSRF, revision and explicit confirmation. Activate via GUI only. Verify a fresh receipt, no anonymous/nonmember access, and rejection of forged/expired/stale confirmations and attempted optional activation.

Observe at least two scheduled captures and the current source timestamps, market eu:2:111, credible prices/recipe costs, member-only scope and unchanged core worker health. Verify no optional jobs or paid requests, no unexpected market/credential/429 errors. Record redacted evidence in #229. Shared API budget and backoff may delay capture.

## Metadata jobs and shared budget

A local exhausted Blizzard background budget is a scheduling deferral, not an upstream failure or a missing item. The affected AH job retains its previous success/failure history, is marked deferred in task diagnostics and may retry after 60 seconds. A real transport or activation error aborts the metadata batch without writing a negative cache entry for the failed item. Completed items remain committed; the shared budget is unchanged. Upstream 404 responses that the adapter explicitly interprets as absent still use the existing negative-cache interval. Older empty visual cache rows from a previous build are not deleted or rewritten; they remain eligible for their original retry interval (up to one day). Validate the fixed behavior on a fresh isolated fixture or after that interval, not by modifying production data.

## Disable and rollback

Disable AH via admin settings first; verify receipt removal and pages/work stop. If necessary also disable the module. Inspect worker logs without secrets, allow in-flight requests to finish, verify no new AH work and core health. Set `GUILDWATCH_AH_BASE_READY=0` and recreate web/worker together to restore the hard lock. If GUI cannot be used, restore hard lock first; before any later readiness change, clear stale enabled state via the disabled admin form and reconfirm no receipt. Do not toggle readiness back on with a valid previously authorized receipt: it would resume its earlier reviewed configuration. No data deletion, migration or history import is required.

Production deployment and activation are separate operator decisions. Keep #229 open until actual isolated host evidence and applicable rollout acceptance are documented; do not enable paid features as part of this release. No claim of live acceptance is made by CI or this runbook.
