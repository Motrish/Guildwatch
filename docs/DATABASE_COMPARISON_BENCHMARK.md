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
nonzero on errors or missing/extra writes.

## Isolated run on 15 December 2026

The executor reported an AMD EPYC 7763, nine logical CPUs visible to Python,
about 9.7 GiB of RAM, Linux x86-64, Python 3.12.16, SQLite 3.55.0 and local
PostgreSQL 16.2. The command used 100 events and 1,000 operations per client
for each engine and size. Each latency value is the highest percentile among
that run's reader, web writer, bot writer and background cache writer.

| Engine | Characters | p50 (ms) | p95 (ms) | p99 (ms) | Errors | Lost writes |
|---|---:|---:|---:|---:|---:|---:|
| SQLite DELETE | 100 | 0.044 | 0.280 | 5.506 | 0 | 0 |
| SQLite DELETE | 500 | 0.046 | 0.133 | 5.022 | 0 | 0 |
| SQLite DELETE | 1000 | 0.046 | 0.093 | 3.258 | 0 | 0 |
| SQLite DELETE | 5000 | 0.064 | 0.142 | 5.671 | 0 | 0 |
| SQLite WAL | 100 | 0.129 | 0.485 | 0.649 | 0 | 0 |
| SQLite WAL | 500 | 0.090 | 0.634 | 0.996 | 0 | 0 |
| SQLite WAL | 1000 | 0.043 | 0.353 | 0.528 | 0 | 0 |
| SQLite WAL | 5000 | 0.044 | 0.442 | 0.642 | 0 | 0 |
| PostgreSQL | 100 | 1.168 | 2.866 | 3.291 | 0 | 0 |
| PostgreSQL | 500 | 1.320 | 3.307 | 4.350 | 0 | 0 |
| PostgreSQL | 1000 | 1.029 | 2.832 | 3.436 | 0 | 0 |
| PostgreSQL | 5000 | 1.511 | 3.534 | 4.320 | 0 | 0 |

Across 48,000 operations, the harness acknowledged and persisted 36,000
writes. SQLite used its `(event_id,user_id)` primary-key index for reading
signups. PostgreSQL chose a bitmap index scan on the signup primary key.
For this local workload, PostgreSQL's highest p95 was 3.534 ms. SQLite WAL's
highest p95 was 0.634 ms.

The fixture exercises database operations without serving HTTP or calling
external APIs. Release acceptance still needs a representative data copy,
web and API p95/p99 on the target machine, server resource and lock metrics,
measured recovery-point and recovery-time results, and operator signoff.

## Synthetic archive recovery on 15 December 2026

The archive rehearsal in tests/test_sqlite_to_postgres.py uses the Guildwatch
schema with 5,000 synthetic Battle.net characters, 5,000 class records, 40,000
Armory history entries and ten other application rows. On local PostgreSQL
16.2, all 50,010 application rows across 78 tables and all three sequences
matched. A separate write committed after import survived the archive restore.

| Stage | Time (ms) |
|---|---:|
| SQLite backup and inventory | 489.64 |
| Transactional dry run | 1,364.77 |
| Committed import | 1,281.21 |
| pg_dump | 140.19 |
| pg_restore alone | 385.56 |
| pg_restore through first rendered login, including verification | 1,967.33 |
| Warm login p50 / p95 / p99, 100 requests | 4.13 / 4.91 / 6.95 |

The final two recovery times overlap. These are isolated synthetic samples.
See [the offline runbook](SQLITE_OFFLINE_PREFLIGHT.md) to repeat the test
on the target machine with a representative copy.

## CI release acceptance matrix

The integrated workflow now repeats all twelve synthetic cases with 1,000 operations per client on every candidate run. It records individual acknowledged logical row revisions, verifies the persisted revisions per key, and rejects offsetting lost and extra writes instead of relying only on aggregate totals. The report is emitted in the CI log. This is separate from application/target-host performance and operator-defined recovery objectives. Previous measurements above are retained as historical samples, not replaced by unexecuted CI results.

## Recovery probe with resource measurements

A second local 16.2 rehearsal with the same seed measured 2,136.89 ms from
pg_restore start to the first login page. The 100 warm login requests had
p50/p95/p99 of 4.24/6.66/9.42 ms. The public events API (one synthetic raid)
measured 2.275/4.02/6.91 ms. During the two probes the Flask process consumed
1,049.5 ms of CPU and reported 98,240 KiB peak RSS. The PostgreSQL backend
consumed 170 ms of CPU and ended at 16,204 KiB RSS. The controlled lock
test observed a blocker after 0.317 ms and verified the waiting read after
release. This sample excludes network time and live provider requests.
