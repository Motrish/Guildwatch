"""Opt-in dedicated worker. Existing web scheduling remains the default."""
import logging
import signal
from threading import Event, Thread

from database import application_backend
from env_compat import setting
from worker_jobs import claim, renew, finish, AH_JOBS
from auctionhouse.http import BlizzardBudgetDeferred

log = logging.getLogger("guildwatch.worker")


def worker_mode():
    mode = setting("GUILDWATCH_WORKER_MODE", "embedded")
    if mode not in ("embedded", "external"):
        raise ValueError("Invalid GUILDWATCH_WORKER_MODE")
    return mode


def run_job(connect, name, callback, interval, ttl=90):
    with connect() as db:
        token = claim(db, name, ttl)
    if not token:
        return False
    done = Event()
    lost = Event()

    def heartbeat():
        while not done.wait(ttl/3):
            try:
                with connect() as db:
                    valid = renew(db, name, token, ttl)
                if not valid:
                    lost.set()
                    return
            except Exception as exc:
                lost.set()
                log.warning("Lease renewal failed for %s (%s)", name, type(exc).__name__)
                return

    def require_lease():
        if lost.is_set() or done.is_set():
            raise RuntimeError("Worker lease lost")
        # No new remote request after loss of the durable lease, even if a
        # heartbeat has not yet noticed that another process took ownership.
        with connect() as db:
            owned=db.execute("""SELECT 1 FROM worker_jobs WHERE name=%s AND token=%s
                AND lease_until>floor(extract(epoch FROM clock_timestamp()))::bigint""",(name,token)).fetchone()
        if not owned:
            lost.set()
            raise RuntimeError("Worker lease lost")

    thread = Thread(target=heartbeat, name="worker-lease-"+name, daemon=True)
    thread.start()
    success = False
    deferred = False
    try:
        # Job implementations must remain idempotent. Lease expiry cannot
        # forcibly cancel a network call already in progress.
        if name in AH_JOBS:
            require_lease()
            callback(require_lease)
            require_lease()
        else:
            callback()
        success = True
    except BlizzardBudgetDeferred as exc:
        deferred = name in AH_JOBS
        if not deferred:
            log.warning("Job %s failed (%s)", name, type(exc).__name__)
    except Exception as exc:
        log.warning("Job %s failed (%s)", name, type(exc).__name__)
    finally:
        done.set()
        thread.join()
    completed = False
    if not lost.is_set():
        with connect() as db:
            completed = finish(db, name, token, success, interval, deferred=deferred)
            if not completed:
                log.warning("Lease expired before completion for %s", name)
    return success and completed


def main():
    if worker_mode() != "external":
        raise RuntimeError("Dedicated worker requires external worker mode")
    from atexit import register
    from postgres_schema import initialize
    backend = application_backend()
    register(backend.close)
    initialize(backend)
    connect = backend.connect

    from armory_refresh import refresh_once
    from raid_series import tick
    from wow_assets import refresh_items
    from recipe_assets import refresh_catalog
    from armory_ui import refresh_quest_catalog
    from diagnostics import report

    def armory():
        try:
            refresh_once(connect)
        except Exception:
            report(connect, "armory_worker", "error")
            raise
        report(connect, "armory_worker", "ok")

    jobs = (
        ("raid-series", lambda: tick(connect), 20),
        ("armory", armory, 20),
        ("items", lambda: refresh_items(connect), 300),
        ("recipes", lambda: refresh_catalog(connect), 300),
        ("quests", lambda: refresh_quest_catalog(connect, False), 300),
    )
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    # AH runs on its own bounded scheduling thread, using the same worker
    # process, pool, lease implementation and shutdown event. It can never delay
    # the existing raid and Armory scheduling loop with network/AI latency.
    from auctionhouse import settings as ah_settings
    from auctionhouse.scheduler import loop as ah_loop
    ah_thread = None
    if ah_settings.RUNTIME_READY:
        ah_thread = Thread(target=ah_loop,args=(connect,stop,run_job),name="guildwatch-ah",daemon=True)
        ah_thread.start()
    while not stop.is_set():
        for name, callback, interval in jobs:
            if stop.is_set():
                break
            try:
                run_job(connect, name, callback, interval)
            except Exception as exc:
                log.warning("Worker database operation failed for %s (%s)", name, type(exc).__name__)
        stop.wait(2)
    if ah_thread is not None:
        ah_thread.join(timeout=5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
