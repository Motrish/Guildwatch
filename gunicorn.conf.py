from threading import Thread


def post_worker_init(worker):
    from app import connect
    from armory_refresh import run

    Thread(
        target=run,
        args=(lambda: worker.alive, worker.log, connect),
        name="armory-refresh",
        daemon=True,
    ).start()
