# Database comparison workload (phase 7, #176)

Run from an isolated checkout with Python and the PostgreSQL test dependencies.
The SQLite cases create temporary files; the PostgreSQL case creates and drops
only a randomly named synthetic schema in an explicitly designated test DB.
Never use a production DB or production credentials.

```sh
python scripts/benchmark_database.py --engine sqlite-delete
python scripts/benchmark_database.py --engine sqlite-wal
# Set GUILDWATCH_BENCH_POSTGRES_DSN externally to a dedicated test database.
python scripts/benchmark_database.py --engine all --members 100 500 1000 5000
```

All engines use identical synthetic fixture sizes and four concurrent clients
(read, web write, bot write, background cache write). Report successful counts,
error counts/types, p50/p95/p99, client CPU and wall time, platform, DB version,
query plan and acknowledged-vs-persisted revision counters. The script exits
nonzero on errors or missing/extra writes. This measures a database micro-
workload, not real HTTP, API, worker jobs or hardware acceptance. No benchmark
results are claimed until the actual run is recorded.

Remaining: representative application and cold/warm runs, PostgreSQL-specific
plans and server resource/lock metrics, full size matrix on target hardware,
recovery/restore, RPO/RTO and operator signoff. Keep the existing SQLite backup
benchmark for restore timing. Do not automatically cut over production.
