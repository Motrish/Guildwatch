# PostgreSQL installation

Run `docker compose up -d --build` from the checkout. The single Compose file starts PostgreSQL 17, the web application and the dedicated worker. Optionally add `--profile discord` before `up`. Continue with [HTTPS and Battle.net setup](INSTALLATION.md). Use a new Compose project for an independent installation. No existing records are imported.

| Volume | Purpose |
|---|---|
| pgdata | PostgreSQL cluster |
| db_secrets | Random administrator and application passwords, accessible only in the database container |
| app_connection | Generated connection URL mounted read-only into the application containers |
| assets | Downloaded game assets |

Keep the project name and the matching database and secrets volumes together. If credentials are missing for an initialized cluster, startup stops. Retain the matching secrets; Guildwatch does not provide integrated backup or restoration. The database publishes no host port. The application role owns its database and has no cluster administration privileges.

Outside Compose, supply exactly one of `GUILDWATCH_DATABASE_URL_FILE` or `GUILDWATCH_DATABASE_URL` to each process. Use a private secret file in preference to a literal URL. Provide a database owned by the application role. Set `GUILDWATCH_ASSET_DIR` to a writable directory (default /data). `GUILDWATCH_DB_POOL_SIZE` controls connections per process (1–16, default 4). Include web workers, background jobs and optional bot processes in the connection budget.

Versioned SQL under `migrations/postgresql` runs under a transaction-scoped advisory lock. Inconsistent schema history stops initialization. The health endpoint reports HTTP 503 when the database is unavailable.

## Local tests

Use a disposable PostgreSQL database named `guildwatch_test` owned by the test user. Set `GUILDWATCH_TEST_POSTGRES_DSN` in the test environment. Set `GUILDWATCH_TEST_CACHE_URL` to a disposable Valkey instance for cache integration coverage.

    python -m pip install -r requirements.txt -r requirements-cache.txt playwright
    python -m playwright install chromium
    python tests/postgres_application.py
    python tests/postgres_application.py --browser

The runner creates isolated schemas and removes them after use. CI also exercises the Compose lifecycle, legacy status-mount retirement, an outage and a container restart. See [benchmark procedure](POSTGRES_BENCHMARK.md).
