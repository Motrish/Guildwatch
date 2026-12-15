# PostgreSQL workload (#176)

Set `GUILDWATCH_BENCH_POSTGRES_DSN` to a dedicated database named `guildwatch_test`. Run from the repository root with requirements.txt installed.

    python scripts/benchmark_database.py --members 100 500 1000 5000 --operations 1000

Local measurements on 15 December 2026 used PostgreSQL 16.2, Python 3.12.16 and Linux x86-64 with nine logical CPUs. Each case used 100 events and four concurrent clients with 1,000 operations each. Latencies below are p95 in milliseconds.

| Members | Read | Web write | Bot write | Worker | Errors | Lost writes |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 3.134 | 2.010 | 1.950 | 2.016 | 0 | 0 |
| 500 | 2.896 | 1.968 | 1.861 | 1.682 | 0 | 0 |
| 1,000 | 3.126 | 2.116 | 2.105 | 2.041 | 0 | 0 |
| 5,000 | 2.998 | 1.991 | 1.937 | 1.967 | 0 | 0 |

All 12,000 expected writes matched the final data. The workload measures synthetic database transactions. Measure end-to-end response times and recovery on the intended host separately.
