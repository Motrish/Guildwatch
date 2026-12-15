"""Opt-in dedicated worker. Existing web scheduling remains the default."""
import logging
import signal
from pathlib import Path
from threading import Event, Thread

from database import PostgreSQLBackend, application_backend
from env_compat import setting
from worker_jobs import claim, renew, finish, initialize_sqlite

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

    thread = Thread(target=heartbeat, name="worker-lease-"+name, daemon=True)
    thread.start()
    success = False
    try:
        # Job implementations must remain idempotent. Lease expiry cannot
        # forcibly cancel a network call already in progress.
        callback()
        success = True
    except Exception as exc:
        log.warning("Job %s failed (%s)", name, type(exc).__name__)
    finally:
        done.set()
        thread.join()
    completed = False
    if not lost.is_set():
        with connect() as db:
            completed = finish(db, name, token, success, interval)
            if not completed:
                log.warning("Lease expired before completion for %s", name)
    return success and completed


def main():
    if worker_mode() != "external":
        raise RuntimeError("Dedicated worker requires external worker mode")
    path = Path(setting("GUILDWATCH_DB", "/data/calendar.db"))
    if setting("GUILDWATCH_DB_BACKEND", "sqlite") == "sqlite" and not path.is_file():
        raise RuntimeError("Initialize application database before starting worker")
    backend = application_backend(path)
    if isinstance(backend, PostgreSQLBackend):
        from atexit import register
        from postgres_schema import initialize
        register(backend.close)
        initialize(backend)
    connect = backend.connect
    with connect() as db:
        for table in ("portal_config", "raid_series", "armory_sections"):
            db.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone()
        if not isinstance(backend, PostgreSQLBackend):
            initialize_sqlite(db)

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
    while not stop.is_set():
        for name, callback, interval in jobs:
            if stop.is_set():
                break
            try:
                run_job(connect, name, callback, interval)
            except Exception as exc:
                log.warning("Worker database operation failed for %s (%s)", name, type(exc).__name__)
        stop.wait(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
