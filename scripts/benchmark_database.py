"""Isolated synthetic comparison of SQLite DELETE/WAL and PostgreSQL.

Never opens an existing SQLite file. PostgreSQL requires an explicitly
configured dedicated test/benchmark database and uses a fresh random schema.
"""
import argparse
import concurrent.futures
import json
import math
import os
import platform
import sqlite3
import statistics
import tempfile
import time
import uuid
from contextlib import contextmanager, closing
from collections import Counter
from pathlib import Path
from threading import Barrier


def summarize(samples):
    ordered = sorted(samples)
    if not ordered:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None}
    def percentile(p):
        return round(ordered[max(0, math.ceil(len(ordered)*p)-1)], 3)
    return {"count": len(ordered), "p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": percentile(.95), "p99_ms": percentile(.99)}


def revision_parity(expected, actual):
    """Compare every logical row, not just totals; offsetting errors must fail."""
    mismatched = set(expected) | set(actual)
    return {
        "missing": sum(max(0, expected.get(key, 0)-actual.get(key, 0)) for key in mismatched),
        "extra": sum(max(0, actual.get(key, 0)-expected.get(key, 0)) for key in mismatched),
        "mismatched_rows": sum(expected.get(key, 0)!=actual.get(key, 0) for key in mismatched),
    }


