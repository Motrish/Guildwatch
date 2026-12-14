# Phase 2 (#171): incremental PostgreSQL port

This first PR introduces an isolated PostgreSQL Compose service and ports dashboard layout CRUD. The application startup gate remains closed, because full schema, authorization and transaction parity are not yet established. Do not start the live app against this database. No migration from SQLite is performed.

For local development create a random password file outside the repository with restrictive permissions and set GUILDWATCH_POSTGRES_PASSWORD_FILE to its absolute path. Run docker compose -p guildwatch-pg-dev -f compose.postgres.yaml up -d. No host port is published. Stop with down (without -v). The test workflow separately provisions an ephemeral PostgreSQL server.

## Next increments
- Versioned complete native schema, migration order, bigint timestamps and identity sequences, explicit case-insensitive key semantics and constraints.
- Port remaining startup/bootstrap and read/write SQL in portal, authentication, Discord, Armory, calendar, privacy and catalogs; no blanket regex translation. Replace row_factory/exception contracts explicitly. Review SQLite-only scripts separately.
- Preserve write serialization: lock guild aggregate before snapshot mutation, atomically consume OAuth state and enforce budget; concurrent tests for raid signup and series.
- Integrate web/bot with process-local pooling and external DSN/secret file; production gate remains until full parity and operator approval.
- Dual-engine full application tests, EXPLAIN and measured resource/latency comparison, fresh install and upgrade checks.
