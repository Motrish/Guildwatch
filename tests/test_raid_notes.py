import unittest
import json
import re
import time
from app import app,connect
import test_portal as fixture

class RaidNoteTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        fixture.PortalTest.login(self)
        self.server="123456789012345678"
        self.channel="223456789012345678"
        self.message="323456789012345678"
        self.actor="423456789012345678"
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            db.execute("INSERT INTO bnet_main VALUES ('g1',1,'main')")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',100,'main','Main',%s)",(int(time.time()),))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',100,'SHAMAN')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','main',1,'eu',100)")
            db.execute("INSERT INTO discord_config(guild_id,server_id,raid_channel,enabled) VALUES ('g1',%s,%s,1)",(self.server,self.channel))
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-leader',%s,'example',0)",(self.actor,))
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (2,'spectator','',0)")
            db.execute("UPDATE guilds SET classes=1 WHERE id='g1'")
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1",follow_redirects=True).text).group(1)
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00")).status_code,302)
        with connect() as db:
            self.eid=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]["id"]
            db.execute("INSERT INTO discord_raid_posts VALUES (%s,%s,%s,%s,%s,%s)",("g1",self.eid,self.server,self.channel,self.message,"1:fixture"))
        self.args=dict(csrf=csrf,event=self.eid,character="main",spec="shaman_restoration",revision="1")
    def reply(self,status,**kw):
        return self.c.post("/guild/g1/events/respond",data=dict(self.args,status=status,**kw))
    def note(self):
        with connect() as db:
            row=db.execute("SELECT note FROM raid_signup_notes WHERE event_id=%s",(self.eid,)).fetchone()
            return row[0] if row else None
    def test_private_note_lifecycle(self):
        secret="<script>PrivateFixture</script>"
        self.assertEqual(self.reply("8",note=secret).status_code,302)
        self.assertEqual(self.note(),secret)
        with connect() as db:
            self.assertNotIn("PrivateFixture",db.execute("SELECT payload FROM snapshots").fetchone()[0])
        page=self.c.get("/guild/g1",follow_redirects=True).text
        self.assertIn("&lt;script&gt;PrivateFixture",page)
        self.assertNotIn(secret,page)
        self.assertNotIn("PrivateFixture",self.c.get("/api/v1/guilds/g1/events").text)
        guest=app.test_client()
        self.assertNotIn("PrivateFixture",guest.get("/guild/g1",follow_redirects=True).text)
        with guest.session_transaction() as s:s["sid"]=fixture.fixture_session("spectator")
        self.assertNotIn("PrivateFixture",guest.get("/guild/g1",follow_redirects=True).text)
        self.assertEqual(self.reply("9").status_code,302)
        self.assertEqual(self.note(),secret)
        self.assertEqual(self.reply("9",note="x"*161).status_code,400)
        self.assertEqual(self.note(),secret)
        self.assertEqual(self.reply("6").status_code,302)
        self.assertIsNone(self.note())
        self.assertEqual(self.reply("8",note="again").status_code,302)
        self.assertEqual(self.reply("remove").status_code,302)
        self.assertIsNone(self.note())
    def test_discord_ticket_and_note(self):
        from raid_signup import discord_choices,discord_respond
        from werkzeug.exceptions import HTTPException
        args=(connect,self.server,self.channel,self.message,self.actor)
        *_,ticket=discord_choices(*args,with_ticket=True)
        self.assertEqual(discord_respond(*args,"8",spec="shaman_restoration",ticket=ticket,note="private"),"8")
        self.assertEqual(self.note(),"private")
        with self.assertRaises(HTTPException):
            discord_respond(*args,"8",spec="shaman_restoration",ticket=ticket,note="replay")
        self.assertEqual(self.note(),"private")
        _,_,_,old,ticket=discord_choices(*args,with_ticket=True)
        self.assertEqual(old["note"],"private")
        self.assertEqual(discord_respond(*args,"8",spec="shaman_restoration",ticket=ticket,note=""),"8")
        self.assertIsNone(self.note())

    def test_board_notification_commit_noop_rollback_and_private_note(self):
        from raid_board_updates import connection,decode,notify
        from raid_signup import discord_respond
        from werkzeug.exceptions import HTTPException
        with connection() as listener:
            listener.execute("LISTEN guildwatch_raid_board_v1")
            def notices(timeout=0.25):
                return [decode(n.payload) for n in listener.notifies(timeout=timeout,stop_after=10)]
            expected=[("g1",self.eid)]
            self.assertEqual(self.reply("8",note="first").status_code,302)
            self.assertEqual(notices(),expected)
            self.assertEqual(self.reply("8",note="first").status_code,302)
            self.assertEqual(notices(),[])
            self.assertEqual(self.reply("8",note="second").status_code,302)
            self.assertEqual(notices(),expected)
            self.assertEqual(self.reply("9",note="x"*161).status_code,400)
            self.assertEqual(notices(),[])
            self.assertEqual(self.note(),"second")
            self.assertEqual(self.reply("8",spec="shaman_elemental").status_code,302)
            self.assertEqual(notices(),expected)
            args=(connect,self.server,self.channel,self.message,self.actor)
            self.assertEqual(discord_respond(*args,"9",spec="shaman_restoration"),"9")
            self.assertEqual(notices(),expected)
            self.assertEqual(discord_respond(*args,"9",spec="shaman_restoration"),"9")
            self.assertEqual(notices(),[])
            with self.assertRaises(HTTPException):
                discord_respond(connect,self.server,self.channel,self.message,"999999999999999999","6")
            self.assertEqual(notices(),[])
            self.assertEqual(self.reply("remove").status_code,302)
            self.assertEqual(notices(),expected)
            self.assertEqual(self.reply("remove").status_code,302)
            self.assertEqual(notices(),[])
            with self.assertRaises(RuntimeError):
                with connect() as db:
                    notify(db,"g1",self.eid)
                    raise RuntimeError("force rollback")
            self.assertEqual(notices(),[])
            with connect() as db:
                notify(db,"g1",self.eid)
                notify(db,"g1",self.eid)
            self.assertEqual(notices(),expected)
