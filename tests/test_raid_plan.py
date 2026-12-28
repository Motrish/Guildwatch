import json
import unittest
from werkzeug.exceptions import HTTPException
import test_portal as fixture
from app import app,connect
from raid_plan import signups,signature,head,save,published

class RaidPlanTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        fixture.PortalTest.login(self)
        self.e=dict(id="web-plan",source="web",revision=1,title="Planning raid",startTime="2099-12-11T20:00:00",capacity=2,roleLimits={"T":1},participantsComplete=True,participants=[])
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO users VALUES (2,'planner-member','',0)")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-plan',1,'main','Main','T',6,'')")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-plan',2,'alt','Alt','H',5,'')")
            db.execute("INSERT INTO snapshots VALUES ('Forever','Guild A',1,%s)",(json.dumps(dict(events=[self.e],exportedAt=1)),))
        self.path="/guild/events/plan"
        self.assertEqual(self.c.get(self.path+"?id=web-plan").status_code,200)
        with self.c.session_transaction() as s:self.csrf=s["csrf"]
    def form(self):
        with connect() as db:
            return dict(csrf=self.csrf,id="web-plan",revision=str(head(db,"g1","web-plan")["revision"]),source=signature(self.e,signups(db,"g1","web-plan")),position_1="1",position_2="0")
    def test_publish_separate_and_conflicts(self):
        form=self.form()
        with connect() as db:before=signups(db,"g1","web-plan")
        self.assertEqual(self.c.post(self.path,data=dict(form,action="save")).status_code,303)
        with connect() as db:self.assertIsNone(published(db,"g1",self.e))
        self.assertEqual(self.c.post(self.path,data=dict(form,action="publish",confirm="1")).status_code,409)
        form=self.form()
        self.assertEqual(self.c.post(self.path,data=dict(form,action="publish")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=dict(form,action="publish",confirm="1",position_2="1")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=dict(form,action="publish",confirm="1",position_2="3")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=dict(form,action="publish",confirm="1",spec_2="mage_fire")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=dict(form,action="publish",confirm="1")).status_code,303)
        with connect() as db:
            self.assertEqual(signups(db,"g1","web-plan"),before)
            self.assertEqual([(p["name"],p["position"]) for p in published(db,"g1",self.e)],[("Main",1),("Alt",0)])
        self.assertIn("Veröffentlichte Aufstellung",self.c.get("/guild/g1",follow_redirects=True).text)
        self.assertNotIn("Veröffentlichte Aufstellung",app.test_client().get("/guild/g1",follow_redirects=True).text)
        stale=self.form()
        with connect() as db:
            db.execute("UPDATE event_signups SET status=2 WHERE user_id=2")
            self.assertIsNone(published(db,"g1",self.e))
        self.assertEqual(self.c.post(self.path,data=dict(stale,action="save")).status_code,409)
        self.assertNotIn("Veröffentlichte Aufstellung",self.c.get("/guild/g1",follow_redirects=True).text)
    def test_forty_slots_and_server_side_limits(self):
        with connect() as db:
            data=json.loads(db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            data["events"][0]["capacity"]=40
            self.e["capacity"]=40
            db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(data),))
        page=self.c.get(self.path+"?id=web-plan")
        self.assertEqual(page.text.count('class="raid-plan-group"'),8)
        self.assertEqual(page.text.count('class="raid-plan-slot"'),40)
        self.assertEqual(self.c.post(self.path,data=dict(self.form(),action="save",position_1="40",position_2="41")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=dict(self.form(),action="save",position_1="40",position_2="0")).status_code,303)
        with connect() as db:
            self.assertEqual(db.execute("SELECT position FROM raid_plan_positions WHERE stage='draft' AND user_id=1").fetchone()[0],40)
            self.assertEqual(db.execute("SELECT status FROM event_signups WHERE user_id=1").fetchone()[0],6)
    def test_unauthorized_and_disable(self):
        form=self.form()
        with connect() as db:db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
        self.assertEqual(self.c.post(self.path,data=dict(form,action="save")).status_code,404)
        with connect() as db:
            db.execute("DELETE FROM disabled_modules")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
            db.execute("UPDATE guilds SET owner=NULL WHERE id='g1'")
        self.assertEqual(self.c.post(self.path,data=dict(form,action="save")).status_code,404)

    def test_plan_render_does_not_refresh_roster_inside_read_transaction(self):
        from unittest.mock import patch
        import time
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("UPDATE snapshots SET realm='Forever:EU:PvE:Alliance' WHERE guild='Guild A'")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",
                       (int(time.time()),json.dumps([dict(id=101,name="Main",slug="main",classToken="PALADIN")])))
        with patch("battlenet.refresh_roster",side_effect=AssertionError("render must not refresh")) as refresh:
            response=self.c.get(self.path+"?id=web-plan")
            self.assertEqual(response.status_code,200)
            self.assertIn("Main",response.text)
            refresh.assert_not_called()
        self.assertEqual(self.c.post(self.path,data=dict(self.form(),action="save")).status_code,303)

    def test_inactive_assignment_storage_never_exposed_or_overwritten_by_legacy_editor(self):
        self.assertEqual(self.c.post(self.path,data=dict(self.form(),action="publish",confirm="1")).status_code,303)
        with connect() as db:
            db.execute("INSERT INTO raid_assignment_stages VALUES ('g1','web-plan','draft',2,%s,%s)",("a"*64,"b"*64))
            db.execute("INSERT INTO raid_assignment_raids(guild_id,event_id,stage,raid_count,raid_index,capacity) VALUES ('g1','web-plan','draft',2,1,20),('g1','web-plan','draft',2,2,20)")
            db.execute("UPDATE raid_plan_positions SET assignment_stage='draft',raid_index=2,raid_capacity=20 WHERE guild_id='g1' AND event_id='web-plan' AND stage='draft' AND user_id=1")
            # An unrelated inactive draft does not hide an already released legacy plan.
            self.assertIsNotNone(published(db,"g1",self.e))
        previous=self.form()
        self.assertEqual(self.c.get(self.path+"?id=web-plan").status_code,409)
        for action in ("save","publish","unpublish"):
            self.assertEqual(self.c.post(self.path,data=dict(previous,action=action,confirm="1")).status_code,409)
        with connect() as db:
            self.assertEqual(db.execute("SELECT raid_index FROM raid_plan_positions WHERE guild_id='g1' AND event_id='web-plan' AND stage='draft' AND user_id=1").fetchone()[0],2)
            db.execute("INSERT INTO raid_assignment_stages VALUES ('g1','web-plan','published',2,%s,%s)",("a"*64,"b"*64))
            self.assertIsNone(published(db,"g1",self.e))
        self.assertNotIn("Veröffentlichte Aufstellung",self.c.get("/guild/g1",follow_redirects=True).text)
