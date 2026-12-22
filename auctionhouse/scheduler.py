"""Guildwatch worker adapter. No external traffic until explicitly unlocked/enabled."""
from dataclasses import dataclass, field, replace
import logging
from . import settings as admin_settings
from .config import Settings
from .catalog import load_catalog
from .blizzard import Blizzard
from .http import TransportError, BlizzardBudgetDeferred
from .db import connect as ah_connect, record_task
from . import jobs, events

log = logging.getLogger("guildwatch.auctionhouse")


@dataclass(frozen=True)
class Runtime:
    guild: str
    revision: int
    settings: Settings = field(repr=False)


def runtime(connect):
    # Fast fail closed, even if a DB value or crafted POST requests activation.
    if not admin_settings.RUNTIME_READY:
        return None
    from database import begin_consistent_read
    from blizzard_config import settings as blizzard_settings
    with connect() as db:
        begin_consistent_read(db)
        active=admin_settings.active_config(db)
        if active is None:
            return None
        value,context=active
        guild,realm=context["guild"],context["realm"]
        cfg=blizzard_settings(db)
        settings=Settings(connect,*admin_settings.MARKETS[realm],
                          blizzard_id=cfg["client"],blizzard_secret=cfg["secret"],
                          **{k:value[k] for k in admin_settings.DEFAULT if k not in {"revision","enabled"}})
        return Runtime(guild,value["revision"],settings)


def _minute(db):
    return db.execute("SELECT floor(extract(epoch FROM clock_timestamp())/60)::bigint").fetchone()[0]


def reserve_blizzard(connect, count=1):
    """Use exactly the existing background Armory minute budget, never extra quota."""
    if type(count) is not int or not 1<=count<=3:
        raise ValueError("Invalid AH budget reservation")
    from database import begin_raid_write
    with connect() as db:
        begin_raid_write(db)
        minute=_minute(db)
        key="armory-budget:"+str(minute)
        row=db.execute("SELECT value FROM portal_config WHERE name=%s",(key,)).fetchone()
        used=int(row[0]) if row else 0
        if used+count>8:
            return False
        db.execute("DELETE FROM portal_config WHERE name LIKE %s AND name<>%s",("armory-budget:%",key))
        db.execute("""INSERT INTO portal_config(name,value) VALUES (%s,%s)
          ON CONFLICT(name) DO UPDATE SET value=excluded.value""",(key,str(used+count)))
        return True


def current(connect, expected):
    live=runtime(connect)
    # Reject config/market/credential changes between lease claim and API call.
    if not live or live!=expected:
        raise TransportError("AH configuration changed or disabled")
    return live.settings


class BudgetedBlizzard(Blizzard):
    def __init__(self, connect, expected, cfg, reserved=0):
        super().__init__(cfg)
        self.factory=connect
        self.expected=expected
        self.reserved=reserved

    def get(self,*args,**kwargs):
        current(self.factory,self.expected)
        if self.reserved:
            self.reserved-=1
        elif not reserve_blizzard(self.factory):
            raise BlizzardBudgetDeferred("Shared Blizzard API budget reached")
        result=super().get(*args,**kwargs)
        self.s.require_active()
        return result


def run_once(connect,run_job,stop=None):
    expected=runtime(connect)
    if expected is None:
        return False
    s=expected.settings
    catalog=load_catalog()
    blizzard_ready=bool(s.blizzard_id and s.blizzard_secret)

    def capture(cfg):
        # Index + regular + commodities are one indivisible reservation. No
        # partial snapshot, even when Armory already used the remaining budget.
        if not reserve_blizzard(connect,3):
            raise BlizzardBudgetDeferred("Shared Blizzard API budget reached")
        return jobs.capture(cfg,BudgetedBlizzard(connect,expected,cfg,reserved=3),catalog)

    def localize(cfg):
        client=BudgetedBlizzard(connect,expected,cfg)
        return jobs.refresh_item_names(cfg,client,catalog)

    def visuals(cfg):
        return jobs.refresh_item_visuals(cfg,BudgetedBlizzard(connect,expected,cfg),catalog)

    candidates=[
        ("ah-capture","capture",s.poll_minutes*60,blizzard_ready,capture),
        ("ah-market","market_ai",s.ai_minutes*60,s.ai_enabled,lambda cfg:jobs.report(cfg,catalog)),
        ("ah-news","news",s.news_minutes*60,s.news_enabled,jobs.collect_news),
        ("ah-classify","event_classification",s.ai_minutes*60,s.news_enabled and s.ai_enabled,lambda cfg:events.process_news(cfg,catalog)),
        ("ah-checks","event_checks",60,s.news_enabled,events.process_checks),
        ("ah-item","item_ai",60,s.ai_enabled,lambda cfg:jobs.item_jobs(cfg,catalog)),
        ("ah-localize","item_names",900,blizzard_ready,localize),
        ("ah-visuals","item_visuals",900,blizzard_ready,visuals),
    ]
    def guard():
        if stop is not None and stop.is_set():
            raise TransportError("AH worker stopping")
        current(connect,expected)

    for name,task,interval,enabled,callback in candidates:
        if stop is not None and stop.is_set():
            break
        if not enabled:
            continue
        def perform(require_lease,task=task,callback=callback):
            def active():
                require_lease()
                guard()
            active()
            cfg=replace(expected.settings,activation_check=active)
            try:
                detail=callback(cfg) or "Completed"
                active()
            except BlizzardBudgetDeferred:
                active() # A changed configuration or lost lease is not a budget deferral.
                with ah_connect(cfg) as db:
                    record_task(db,cfg,task,"deferred","BlizzardBudgetDeferred")
                raise
            except Exception as exc:
                require_lease() # A superseded worker must not overwrite live diagnostics.
                with ah_connect(cfg) as db:
                    record_task(db,cfg,task,"error",type(exc).__name__)
                raise
            with ah_connect(cfg) as db:
                record_task(db,cfg,task,"ok",detail)
        run_job(connect,name,perform,interval)
    return True


def loop(connect,stop,run_job):
    while not stop.is_set():
        try:
            run_once(connect,run_job,stop)
        except Exception as exc:
            log.warning("AH scheduling failed (%s)",type(exc).__name__)
        stop.wait(2)
