import unittest
import json
import re
from app import app,connect
import test_portal as fixture
from raid_signup import guest_context,guest_respond,discord_respond
from werkzeug.exceptions import HTTPException

class DiscordGuestTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        fixture.PortalTest.login(self)
        self.server="123456789012345678";self.channel="223456789012345678";self.message="323456789012345678"
        self.actor="423456789012345678";self.other="523456789012345678"
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            db.execute("INSERT INTO discord_config(guild_id,server_id,raid_channel,enabled) VALUES ('g1',?,?,1)",(self.server,self.channel))
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1",follow_redirects=True).text).group(1)
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00",capacity="1")).status_code,302)
        with connect() as db:
            self.eid=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]["id"]
            db.execute("INSERT INTO discord_raid_posts VALUES (?,?,?,?,?,?)",("g1",self.eid,self.server,self.channel,self.message,"1:fixture"))
        self.args=dict(csrf=csrf,event=self.eid,character="main",role="H",revision="1",status="6")
    def guest(self,actor,status,**kw):
        return guest_respond(connect,self.server,self.channel,self.message,actor,status,**kw)
    def test_guest_lifecycle_and_shared_limit(self):
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration",display_name="PrivateDiscordFixture"),"6")
        self.assertEqual(guest_context(connect,self.server,self.channel,self.message,self.actor)["name"],"Guestfixture")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT status FROM event_signups").fetchone()[0],5)
            self.assertEqual(db.execute("SELECT count(*) FROM users").fetchone()[0],1)
            payload=db.execute("SELECT payload FROM snapshots").fetchone()[0]
            self.assertNotIn(self.actor,payload)
            self.assertNotIn("PrivateDiscordFixture",payload)
        with self.assertRaises(HTTPException):self.guest(self.other,"6",name="Guestfixture",spec="shaman_restoration")
        with self.assertRaises(HTTPException):self.guest(self.other,"6",name="Main",spec="shaman_restoration")
        self.assertEqual(self.guest(self.actor,"remove"),"remove")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        self.assertEqual(self.guest(self.actor,"6"),"5")
        with connect() as db:self.assertEqual(db.execute("SELECT status FROM event_signups").fetchone()[0],6)
    def test_disabled_and_linked_fail_closed(self):
        with connect() as db:db.execute("INSERT INTO disabled_modules VALUES ('g1','discord')")
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        with connect() as db:
            db.execute("DELETE FROM disabled_modules WHERE guild_id='g1'")
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-leader',?,'example',0)",(self.actor,))
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)
