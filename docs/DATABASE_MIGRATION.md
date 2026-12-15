# Database migration contract (#170–#176)

Guildwatch uses SQLite by default and supports an explicitly configured PostgreSQL backend. The web app and bot share the same schema and use process-local connection pools. An isolated deployment can enable the dedicated worker. PostgreSQL upgrades apply versioned schema changes only. The offline data importer is a separate operator action.

## Porting inventory
Run `python scripts/sql_inventory.py` from checkout. It enumerates SQLite-specific patterns and SQL callsites across application modules and scripts; dynamic SQL needs manual review. Treat the report as a checklist, not proof of semantic equivalence.

| SQLite construct | Required port |
|---|---|
| ? bindings / sqlite3.Row | native %s bindings / explicit row contract; no string substitution |
| INSERT OR REPLACE | explicit conflict target, preserve FK and delete semantics |
| INSERT OR IGNORE | explicit ON CONFLICT DO NOTHING; do not hide other constraint errors |
| BEGIN IMMEDIATE | lock aggregate rows before read/modify/write; consistent ordering |
| COLLATE NOCASE | preserve existing ASCII equality semantics, audit Unicode collisions before migration |
| rowid, LIMIT -1 | explicit primary keys, deterministic ordering, OFFSET |
| PRAGMA, sqlite_master, executescript | versioned native DDL, information_schema |
| lastrowid | INSERT RETURNING |
| json_each | native JSON/array functions; retain payload fidelity |
| sqlite3 exceptions | explicit backend exception handling and rollback |

## Transaction contracts
Raid signup, plan and series mutate shared snapshot aggregates: lock guild/snapshot row first, then event/signup rows; atomic revision, ledger and snapshot updates. OAuth single-use state, setup tokens and budgets need atomic conditional updates or row locks. Worker leases and Discord dedup use unique constraints, conditional claims, short transactions; never hold locks across network I/O. Privacy deletion and role changes must retain atomicity. Validate each contract with two independent connections and failure injection. Pool belongs to process, bounded checkout and connect timeout, no implicit retry or fallback. Schema migrations use ordered versions and transactional advisory locking. Existing SQLite upgrades stay intact until #171.

## Release gates
#171 ports all application SQL and schema, introduces Compose service and full dual-engine tests. #172 migrates a read-only consistent backup with checksums and verified rollback. #173 separates worker; #175 optimizes SQL/HTTP/JS/CSS. #174 optional cache after measured baseline; no authorization or durable data cached as authority. #176 requires reproducible load/restore evidence and explicit operator approval before production cutover.
