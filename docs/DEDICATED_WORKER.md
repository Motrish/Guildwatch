# Phase 4: dedicated background worker (draft, #173)

Default remains embedded. The isolated SQLite test deployment can enable the
external worker with the optional compose.worker.yaml overlay. Do not deploy
this draft to production. PostgreSQL application activation is still gated by
#171; the lease table needs a registered versioned PostgreSQL migration.

The worker reserves named periodic jobs in the database with an atomic
conditional UPSERT. Lease credentials fence renewals/completion and are never
exposed by status(). Expired leases may be taken over, failures back off
20/40/80/160/300 seconds, and a separate heartbeat renews active work. SIGTERM
stops new work and allows the current call to finish. Network calls are outside
database transactions. Existing API budgets, cooldowns and idempotent raid
series materialization remain necessary: a lease cannot undo network work
already in progress after expiry.

Jobs: raid series, Armory, item/recipe/quest catalog refresh. Gunicorn does not
start embedded Armory/raid-series threads when external mode is selected.
Outstanding: migrate remaining on-demand catalog refreshes and future Logs
imports, wire diagnostic status and staleness to the UI, native schema version,
application integration/Compose failure and recovery tests, dual-engine
acceptance, and operator approval before production cutover.
