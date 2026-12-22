# Discord raid board reconciliation (#246)

Committed Web and Discord account/guest signup changes enqueue a PostgreSQL
LISTEN/NOTIFY wakeup in the existing write transaction. PostgreSQL discards
notifications on rollback and coalesces identical notifications within a single
commit. The payload contains only the guild and event IDs; participant names,
notes, Discord/account IDs and credentials are never included. No-op responses
do not announce a change. The shared signup service covers status, role/spec,
withdrawals, and private-note changes; the public board never reads the note.

The single bot maintains one additional dedicated database connection using its
existing credentials, independent of the bounded query pool. The listener
reconnects with a five-second delay on errors. A bounded 256-key in-memory set
debounces notifications for 500 ms, grouping by guild and event. The normal
60-second reconciliation remains authoritative for missed notifications,
restart, configuration and event changes, rate limits and outages. Targeted
and periodic writes share a lock and re-read current configuration/visibility
before selecting board messages. Existing fingerprint and publication checks
remain in place; no additional Discord privileges or external cache.

No new configuration flag, migration or activation permission is introduced.
Synthetic regression tests exercise native commit/rollback, no-op/unauthorized
responses and private notes, grouping, serialization and retry fallback.
Existing independent live Discord integration/permissions acceptance (#42)
remains a separate issue.
