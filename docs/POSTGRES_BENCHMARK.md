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

## Resource and lock observations

The benchmark reports client process CPU time and peak resident memory (lifetime high-water mark, not per-case or server memory) and samples waiting PostgreSQL locks every 20 ms, restricted to connections identified by the unique benchmark application name. It reports sample count, samples containing waiters, maximum simultaneous waiting connections and maximum observed wait age in milliseconds. Sampling can miss short waits; observed wait age is a lower bound, not cumulative exact lock latency. A native test deliberately blocks a row lock and requires the observer to detect it. Server CPU/RAM, real upstream API latency and target-host performance still require separate measurement. No query text or credentials are recorded.

## Target-host follow-up

The single-guild external worker performs scheduled roster imports. Web reads use the existing bounded-age snapshot and never initiate that scheduled roster import; explicit manual refresh and embedded mode remain available. Native regression tests cover a seven-hour-old snapshot on overview, roster and recipes. Profession-cache SQL restricts both region and roster slugs, rather than transferring unrelated character payloads; a native test observes materialized rows with 100 unrelated fixtures plus expired and other-region rows. These remove avoidable work, not a measured live latency claim. Actual recipe HTML transfer size and target-host latency still require a new report.
