import unittest
import json
import re
from app import app,connect
import test_portal as fixture

class RaidNoteTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        fixture.PortalTest.login(self)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1",follow_redirects=True).text).group(1)
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00")).status_code,302)
        with connect() as db:self.eid=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]["id"]
        self.args=dict(csrf=csrf,event=self.eid,character="main",role="H",revision="1")
    def reply(self,status,**kw):
        return self.c.post("/guild/g1/events/respond",data=dict(self.args,status=status,**kw))
    def test_private_note_lifecycle(self):
        secret="<script>PrivateFixture</script>"
        self.assertEqual(self.reply("8",note=secret).status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT note FROM raid_signup_notes WHERE event_id=?",(self.eid,)).fetchone()[0],secret)
            self.assertNotIn("PrivateFixture",db.execute("SELECT payload FROM snapshots").fetchone()[0])
        page=self.c.get("/guild/g1",follow_redirects=True).text
        self.assertIn("&lt;script&gt;PrivateFixture",page)
        self.assertNotIn(secret,page)
        self.assertNotIn("PrivateFixture",app.test_client().get("/api/v1/guilds/g1/events").text)
        self.assertEqual(self.reply("9").status_code,302)
        with connect() as db:self.assertEqual(db.execute("SELECT note FROM raid_signup_notes").fetchone()[0],secret)
        self.assertEqual(self.reply("9",note="x"*161).status_code,400)
        self.assertEqual(self.reply("6").status_code,302)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM raid_signup_notes").fetchone()[0],0)
        self.assertEqual(self.reply("8",note="again").status_code,302)
        self.assertEqual(self.reply("remove").status_code,302)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM raid_signup_notes").fetchone()[0],0)