@contextmanager
def isolated(engine, dsn=None):
    if engine in ("sqlite-delete", "sqlite-wal"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"benchmark.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("PRAGMA journal_mode="+("WAL" if engine=="sqlite-wal" else "DELETE"))
            @contextmanager
            def connect():
                with closing(sqlite3.connect(path, timeout=15)) as db:
                    yield db
            yield connect, "?", sqlite3.sqlite_version
        return
    if engine != "postgres" or not dsn:
        raise ValueError("Explicit dedicated PostgreSQL benchmark DSN required")
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    params = conninfo_to_dict(dsn)
    if params.get("dbname") not in ("guildwatch_test", "guildwatch_benchmark", "guildwatch_bench"):
        raise ValueError("Refusing PostgreSQL database outside dedicated benchmark allowlist")
    # Administrative connection performs only DDL for the generated schema.
    name = "bench_"+uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            options = "-c search_path="+name
            scoped = make_conninfo(dsn, options=options)
            @contextmanager
            def connect():
                with psycopg.connect(scoped, connect_timeout=5) as db:
                    yield db
            yield connect, "%s", str(admin.info.server_version)
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


def run(engine, members=500, operations=100, events=100, dsn=None):
    if not 1<=members<=5000 or not 1<=operations<=10000 or not 1<=events<=500:
        raise ValueError("Synthetic workload out of range")
    with isolated(engine, dsn) as (connect,p,version):
        with connect() as db:
            db.execute("CREATE TABLE bench_signup(event_id BIGINT,user_id BIGINT,status BIGINT,revision BIGINT,PRIMARY KEY(event_id,user_id))")
            db.execute("CREATE TABLE bench_cache(user_id BIGINT PRIMARY KEY,payload TEXT NOT NULL,revision BIGINT NOT NULL)")
            db.execute("CREATE TABLE bench_history(user_id BIGINT,stamp BIGINT,payload TEXT,PRIMARY KEY(user_id,stamp))")
            cursor = db.cursor()
            cursor.executemany(f"INSERT INTO bench_signup VALUES ({p},{p},6,0)",
                               ((e,u) for e in range(events) for u in range(min(members,40))))
            cursor.executemany(f"INSERT INTO bench_cache VALUES ({p},{p},0)",
                               ((u,"x"*2048) for u in range(members)))
            cursor.executemany(f"INSERT INTO bench_history VALUES ({p},{p},{p})",
                               ((u,s,"x"*512) for u in range(members) for s in range(8)))
            db.commit()
            query = f"SELECT * FROM bench_signup WHERE event_id={p}"
            plan_prefix = "EXPLAIN QUERY PLAN " if engine.startswith("sqlite") else "EXPLAIN "
            plan = [list(row) for row in db.execute(plan_prefix+query,(0,))]
            db.commit()
        start_barrier = Barrier(4)
        def workload(kind):
            samples = []
            errors = []
            acknowledged = Counter()
            with connect() as db:
                start_barrier.wait(timeout=30)
                for i in range(operations):
                    start = time.perf_counter()
                    try:
                        if kind=="read":
                            db.execute(query,(i%events,)).fetchall()
                            db.execute(f"SELECT payload FROM bench_cache WHERE user_id={p}",(i%members,)).fetchone()
                            db.execute(f"SELECT payload FROM bench_history WHERE user_id={p} ORDER BY stamp DESC LIMIT 8",(i%members,)).fetchall()
                        else:
                            if engine.startswith("sqlite"):
                                db.execute("BEGIN IMMEDIATE")
                            if kind=="worker":
                                db.execute(f"UPDATE bench_cache SET revision=revision+1 WHERE user_id={p}",(i%members,))
                            else:
                                db.execute(f"UPDATE bench_signup SET revision=revision+1,status={p} WHERE event_id={p} AND user_id={p}",
                                           (5+i%2,i%events,i%min(members,40)))
                        db.commit()
                        samples.append((time.perf_counter()-start)*1000)
                        if kind=="worker":
                            acknowledged[(i%members,)] += 1
                        elif kind!="read":
                            acknowledged[(i%events,i%min(members,40))] += 1
                    except Exception as exc:
                        db.rollback()
                        errors.append(type(exc).__name__)
            return kind, {**summarize(samples), "errors":len(errors),
                          "error_types":sorted(set(errors))}, acknowledged
        wall = time.perf_counter()
        cpu = time.process_time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            runs = list(pool.map(workload, ("read","web-write","bot-write","worker")))
        result = {kind: metrics for kind, metrics, _ in runs}
        acknowledged = {kind: keys for kind, _, keys in runs}
        wall_ms = round((time.perf_counter()-wall)*1000,3)
        cpu_ms = round((time.process_time()-cpu)*1000,3)
        with connect() as db:
            signup_rows = {(e,u):r for e,u,r in db.execute("SELECT event_id,user_id,revision FROM bench_signup")}
            cache_rows = {(u,):r for u,r in db.execute("SELECT user_id,revision FROM bench_cache")}
            signup = sum(signup_rows.values())
            cache = sum(cache_rows.values())
        signup_expected = acknowledged["web-write"] + acknowledged["bot-write"]
        cache_expected = acknowledged["worker"]
        signup_check = revision_parity(signup_expected, signup_rows)
        cache_check = revision_parity(cache_expected, cache_rows)
        expected_signup = result["web-write"]["count"]+result["bot-write"]["count"]
        expected_cache = result["worker"]["count"]
        return {"engine":engine,"database_version":version,"members":members,"events":events,
                "operations_per_worker":operations,"platform":platform.platform(),
                "processor":platform.processor(),"logical_cpus":os.cpu_count(),
                "python":platform.python_version(),"wall_ms":wall_ms,"client_cpu_ms":cpu_ms,
                "workloads":result,"query_plan":plan,
                "writes":{"signup_expected":expected_signup,"signup_actual":int(signup),
                          "cache_expected":expected_cache,"cache_actual":int(cache),
                          "lost":signup_check["missing"]+cache_check["missing"],
                          "extra":signup_check["extra"]+cache_check["extra"],
                          "mismatched_rows":signup_check["mismatched_rows"]+cache_check["mismatched_rows"],
                          "row_parity":len(signup_rows)==events*min(members,40) and len(cache_rows)==members
                                       and not signup_check["mismatched_rows"] and not cache_check["mismatched_rows"]},
                "all_operations_succeeded":all(not v["errors"] for v in result.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("sqlite-delete","sqlite-wal","postgres","all"), default="sqlite-wal")
    parser.add_argument("--members", nargs="+", type=int, default=[100,500,1000,5000])
    parser.add_argument("--operations", type=int, default=100)
    parser.add_argument("--events", type=int, default=100)
    args = parser.parse_args()
    engines = ("sqlite-delete","sqlite-wal","postgres") if args.engine=="all" else (args.engine,)
    dsn = os.environ.get("GUILDWATCH_BENCH_POSTGRES_DSN")
    if "postgres" in engines and not dsn:
        parser.error("Set GUILDWATCH_BENCH_POSTGRES_DSN to an isolated benchmark database")
    results = [run(engine,n,args.operations,args.events,dsn) for engine in engines for n in args.members]
    print(json.dumps(results,indent=2))
    if any(not r["all_operations_succeeded"] or not r["writes"]["row_parity"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
