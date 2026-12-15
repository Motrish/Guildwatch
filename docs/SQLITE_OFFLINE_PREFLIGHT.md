# Phase 3: Offline migration preflight (Issue #172)

This draft implements only the source-side preflight and consistent backup.
No target connection, data import or cutover is enabled.

## Isolated verification

Use a disposable source copy and a private output directory. Stop all writers
(web, bot, worker and updater) before a final cutover backup. The SQLite backup
API captures a consistent committed snapshot, including WAL; a read-only
preflight does not certify that writers are stopped.

```sh
python scripts/sqlite_migration_preflight.py /isolated/calendar.db
python scripts/sqlite_migration_preflight.py /isolated/calendar.db --backup /isolated/backup.db
python scripts/sqlite_migration_preflight.py /isolated/backup.db
```

Compare table names, column order, row counts, typed row hashes and SQLite
sequence metadata. Output contains no raw row values, but backup and manifest
remain sensitive; store in a restricted directory. A failed integrity or FK
check aborts and does not leave a new backup. Existing targets are never
overwritten. The manifest includes duplicate rows, NULLs, Unicode and BLOBs.

Remaining: explicit PostgreSQL table/column mapping (including binary logo),
target-empty verification, import transaction and sequence reset, canonical
cross-engine parity, fault injection and isolated restore including real
application workflows, measured RPO/RTO, cutover and rollback runbook.
After new PostgreSQL writes, restoring an old SQLite snapshot is not a
lossless rollback. No production migration without operator approval.
