"""Durable fenced leases for periodic, idempotent background work.

SQLite and PostgreSQL use explicit static SQL. Production PostgreSQL activation
requires the versioned schema migration from phase 2; no implicit DDL on claim.
"""
import secrets
import sqlite3
from database import table_exists

JOBS = frozenset(("armory", "raid-series", "items", "recipes", "quests"))
SCHEMA = """CREATE TABLE IF NOT EXISTS worker_jobs (
    name TEXT PRIMARY KEY, token TEXT NOT NULL, lease_until BIGINT NOT NULL,
    next_run BIGINT NOT NULL, failures BIGINT NOT NULL, last_started BIGINT NOT NULL,
    last_success BIGINT NOT NULL, heartbeat BIGINT NOT NULL
)"""


def marker(db):
    return "?" if isinstance(db, sqlite3.Connection) else "%s"


def clock(db, now=None):
    if now is not None:
        return int(now)
    if isinstance(db, sqlite3.Connection):
        return db.execute("SELECT CAST(strftime('%s','now') AS INTEGER)").fetchone()[0]
    return db.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()[0]


def check(name, seconds):
    if name not in JOBS or type(seconds) is not int or not 1 <= seconds <= 3600:
        raise ValueError("Invalid worker job or interval")


def initialize_sqlite(db):
    if not isinstance(db, sqlite3.Connection):
        raise TypeError("PostgreSQL requires a registered schema migration")
    db.execute(SCHEMA)


def claim(db, name, ttl=90, now=None):
    check(name, ttl)
    stamp = clock(db, now)
    token = secrets.token_urlsafe(24)
    p = marker(db)
    row = db.execute(f"""INSERT INTO worker_jobs
        (name,token,lease_until,next_run,failures,last_started,last_success,heartbeat)
        VALUES ({p},{p},{p},0,0,{p},0,{p})
        ON CONFLICT(name) DO UPDATE SET token=excluded.token,
            lease_until=excluded.lease_until,last_started=excluded.last_started,
            heartbeat=excluded.heartbeat
        WHERE worker_jobs.lease_until<=excluded.last_started
          AND worker_jobs.next_run<=excluded.last_started
        RETURNING token""", (name, token, stamp+ttl, stamp, stamp)).fetchone()
    return row[0] if row else None


def renew(db, name, token, ttl=90, now=None):
    check(name, ttl)
    if not token:
        return False
    stamp = clock(db, now)
    p = marker(db)
    return db.execute(f"""UPDATE worker_jobs SET lease_until={p},heartbeat={p}
        WHERE name={p} AND token={p} AND lease_until>{p}""",
        (stamp+ttl, stamp, name, token, stamp)).rowcount == 1


def finish(db, name, token, success, interval=20, now=None):
    check(name, interval)
    if not token:
        return False
    stamp = clock(db, now)
    p = marker(db)
    if success:
        return db.execute(f"""UPDATE worker_jobs SET token='',lease_until=0,
            next_run={p},failures=0,last_success={p},heartbeat={p}
            WHERE name={p} AND token={p} AND lease_until>{p}""",
            (stamp+interval, stamp, stamp, name, token, stamp)).rowcount == 1
    # Durable capped retry delay; evaluated against the current row atomically.
    return db.execute(f"""UPDATE worker_jobs SET token='',lease_until=0,
        next_run={p}+CASE WHEN failures=0 THEN 20 WHEN failures=1 THEN 40
            WHEN failures=2 THEN 80 WHEN failures=3 THEN 160 ELSE 300 END,
        failures=CASE WHEN failures<1000000 THEN failures+1 ELSE failures END,
        heartbeat={p}
        WHERE name={p} AND token={p} AND lease_until>{p}""",
        (stamp, stamp, name, token, stamp)).rowcount == 1


def status(db):
    """No lease credentials or raw exception messages in diagnostics."""
    return [dict(zip(("name","lease_until","next_run","failures","last_started",
                      "last_success","heartbeat"), row))
            for row in db.execute("""SELECT name,lease_until,next_run,failures,
                last_started,last_success,heartbeat FROM worker_jobs ORDER BY name""")]


def health(db, now):
    recorded = {job["name"]: job for job in status(db)} if table_exists(db, "worker_jobs") else {}
    result = []
    for name in sorted(JOBS):
        job = recorded.get(name)
        if job is None:
            result.append(dict(name=name, state="pending", last_success=0))
            continue
        state = "ok"
        if job["lease_until"] > now:
            state = "running"
        elif now > max(job["lease_until"], job["next_run"]) + 90:
            state = "stale"
        elif job["failures"]:
            state = "retry"
        result.append(dict(name=name, state=state, last_success=job["last_success"]))
    return result
