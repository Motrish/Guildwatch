from database import execute_portable
import datetime as dt
import json
import sqlite3
import unittest
from zoneinfo import ZoneInfo
import test_portal as fixture
from app import connect
from raid_series import dates,materialize,tick,migrate

class RaidSeriesTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        fixture.PortalTest.login(self)
        with connect() as db:
            execute_portable(db, "INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.c.get("/guild/g1/events/edit")
        with self.c.session_transaction() as s:self.csrf=s["csrf"]
    def test_dst(self):
        zone=ZoneInfo("Europe/Berlin")
        slots=dates(dt.datetime(2027,3,21,20,30),1,dt.date(2027,4,4),dt.datetime(2027,3,20),zone,21)
        self.assertEqual([x.hour for x,valid in slots],[20,20,20])
        self.assertTrue(all(valid for x,valid in slots))
        self.assertNotEqual(slots[0][0].replace(tzinfo=zone).utcoffset(),slots[1][0].replace(tzinfo=zone).utcoffset())
        invalid=dates(dt.datetime(2027,3,21,2,30),1,dt.date(2027,3,28),dt.datetime(2027,3,20),zone,21)
        self.assertEqual([valid for _,valid in invalid],[True,False])
    def test_lead_days_boundary(self):
        zone=ZoneInfo("Europe/Berlin")
        anchor=dt.datetime(2027,1,10,20,30)
        now=dt.datetime(2027,1,3,20,29)
        self.assertEqual(dates(anchor,1,None,now,zone),[])
        now+=dt.timedelta(minutes=1)
        self.assertEqual(dates(anchor,1,None,now,zone),[(anchor,True)])
        self.assertEqual(len(dates(anchor,1,None,now,zone,14)),2)

    def test_legacy_migration(self):
        with sqlite3.connect(":memory:") as db:
            execute_portable(db, "CREATE TABLE raid_series (guild_id TEXT,id TEXT,seed_id TEXT,anchor TEXT,weeks INTEGER,until_date TEXT,template TEXT,enabled INTEGER,revision INTEGER,PRIMARY KEY(guild_id,id),UNIQUE(guild_id,seed_id))")
            execute_portable(db, "INSERT INTO raid_series VALUES ('g','s','e','2027-01-10T20:30',1,'','{}',1,1)")
            migrate(db)
            migrate(db)
            self.assertEqual(execute_portable(db, "SELECT id,lead_days FROM raid_series").fetchone(),("s",7))

    def test_default_and_custom_lead_days(self):
        today=dt.datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None,second=0,microsecond=0)
        anchor=(today+dt.timedelta(days=2)).isoformat(timespec="minutes")
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=self.csrf,action="save",title="Lead time raid",event_type="raid",start=anchor)).status_code,302)
        with connect() as db:seed=json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])["events"][0]["id"]
        path="/guild/g1/series"
        form=dict(csrf=self.csrf,seed=seed,anchor=anchor,weeks="1",action="save",confirm="1")
        for invalid in ("0","366","1.5","bad"):
            self.assertEqual(self.c.post(path,data=dict(form,lead_days=invalid)).status_code,400)
        self.assertEqual(self.c.post(path,data=form).status_code,303)
        with connect() as db:
            sid,rev,lead=execute_portable(db, "SELECT id,revision,lead_days FROM raid_series").fetchone()
            self.assertEqual(lead,7)
            self.assertEqual(len(json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])["events"]),1)
        self.assertEqual(self.c.post(path,data=dict(form,series=sid,revision=rev,lead_days="14")).status_code,303)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT lead_days FROM raid_series").fetchone()[0],14)
            self.assertEqual(len(json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])["events"]),2)
        self.assertEqual(self.c.post(path,data=dict(form,series=sid,revision=rev+1,lead_days="1")).status_code,303)
        with connect() as db:
            self.assertEqual(len(json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])["events"]),2)
        self.assertEqual(tick(connect),0)

    def test_preview_save_exception_stop_and_permissions(self):
        today=dt.datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None,second=0,microsecond=0)
        anchor=(today+dt.timedelta(days=2)).replace(hour=20,minute=30).isoformat(timespec="minutes")
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=self.csrf,action="save",title="Series raid",event_type="raid",start=anchor)).status_code,302)
        with connect() as db:seed=json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])["events"][0]["id"]
        path="/guild/g1/series"
        form=dict(csrf=self.csrf,seed=seed,anchor=anchor,weeks="1",lead_days="21",until_date=(today.date()+dt.timedelta(days=16)).isoformat())
        self.assertEqual(self.c.post(path,data=dict(form,action="preview")).status_code,200)
        with connect() as db:self.assertEqual(execute_portable(db, "SELECT count(*) FROM raid_series").fetchone()[0],0)
        self.assertEqual(self.c.post(path,data=dict(form,action="save")).status_code,400)
        self.assertEqual(self.c.post(path,data=dict(form,action="save",confirm="1")).status_code,303)
        self.assertEqual(tick(connect),0)
        with connect() as db:
            sid,rev=execute_portable(db, "SELECT id,revision FROM raid_series").fetchone()
            data=json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])
            self.assertEqual(len(data["events"]),3)
            victim=data["events"][1]
            execute_portable(db, "INSERT INTO event_signups VALUES ('g1',?,1,'main','Main','T',6,'')",(seed,))
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=self.csrf,action="delete",id=victim["id"],revision=1,confirm="1")).status_code,302)
        self.assertEqual(tick(connect),0)
        self.assertEqual(self.c.post(path,data=dict(form,action="save",confirm="1",series=sid,revision=rev,weeks="2")).status_code,303)
        self.assertEqual(self.c.post(path,data=dict(csrf=self.csrf,action="stop",series=sid,revision=rev,confirm="1")).status_code,409)
        self.assertEqual(self.c.post(path,data=dict(csrf=self.csrf,action="stop",series=sid,revision=rev+1,confirm="1")).status_code,303)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT status FROM event_signups WHERE event_id=?",(seed,)).fetchone()[0],6)
            self.assertNotIn(victim["id"],[e["id"] for e in json.loads(execute_portable(db, "SELECT payload FROM snapshots").fetchone()[0])["events"]])
            execute_portable(db, "UPDATE users SET admin=0 WHERE id=1")
            execute_portable(db, "UPDATE guilds SET owner=NULL WHERE id='g1'")
        self.assertEqual(self.c.post(path,data=dict(csrf=self.csrf,action="stop",series=sid,revision=rev+2,confirm="1")).status_code,404)

    def test_parallel_scheduler_and_reopen_preserve_occurrences(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from hashlib import sha256
        now=dt.datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None,second=0,microsecond=0)
        anchor=(now+dt.timedelta(days=2)).replace(hour=20,minute=30)
        start=anchor.isoformat(timespec="minutes")
        template=dict(title="Parallel fixture",eventType="raid",capacity=40,roleLimits={})
        with connect() as db:
            execute_portable(db, "INSERT INTO raid_series (guild_id,id,seed_id,anchor,weeks,until_date,template,lead_days) VALUES (?,?,?,?,?,?,?,?)",
                       ("g1","parallel-fixture","web-seed",start,1,"",json.dumps(template),7))
        barrier=Barrier(2)
        def worker():
            barrier.wait(timeout=10)
            return tick(connect)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:worker(),range(2)))
        self.assertEqual(sorted(results),[0,1])
        eid="web-series-"+sha256(("parallel-fixture:"+anchor.date().isoformat()).encode()).hexdigest()[:32]
        with connect() as db:
            data=json.loads(execute_portable(db, "SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            self.assertEqual([e["id"] for e in data["events"]],[eid])
            self.assertEqual(execute_portable(db, "SELECT count(*) FROM raid_series_occurrences WHERE series_id='parallel-fixture'").fetchone()[0],1)
            execute_portable(db, "INSERT INTO event_signups VALUES ('g1',?,1,'main','Main','T',6,'')",(eid,))
        # New connections simulate repeated scheduler invocations after a restart.
        self.assertEqual(tick(connect),0)
        self.assertEqual(tick(connect),0)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT status FROM event_signups WHERE event_id=?",(eid,)).fetchone()[0],6)
            data=json.loads(execute_portable(db, "SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            self.assertEqual([e["id"] for e in data["events"]],[eid])

    def test_missing_ledger_conflict_preserves_existing_event(self):
        from hashlib import sha256
        from werkzeug.exceptions import Conflict
        now=dt.datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None,second=0,microsecond=0)
        anchor=(now+dt.timedelta(days=2)).replace(hour=20,minute=30)
        eid="web-series-"+sha256(("conflict-fixture:"+anchor.date().isoformat()).encode()).hexdigest()[:32]
        existing=dict(id=eid,source="web",revision=2,title="Existing edited raid",startTime=anchor.isoformat(),participantsComplete=True,participants=[])
        payload=json.dumps(dict(events=[existing],exportedAt=1))
        with connect() as db:
            execute_portable(db, "INSERT INTO raid_series (guild_id,id,seed_id,anchor,weeks,until_date,template,lead_days) VALUES (?,?,?,?,?,?,?,?)",
                       ("g1","conflict-fixture","web-seed",anchor.isoformat(timespec="minutes"),1,"",json.dumps(dict(title="Original")),7))
            execute_portable(db, "INSERT INTO snapshots VALUES ('Forever','Guild A',1,?)",(payload,))
            execute_portable(db, "INSERT INTO event_signups VALUES ('g1',?,1,'main','Main','T',6,'')",(eid,))
        # Never guess whether an untracked deterministic ID belongs to this series.
        with self.assertRaises(Conflict):tick(connect)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0],payload)
            self.assertEqual(execute_portable(db, "SELECT count(*) FROM raid_series_occurrences WHERE series_id='conflict-fixture'").fetchone()[0],0)
            self.assertEqual(execute_portable(db, "SELECT status FROM event_signups WHERE event_id=?",(eid,)).fetchone()[0],6)
