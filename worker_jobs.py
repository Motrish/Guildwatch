"""Durable PostgreSQL leases for periodic, idempotent jobs."""
import secrets
from database import table_exists

JOBS = frozenset(("armory", "raid-series", "items", "recipes", "quests"))
AH_JOBS = frozenset(("ah-capture", "ah-market", "ah-news", "ah-classify", "ah-checks", "ah-item", "ah-localize", "ah-visuals"))


def clock(db, now=None):
    if now is not None:
        return int(now)
    return db.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()[0]


def check(name, seconds, *, interval=False):
    maximum = 86400 if interval and name in AH_JOBS else 3600
    if name not in JOBS | AH_JOBS or type(seconds) is not int or not 1 <= seconds <= maximum:
        raise ValueError("Invalid worker job or interval")


def claim(db, name, ttl=90, now=None):
    check(name, ttl)
    stamp = clock(db, now)
    token = secrets.token_urlsafe(24)
    row = db.execute("""INSERT INTO worker_jobs
        (name,token,lease_until,next_run,failures,last_started,last_success,heartbeat)
        VALUES (%s,%s,%s,0,0,%s,0,%s)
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
    return db.execute("""UPDATE worker_jobs SET lease_until=%s,heartbeat=%s
        WHERE name=%s AND token=%s AND lease_until>%s""",
        (stamp+ttl, stamp, name, token, stamp)).rowcount == 1


def finish(db, name, token, success, interval=20, now=None, *, deferred=False):
    check(name, interval, interval=True)
    if deferred and (success or name not in AH_JOBS):
        raise ValueError("Invalid AH quota deferral")
    if not token:
        return False
    stamp = clock(db, now)
    if deferred:
        # Wait a full budget window without counting a local quota pause as
        # success or failure; retain earlier genuine failure/success evidence.
        return db.execute("""UPDATE worker_jobs SET token='',lease_until=0,
            next_run=%s,heartbeat=%s
            WHERE name=%s AND token=%s AND lease_until>%s""",
            (stamp+60, stamp, name, token, stamp)).rowcount == 1
    if success:
        return db.execute("""UPDATE worker_jobs SET token='',lease_until=0,
            next_run=%s,failures=0,last_success=%s,heartbeat=%s
            WHERE name=%s AND token=%s AND lease_until>%s""",
            (stamp+interval, stamp, stamp, name, token, stamp)).rowcount == 1
    # Durable capped retry delay; evaluated against the current row atomically.
    return db.execute("""UPDATE worker_jobs SET token='',lease_until=0,
        next_run=%s+CASE WHEN failures=0 THEN 20 WHEN failures=1 THEN 40
            WHEN failures=2 THEN 80 WHEN failures=3 THEN 160 ELSE 300 END,
        failures=CASE WHEN failures<1000000 THEN failures+1 ELSE failures END,
        heartbeat=%s
        WHERE name=%s AND token=%s AND lease_until>%s""",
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
