# Dedicated background worker (#173)

Guildwatch uses the existing embedded scheduler unless the deployment selects `GUILDWATCH_WORKER_MODE=external`. To run a dedicated worker with SQLite, combine `compose.yaml` and `compose.worker.yaml`. For PostgreSQL, combine the worker overlays with the three application Compose files.

```sh
docker compose -p guildwatch-pg-dev \
  -f compose.yaml -f compose.postgres.yaml -f compose.postgres-app.yaml \
  -f compose.worker.yaml -f compose.postgres-worker.yaml up -d --build
```

This mode schedules raid series, Armory and the global item, recipe and quest catalog refreshes. The web service and Discord bot read the current catalog data while the worker is down. Character reads and manual imports still use the existing permission checks and API budgets. Warcraft Logs configuration is available for verification. Periodic report imports are tracked separately and have no existing task to move.

Workers coordinate through durable database leases. Each execution has a token, retries back off up to five minutes, and a heartbeat renews active work. A worker that loses its lease cannot renew it or record completion. A restarted worker can claim expired work. Raid series materialization and catalog writes retain their existing deduplication and API cooldowns. SIGTERM stops scheduling and lets the active call finish. The worker uses one CPU, 512 MiB of memory and the configured database pool limit.

Administrators can see pending, running, overdue and retrying jobs under System Diagnostics. The job timestamps record successful processing by the worker. Use the existing Armory, Discord and Warcraft Logs diagnostics to inspect individual upstream connections.

The integrated Compose lifecycle regression starts the actual worker, observes a successful durable job, stops the service, checks independent web health and Discord configuration reads, and restarts the worker. A scheduler guard test verifies that external mode starts no embedded Gunicorn threads. No live Discord or Blizzard requests are required for these checks.

Both web and Discord receive external-worker mode through the same Compose overlay; the bot must not refresh missing item catalog entries itself when the dedicated scheduler is configured.
