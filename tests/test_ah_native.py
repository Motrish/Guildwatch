"""Native AH storage and configuration regression tests. No real API requests."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from auctionhouse.config import Settings
from auctionhouse.catalog import load_catalog
from auctionhouse.db import connect, latest, save_snapshot, overview, history, spend, now
from auctionhouse.statistics import Offer
from auctionhouse.schema import initialize
from auctionhouse.jobs import collect_news, report

class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.s = Settings(lambda: None, "eu", 2, 111, "alliance")

    def test_disabled_defaults_and_no_connection(self):
        self.assertFalse(self.s.ai_enabled)
        self.assertFalse(self.s.news_enabled)
        self.assertEqual(self.s.market, "eu:2:111")
        self.assertEqual(collect_news(self.s), "News disabled")
        self.assertIn("deaktiviert", report(self.s, {}))

    def test_validation(self):
        for kwargs in ({"region":"invalid"}, {"house":True}, {"provider":"custom"},
                       {"item_locale":"xx_XX"}, {"news_enabled":"true"}, {"ai_daily_limit":0},
                       {"ai_key":"bad\nkey"}, {"poll_minutes":0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(self.s, **kwargs)

    def test_repr_does_not_expose_keys(self):
        cfg = replace(self.s, provider="openai", model="model", ai_key="MARKER_A",
                      blizzard_id="MARKER_B", blizzard_secret="MARKER_C")
        self.assertTrue(cfg.ai_enabled)
        for marker in ("MARKER_A","MARKER_B","MARKER_C"):
            self.assertNotIn(marker, repr(cfg))


@unittest.skipUnless(os.getenv("GUILDWATCH_TEST_POSTGRES_DSN"), "Dedicated PostgreSQL test DB required")
class NativePostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        from database import PostgreSQLBackend
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        self.assertEqual(conninfo_to_dict(dsn).get("dbname"), "guildwatch_test")
        self.schema = "gw_ah_" + uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        def cleanup():
            with psycopg.connect(dsn, autocommit=True) as db:
                db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
        self.addCleanup(cleanup)
        self.backend = PostgreSQLBackend(make_conninfo(dsn, options="-c search_path="+self.schema))
        self.addCleanup(self.backend.close)
        self.s = Settings(self.backend.connect,"eu",2,111,"alliance")
        with self.backend.connect() as db:
            db.execute("CREATE TABLE snapshots (payload text)")
            db.execute("INSERT INTO snapshots VALUES ('guildwatch sentinel')")
        initialize(self.backend)
        initialize(self.backend)

    def test_migrations_isolate_core_schema(self):
        with self.backend.connect() as db:
            self.assertEqual(db.execute("SELECT payload FROM snapshots").fetchone()[0], "guildwatch sentinel")
            self.assertEqual(db.execute("SELECT version FROM ah_schema_versions").fetchall(), [(1,)])
            self.assertEqual(db.execute("SELECT count(*) FROM ah_snapshots").fetchone()[0], 0)
        with connect(self.s) as db:
            self.assertEqual(db.execute("SELECT 1 AS test").fetchone(), {"test":1})
        with self.backend.connect() as db:
            self.assertEqual(db.execute("SELECT 1").fetchone(),(1,))

    def test_unknown_migration_fails_closed(self):
        with self.backend.connect() as db:
            db.execute("INSERT INTO ah_schema_versions VALUES (2)")
        with self.assertRaises(RuntimeError):
            initialize(self.backend)

    def test_snapshot_history_and_market_isolation(self):
        now_ = now()
        catalog = load_catalog()
        other = replace(self.s, house=112, faction="horde")
        offers = [Offer(13444,1,100,50000,"commodity"), Offer(13463,2,3,1000,"commodity"),
                  Offer(13467,3,2,2000,"commodity"), Offer(8925,4,1,500,"commodity")]
        sid = save_snapshot(self.s,offers,catalog,now_,now_)
        self.assertIsNotNone(sid)
        self.assertIsNone(save_snapshot(self.s,offers,catalog,now_,now_+timedelta(seconds=1)))
        with connect(self.s) as db:
            shot, rows = overview(db,self.s,catalog)
            self.assertEqual(shot["id"], sid)
            item = next(row for row in rows if row["item_id"]==13444)
            self.assertEqual(item["market"],50000)
            self.assertEqual(item["craft_cost"],7500)
            self.assertEqual(len(history(db,self.s,13444,7)),1)
            self.assertIsNone(latest(db,other.market))
            self.assertEqual(history(db,other,13444,7),[])
            self.assertEqual(db.execute("SELECT payload FROM snapshots").fetchone()["payload"], "guildwatch sentinel")

    def test_compact_market_history_read_is_scoped_bounded_and_verified(self):
        from auctionhouse.db import compact_history
        from auctionhouse import views
        current = now()
        catalog = load_catalog()
        other = replace(self.s,house=112,faction="horde")
        def capture(scope,price,at,verified=True):
            return save_snapshot(scope,[Offer(13444,1,20,price,"commodity")],
                                 catalog,at if verified else None,at)
        capture(self.s,1000,current-timedelta(days=8))
        capture(self.s,2000,current-timedelta(days=6,hours=1))
        capture(self.s,3000,current-timedelta(days=3,hours=1))
        capture(self.s,8000,current-timedelta(days=2),verified=False)
        capture(other,99999,current-timedelta(days=1))
        capture(self.s,4000,current)
        with connect(self.s) as db:
            shot = latest(db,self.s.market)
            self.assertEqual(compact_history(db,self.s,shot,[13444]),
                             {13444:[2000,None,None,3000,None,None,4000]})
            self.assertEqual(compact_history(db,self.s,shot,[]),{})
            self.assertEqual(compact_history(db,self.s,None,[13444]),{})
            projected=views.overview(db,self.s,{"ah_prices"},compact_market=True)
            row=projected["lookup"][13444]
            self.assertEqual(row["compact_trend"]["percent"],100)
            self.assertEqual(row["compact_listings"],1)
            self.assertEqual(row["units"],20)
            self.assertTrue(projected["fresh"])
            self.assertEqual(views.filter_items(projected["rows"],"13444","craftable"),[row])
            regular=views.overview(db,self.s,{"ah_prices"})
            self.assertNotIn("compact_trend",regular["lookup"][13444])

    def test_compact_history_is_168_hours_across_dst(self):
        from datetime import datetime, timezone
        from auctionhouse.db import compact_history
        catalog=load_catalog()
        # Europe/Berlin falls back within this seven-day window. An earlier
        # calendar-week cutoff would admit a bucket outside 0..6.
        current=datetime(2026,10,27,12,tzinfo=timezone.utc)
        for offset,price in ((timedelta(hours=168,minutes=30),100),
                             (timedelta(hours=167,minutes=30),200),
                             (timedelta(0),300)):
            at=current-offset
            save_snapshot(self.s,[Offer(13444,1,20,price,"commodity")],catalog,at,at)
        with connect(self.s) as db:
            db.execute("SET LOCAL TIME ZONE 'Europe/Berlin'")
            self.assertEqual(compact_history(db,self.s,latest(db,self.s.market),[13444]),
                             {13444:[200,None,None,None,None,None,300]})

    def test_unverified_history_does_not_drive_recommendations_and_recovers(self):
        from auctionhouse.db import snapshot_fresh
        from auctionhouse.events import window
        current=now()
        catalog=load_catalog()
        offer=[Offer(13444,1,100,50000,"commodity")]
        # Distinct unverified historical prices stay in storage, not references.
        first=save_snapshot(self.s,offer,catalog,None,current-timedelta(minutes=2))
        self.assertIsNotNone(first)
        with connect(self.s) as db:
            shot, rows=overview(db,self.s,catalog)
            self.assertFalse(snapshot_fresh(shot,current))
            self.assertEqual(next(row for row in rows if row["item_id"]==13444)["signal"],"insufficient")
            self.assertEqual(window(db,self.s,13444,current)["samples"],0)
        recovered=save_snapshot(self.s,offer,catalog,current-timedelta(minutes=1),current-timedelta(minutes=1))
        self.assertIsNotNone(recovered)
        self.assertNotEqual(first,recovered)
        self.assertIsNone(save_snapshot(self.s,offer,catalog,current-timedelta(minutes=1),current))
        with connect(self.s) as db:
            shot,rows=overview(db,self.s,catalog)
            self.assertTrue(snapshot_fresh(shot,current))
            self.assertEqual(next(row for row in rows if row["item_id"]==13444)["samples"],0)
            self.assertEqual(window(db,self.s,13444,current)["samples"],1)
            self.assertEqual(db.execute("SELECT count(*) AS n FROM ah_snapshots").fetchone()["n"],2)

    def test_settings_storage_and_safe_diagnostics(self):
        from auctionhouse.settings import save,load,diagnostics
        with self.backend.connect() as db:
            db.execute("CREATE TABLE portal_config(name text PRIMARY KEY,value text NOT NULL)")
            form=dict(revision="0",provider="openai",model="model",ai_key="fixture-secret",
                      poll_minutes="15",ai_minutes="30",news_minutes="15",ai_daily_limit="120")
            self.assertEqual(save(db,form),1)
            self.assertEqual(load(db)["ai_key"],"fixture-secret")
            result=diagnostics(db,"Forever:EU:PvE:Alliance",True)
            self.assertEqual(result["snapshot_count"],0)
            self.assertNotIn("fixture-secret",repr(result))
            self.assertTrue(result["key_present"])
            self.assertFalse(result["runtime_ready"])

    def test_shared_blizzard_budget_and_runtime_gate(self):
        from auctionhouse.scheduler import reserve_blizzard,runtime
        from auctionhouse.settings import save,preflight,Conflict,NAME,RECEIPT,DEFAULT,receipt,_digest
        import json
        from unittest.mock import patch
        with self.backend.connect() as db:
            db.execute("CREATE TABLE portal_config(name text PRIMARY KEY,value text NOT NULL)")
            db.execute("CREATE TABLE guilds(id text PRIMARY KEY,realm text,approved int)")
            db.execute("CREATE TABLE disabled_modules(guild_id text,module text)")
            db.execute("INSERT INTO guilds VALUES ('g','Forever:EU:PvE:Alliance',1)")
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
            db.execute("INSERT INTO portal_config VALUES ('blizzard_settings',%s)",
                       ('{"client":"fixture-id","secret":"fixture-value","origin":"https://example.invalid"}',))
            form=dict(revision="0",provider="none",model="",ai_key="",enabled="1",
                      poll_minutes="15",ai_minutes="30",news_minutes="15",ai_daily_limit="120")
        self.assertIsNone(runtime(self.backend.connect))
        with patch("auctionhouse.settings.RUNTIME_READY",True):
            self.assertIsNone(runtime(self.backend.connect))
            with self.backend.connect() as db:
                # A legacy enabled flag cannot start the worker after a future unlock.
                db.execute("INSERT INTO portal_config VALUES (%s,%s)",(NAME,json.dumps(dict(DEFAULT,revision=1,enabled=True))))
            self.assertIsNone(runtime(self.backend.connect))
            with self.backend.connect() as db:
                from auctionhouse.settings import activation_context
                context,blocker=activation_context(db)
                self.assertIsNone(blocker)
                legacy=dict(DEFAULT,revision=1,enabled=True)
                db.execute("INSERT INTO portal_config VALUES (%s,%s)",(RECEIPT,_digest({"version":1,"value":legacy,"context":context})))
            self.assertIsNone(runtime(self.backend.connect))
            with self.backend.connect() as db:
                value=dict(legacy,news_enabled=True)
                db.execute("UPDATE portal_config SET value=%s WHERE name=%s",(json.dumps(value),NAME))
                db.execute("UPDATE portal_config SET value=%s WHERE name=%s",(receipt(value,context),RECEIPT))
            self.assertIsNone(runtime(self.backend.connect))
            with self.backend.connect() as db:
                save(db,dict(form,revision="1",enabled="0"))
                form["revision"]="2"
                review=preflight(db,"session-a","fixture-signing-key",external_worker=True,now=1000)
                self.assertEqual(review["blockers"],[])
                self.assertIn("worker",preflight(db,"session-a","fixture-signing-key",external_worker=False)["blockers"])
                db.execute("UPDATE guilds SET realm='Forever:EU:PvP:Horde' WHERE id='g'")
                self.assertIn("market",preflight(db,"session-a","fixture-signing-key",external_worker=True)["blockers"])
                db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g'")
                db.execute("UPDATE guilds SET approved=0 WHERE id='g'")
                self.assertIn("site",preflight(db,"session-a","fixture-signing-key",external_worker=True)["blockers"])
                db.execute("UPDATE guilds SET approved=1 WHERE id='g'")
                db.execute("INSERT INTO disabled_modules VALUES ('g','auctionhouse')")
                self.assertIn("module",preflight(db,"session-a","fixture-signing-key",external_worker=True)["blockers"])
                db.execute("DELETE FROM disabled_modules WHERE guild_id='g'")
                self.assertFalse(review["activation_authorized"])
                self.assertNotIn("fixture-value",repr(review))
                self.assertIsNone(db.execute("SELECT value FROM portal_config WHERE name=%s",(RECEIPT,)).fetchone())
                approved=dict(form,preflight_token=review["token"],confirm_activation="auctionhouse")
                for bad,session,clock in ((form,"session-a",1000),(approved,"session-b",1000),
                                          (approved,"session-a",1601),(dict(approved,poll_minutes="30"),"session-a",1000),
                                          (dict(approved,provider="openai",model="model",ai_key="fixture"),"session-a",1000),
                                          (dict(approved,news_enabled="1"),"session-a",1000)):
                    with self.assertRaises(Conflict):
                        save(db,bad,sid=session,secret="fixture-signing-key",external_worker=True,now=clock)
                with self.assertRaises(Conflict):
                    save(db,approved,sid="session-a",secret="fixture-signing-key",external_worker=False,now=1000)
                db.execute("UPDATE portal_config SET value=%s WHERE name='blizzard_settings'",
                           ('{"client":"new-id","secret":"new-value","origin":"https://example.invalid"}',))
                with self.assertRaises(Conflict):
                    save(db,approved,sid="session-a",secret="fixture-signing-key",external_worker=True,now=1000)
                db.execute("UPDATE portal_config SET value=%s WHERE name='blizzard_settings'",
                           ('{"client":"fixture-id","secret":"fixture-value","origin":"https://example.invalid"}',))
                save(db,approved,sid="session-a",secret="fixture-signing-key",external_worker=True,now=1000)
                with self.assertRaises(Conflict):
                    save(db,approved,sid="session-a",secret="fixture-signing-key",external_worker=True,now=1000)
            cfg=runtime(self.backend.connect)
            self.assertEqual(cfg.settings.market,"eu:2:111")
            self.assertEqual(cfg.settings.blizzard_id,"fixture-id")
            self.assertEqual(cfg.settings.blizzard_secret,"fixture-value")
            self.assertFalse(cfg.settings.ai_enabled)
            self.assertFalse(cfg.settings.news_enabled)
            with self.backend.connect() as db:
                db.execute("INSERT INTO disabled_modules VALUES ('g','auctionhouse')")
            self.assertIsNone(runtime(self.backend.connect))
            with self.backend.connect() as db:
                db.execute("DELETE FROM disabled_modules WHERE guild_id='g'")
                save(db,dict(form,revision="3",enabled="0"))
                self.assertIsNone(db.execute("SELECT value FROM portal_config WHERE name=%s",(RECEIPT,)).fetchone())
            self.assertIsNone(runtime(self.backend.connect))
        self.assertIsNone(runtime(self.backend.connect))
        with patch("auctionhouse.scheduler._minute",return_value=123),ThreadPoolExecutor(max_workers=4) as threads:
            self.assertEqual(sum(threads.map(lambda _:reserve_blizzard(self.backend.connect),range(12))),8)

    def test_read_only_history_import_remaps_ids_and_preserves_history(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from auctionhouse.history_import import import_history,inventory
        source_schema="gw_ah_source_"+uuid4().hex
        dsn=os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        with psycopg.connect(dsn,autocommit=True) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(source_schema)))
        def cleanup_source():
            with psycopg.connect(dsn,autocommit=True) as db:
                db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(source_schema)))
        self.addCleanup(cleanup_source)
        source_dsn=make_conninfo(dsn,options="-c search_path="+source_schema)
        from auctionhouse.schema import migration_steps
        with psycopg.connect(source_dsn) as source:
            source.execute(migration_steps()[0][1].replace("ah_",""))
            source.execute("INSERT INTO snapshots(id,market,observed_at,source_at,fingerprint) VALUES (10,%s,now(),now(),'imported'),(11,'eu:2:999',now(),now(),'other')",(self.s.market,))
            source.execute("INSERT INTO prices(snapshot_id,item_id,units,listings,minimum,market,maximum,cheap_units) VALUES (10,13444,20,2,10000,12000,15000,1),(11,13444,20,2,99999,99999,99999,1)")
            from psycopg.types.json import Jsonb
            source.execute("INSERT INTO analyses(market,kind,target,snapshot_id,provider,model,payload) VALUES (%s,'market','all',10,'openai','m',%s)",(self.s.market,Jsonb(dict(summary="history",items=[]))))
            source.execute("INSERT INTO news(source_key,revision,topic,title,url,published_at,observed_at,body) VALUES ('forum:1','r','forum:1','Imported','https://us.forums.blizzard.com/en/wow/t/1/1',now(),now(),'evidence')")
            source.execute("INSERT INTO events(id,market,source_key,revision,topic,event_type,announced_at,prediction,provider,model) VALUES (10,%s,'forum:1','r','forum:1','raid',now(),%s,'openai','m')",(self.s.market,Jsonb(dict(summary="prediction",items=[]))))
            source.execute("INSERT INTO event_checks(event_id,stage,due_at,completed_at,result) VALUES (10,'announcement_1h',now(),now(),%s)",(Jsonb(dict(items=[])),))
        with self.backend.connect() as target:
            target.execute("INSERT INTO ah_snapshots(id,market,observed_at,fingerprint) VALUES (10,'eu:2:999',now(),'native')")
        with psycopg.connect(source_dsn) as source,self.backend.connect() as target:
            source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            self.assertEqual(inventory(source,self.s.market)["snapshots"],1)
            self.assertEqual(target.execute("SELECT count(*) FROM ah_snapshots").fetchone()[0],1)
            result=import_history(source,target,self.s.market)
            self.assertEqual(result["snapshots"],1)
            self.assertEqual(result["prices"],1)
            self.assertEqual(result["events"],1)
            self.assertEqual(result["analyses"],1)
            self.assertEqual(result["event_checks"],1)
        with psycopg.connect(source_dsn) as source,self.backend.connect() as target:
            source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            self.assertFalse(any(import_history(source,target,self.s.market).values()))
            row=target.execute("SELECT s.id,p.market FROM ah_prices p JOIN ah_snapshots s ON s.id=p.snapshot_id").fetchone()
            self.assertNotEqual(row[0],10)
            self.assertEqual(row[1],12000)
            self.assertEqual(target.execute("SELECT snapshot_id FROM ah_analyses").fetchone()[0],row[0])
            event=target.execute("SELECT id FROM ah_events").fetchone()[0]
            self.assertNotEqual(event,10)
            self.assertEqual(target.execute("SELECT event_id FROM ah_event_checks").fetchone()[0],event)
            self.assertEqual(target.execute("SELECT payload FROM snapshots").fetchone()[0],"guildwatch sentinel")
            self.assertEqual(target.execute("SELECT count(*) FROM ah_item_jobs").fetchone()[0],0)
        with psycopg.connect(source_dsn) as source:
            source.execute("UPDATE prices SET market=13000 WHERE snapshot_id=10")
        with self.assertRaises(ValueError),psycopg.connect(source_dsn) as source,self.backend.connect() as target:
            source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            import_history(source,target,self.s.market)
        with self.backend.connect() as target:
            self.assertEqual(target.execute("SELECT market FROM ah_prices").fetchone()[0],12000)

    def test_daily_budget_atomic(self):
        cfg = replace(self.s, ai_daily_limit=3)
        with ThreadPoolExecutor(max_workers=4) as threads:
            self.assertEqual(sum(threads.map(lambda _: spend(cfg), range(12))),3)
        self.assertFalse(spend(replace(cfg,house=112)))
