# PostgreSQL application backend

Guildwatch uses SQLite by default. To run a fresh PostgreSQL installation in a separate Compose project, create two secret files outside the checkout. The first file contains the PostgreSQL password. The second contains a libpq connection URL such as `postgresql://guildwatch:<encoded-password>@postgres/guildwatch`. Restrict access to both files and make them readable by the containers that mount them. The application container runs as UID 10001.

```sh
export GUILDWATCH_POSTGRES_PASSWORD_FILE=/absolute/path/postgres-password
export GUILDWATCH_POSTGRES_URL_FILE=/absolute/path/postgres-url
export GUILDWATCH_BIND_ADDRESS=127.0.0.1
export GUILDWATCH_BIND_PORT=8081
docker compose -p guildwatch-pg-dev -f compose.yaml -f compose.postgres.yaml -f compose.postgres-app.yaml up -d --build guildwatch
```

Add `--profile discord` before `up` and omit the final `guildwatch` argument to start the Discord bot too. PostgreSQL uses an internal network, a persistent volume, a health check, two CPUs and a 1 GiB memory limit. The web service and bot each retain their 512 MiB limits. Two Gunicorn workers and one bot process use up to 12 pooled database connections at the default four per process. Configure `GUILDWATCH_DB_POOL_SIZE` from 1 to 16 per process when needed.

For an external server, set `GUILDWATCH_DB_BACKEND=postgresql` and mount `GUILDWATCH_DATABASE_URL_FILE` into each service, or supply `GUILDWATCH_DATABASE_URL` through the process environment. Use `sslmode=verify-full` with a trusted CA when the server is reached over a remote network. Set one connection option per process. Start Gunicorn without `--preload`, so each worker creates its own pool after fork.

The web process and bot apply the same transactional schema migrations before opening the application. Repeated starts preserve portal settings and the Flask session key. PostgreSQL stores the uploaded logo in a separate `BYTEA` table. Fresh SQLite and PostgreSQL use the same application interfaces and enforce the same ASCII case-folding semantics for the primary guild and account lookups.

CI runs the existing SQLite suite and the application suites on PostgreSQL, including Battle.net fixture login, Discord guest signups, privacy, public and personal feeds, role checks and raid planning. Native tests cover repeated bootstrap, schema upgrade and concurrent signup, publish and raid-series operations.

The health endpoint bypasses account loading and independently probes the configured backend. Database connectivity or pool exhaustion returns a non-cacheable HTTP 503 without rendering database-dependent templates. CI includes a real PostgreSQL outage/restart test, persists a probe through the restart, checks for unintended SQLite creation, runs native roster/Armory background fixture tests and exercises the responsive Chromium suite on both engines. These added checks require successful CI before release.

## Query-plan and logging checks

The native PostgreSQL query-plan test creates a fresh isolated schema, seeds 5,000 synthetic rows per access pattern and runs ANALYZE and EXPLAIN (FORMAT JSON) without disabling sequential scans. It checks index use and returned row counts for the ASCII-folded snapshot lookup, per-event signup query, session lookup and Armory section lookup. CI prints the selected index names; no production latency estimate is inferred. Background raid/Discord failure logs use exception categories instead of raw database/API error details. Full throughput and production-resource evaluation remain part of #175/#176.
