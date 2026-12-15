from threading import Thread


def post_worker_init(worker):
    from worker_service import worker_mode
    if worker_mode() == "external":
        return
    from app import app, connect
    from raid_series import run as run_series
    from armory_refresh import run

    Thread(
        target=run,
        args=(lambda: worker.alive, worker.log, connect),
        name="armory-refresh",
        daemon=True,
    ).start()

    Thread(
        target=run_series,
        args=(lambda: worker.alive, worker.log, connect, app.config['GUILD_STORAGE_LIMIT']),
        name='raid-series', daemon=True,
    ).start()
