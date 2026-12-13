# SQLite scalability (#81)

Run from a reviewed checkout using Python 3:

    python scripts/benchmark_sqlite.py --members 500 --events 100 --operations 500
    python scripts/benchmark_sqlite.py --members 500 --events 100 --operations 500 --wal

Repeat for 100 and 1000 members and record hardware, storage, Python/SQLite version, p50/p95, backup and restore duration. All databases are temporary synthetic fixtures; no production DB path is accepted. Four concurrent workers model event reads, cache/history reads and web/bot signup writes. This is a reduced schema microbenchmark, not a full HTTP or production load test. SQLite lock errors fail the run rather than being hidden. Compare modes without changing production journal settings. Proposed initial targets for operator review: p95 below 100 ms for local DB operations, daily encrypted off-host backup, 24-hour RPO and 60-minute RTO; keep at least 14 daily copies subject to privacy retention. Validate restore separately under #48. Retain SQLite pending representative measurements and actual worker contention tests; consider PostgreSQL only if measured sustained contention cannot be resolved by indexing or transaction duration. No database engine or journal-mode migration is made by this PR.
