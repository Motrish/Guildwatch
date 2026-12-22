"""Transactional PostgreSQL wakeups for Discord raid boards.

NOTIFY is delivered only on commit. It carries opaque guild/event identifiers,
never notes or participant data. The periodic board reconciliation is authoritative:
notifications may be lost during outages, restart, or overload.
"""
import asyncio
import json
import logging
from threading import Event

CHANNEL = "guildwatch_raid_board_v1"
MAX_PENDING = 256
DEBOUNCE = 0.5
FALLBACK_SECONDS = 60
log = logging.getLogger("guildwatch.discord.board")


def notify(db, gid, eid):
    # The caller owns the transaction; no independent commit or network request.
    db.execute("SELECT pg_notify(%s,%s)", (CHANNEL, json.dumps([gid,eid], separators=(",",":"))))


def decode(payload):
    try:
        value=json.loads(payload)
    except (ValueError,TypeError):
        return None
    if not isinstance(value,list) or len(value)!=2 or not all(isinstance(s,str) and 0<len(s)<=256 for s in value):
        return None
    return tuple(value)


class Wakeups:
    """Bounded set of notification keys, consumed on the Discord event loop."""
    def __init__(self):
        self.ready=asyncio.Event()
        self.pending=set()

    def add(self, key):
        if len(self.pending)<MAX_PENDING:
            self.pending.add(key)
            self.ready.set()
        # Overflow is deliberately recovered by the normal periodic reconciliation.

    async def batch(self):
        await self.ready.wait()
        await asyncio.sleep(DEBOUNCE)
        pending,self.pending=self.pending,set()
        self.ready.clear()
        grouped={}
        for guild,event in pending:
            grouped.setdefault(guild,set()).add(event)
        return grouped


def listen(connection, stop: Event, deliver):
    """Dedicated, autocommit listener. Never reserve a bounded web/bot pool slot.
    Reconnect after errors without logging DSNs, notification contents or secrets.
    The synchronous listener runs in a background thread, not the Discord loop.
    """
    while not stop.is_set():
        try:
            with connection() as db:
                db.execute("LISTEN guildwatch_raid_board_v1")
                while not stop.is_set():
                    for notice in db.notifies(timeout=1,stop_after=64):
                        key=decode(notice.payload)
                        if key is not None and not stop.is_set():
                            deliver(key)
        except Exception as exc:
            if not stop.is_set():
                log.warning("Raid board listener disconnected (%s); periodic reconciliation remains active",type(exc).__name__)
                stop.wait(5)


def connection():
    # Use the same configured database identity as the bot, outside its query pool.
    import psycopg
    from database import application_dsn
    return psycopg.connect(application_dsn(),connect_timeout=5,autocommit=True)
