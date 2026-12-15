"""Isolated concurrent PostgreSQL workload on a disposable test schema."""
import argparse
import concurrent.futures
import json
import math
import os
import platform
import statistics
import time
import uuid
from contextlib import contextmanager
from collections import Counter
from threading import Barrier, Event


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
def isolated(dsn):
    if not dsn:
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
            scoped = make_conninfo(dsn, options=options, application_name=name)
            @contextmanager
            def connect():
                with psycopg.connect(scoped, connect_timeout=5) as db:
                    yield db
            yield connect, str(admin.info.server_version)
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


def client_peak_rss_bytes():
    """Process lifetime high-water RSS (client only, not PostgreSQL server RAM)."""
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if platform.system() == "Darwin" else peak*1024)


def observe_locks(connect, stop, ready, interval=0.02):
    """Sample only this benchmark's connections; never collect SQL or user data."""
    samples = waiting_samples = max_waiters = 0
    max_wait_ms = 0.0
    with connect() as db:
        db.autocommit = True
        db.execute("SET statement_timeout = '5s'")
        while True:
            count, age = db.execute("""
                SELECT count(DISTINCT l.pid),
                       COALESCE(max(extract(epoch FROM (clock_timestamp()-l.waitstart))*1000),0)
                FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                WHERE NOT l.granted AND l.waitstart IS NOT NULL
                  AND a.datname=current_database()
                  AND a.application_name=current_setting('application_name')
                  AND l.pid<>pg_backend_pid()
            """).fetchone()
            samples += 1
            waiting_samples += bool(count)
            max_waiters = max(max_waiters, count)
            max_wait_ms = max(max_wait_ms, float(age))
            ready.set()
            if stop.wait(interval):
                break
    return {"sample_interval_ms": interval*1000, "samples": samples,
            "samples_with_waiters": waiting_samples, "max_waiting_connections": max_waiters,
            "max_observed_wait_age_ms": round(max_wait_ms,3)}


def run(members=500, operations=100, events=100, dsn=None):
    if not 1<=members<=5000 or not 1<=operations<=10000 or not 1<=events<=500:
        raise ValueError("Synthetic workload out of range")
    with isolated(dsn) as (connect,version):
        with connect() as db:
            db.execute("CREATE TABLE bench_signup(event_id BIGINT,user_id BIGINT,status BIGINT,revision BIGINT,PRIMARY KEY(event_id,user_id))")
            db.execute("CREATE TABLE bench_cache(user_id BIGINT PRIMARY KEY,payload TEXT NOT NULL,revision BIGINT NOT NULL)")
            db.execute("CREATE TABLE bench_history(user_id BIGINT,stamp BIGINT,payload TEXT,PRIMARY KEY(user_id,stamp))")
            cursor = db.cursor()
            cursor.executemany("INSERT INTO bench_signup VALUES (%s,%s,6,0)",
                               ((e,u) for e in range(events) for u in range(min(members,40))))
            cursor.executemany("INSERT INTO bench_cache VALUES (%s,%s,0)",
                               ((u,"x"*2048) for u in range(members)))
            cursor.executemany("INSERT INTO bench_history VALUES (%s,%s,%s)",
                               ((u,s,"x"*512) for u in range(members) for s in range(8)))
            db.commit()
            query = "SELECT * FROM bench_signup WHERE event_id=%s"
            plan = [list(row) for row in db.execute("EXPLAIN "+query,(0,))]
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
                            db.execute("SELECT payload FROM bench_cache WHERE user_id=%s",(i%members,)).fetchone()
                            db.execute("SELECT payload FROM bench_history WHERE user_id=%s ORDER BY stamp DESC LIMIT 8",(i%members,)).fetchall()
                        else:
                            if kind=="worker":
                                db.execute("UPDATE bench_cache SET revision=revision+1 WHERE user_id=%s",(i%members,))
                            else:
                                db.execute("UPDATE bench_signup SET revision=revision+1,status=%s WHERE event_id=%s AND user_id=%s",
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
        stop, ready = Event(), Event()
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            observer = pool.submit(observe_locks, connect, stop, ready)
            try:
                if not ready.wait(10):
                    if observer.done():
                        observer.result()
                    raise RuntimeError("Lock observer did not start")
                runs = list(pool.map(workload, ("read","web-write","bot-write","worker")))
            finally:
                stop.set()
            lock_observations = observer.result(timeout=10)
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
        return {"engine":"postgres","database_version":version,"members":members,"events":events,
                "operations_per_worker":operations,"platform":platform.platform(),
                "processor":platform.processor(),"logical_cpus":os.cpu_count(),
                "python":platform.python_version(),"wall_ms":wall_ms,"client_cpu_ms":cpu_ms,
                "workloads":result,"query_plan":plan,
                "client_peak_rss_bytes":client_peak_rss_bytes(),
                "lock_observations":lock_observations,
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
    parser.add_argument("--members", nargs="+", type=int, default=[100,500,1000,5000])
    parser.add_argument("--operations", type=int, default=100)
    parser.add_argument("--events", type=int, default=100)
    args = parser.parse_args()
    dsn = os.environ.get("GUILDWATCH_BENCH_POSTGRES_DSN")
    if not dsn:
        parser.error("Set GUILDWATCH_BENCH_POSTGRES_DSN to an isolated benchmark database")
    results = [run(n,args.operations,args.events,dsn) for n in args.members]
    print(json.dumps(results,indent=2))
    if any(not r["all_operations_succeeded"] or not r["writes"]["row_parity"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
