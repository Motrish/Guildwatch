import json
import os, tempfile, time, unittest, re
from pathlib import Path
tmp = tempfile.TemporaryDirectory()
os.environ["GUILDSYNC_DB"] = str(Path(tmp.name)/"test.db")
from app import app, connect
from werkzeug.security import generate_password_hash
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs, urlencode
from html import unescape
from hashlib import sha256
from secrets import token_urlsafe

ORIGIN='https://guildsync.motrish.de'

def fixture_session(username='leader'):
    sid=token_urlsafe(32)
    with connect() as db:
        uid=db.execute('SELECT id FROM users WHERE username=?',(username,)).fetchone()[0]
        subject='fixture-'+username
        db.execute('INSERT OR IGNORE INTO bnet_identity VALUES (?,?)',(subject,uid))
        db.execute('INSERT INTO web_sessions VALUES (?,?,?,?,?)',(sha256(sid.encode()).hexdigest(),uid,int(time.time())+3600,1,sha256(subject.encode()).hexdigest()))
    return sid

class PortalTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,SESSION_COOKIE_SECURE=False,BNET_ORIGIN=ORIGIN,GUILD_STORAGE_LIMIT=16*1024*1024,GUILD_DAILY_UPLOAD_LIMIT=64*1024*1024)
        with connect() as db:
            for table in ("disabled_modules","guild_roles","dashboard_calendar","event_signups","armory_quest_catalog","bnet_auth_flow","bnet_recovery","bnet_access","bnet_main","bnet_identity","bnet_claims","bnet_characters","bnet_state","bnet_rosters","armory_visibility","armory_stat_history","armory_history","armory_static","armory_sections","armory_section_attempt","account_calendars","character_claims","claim_requests","armory_attempt","armory_cache","web_sessions","security_audit","upload_budget","discord_link_codes","discord_account_links","discord_raid_posts","discord_baseline","discord_seen","discord_config","raid_role_visibility","guild_view_data","guild_view_visibility","item_tooltips","item_catalog","ginvite_crafters","recipe_visibility","recipe_catalog","ginvite_rosters","ginvite_visibility","personal_feeds","hidden_events","members","guild_keys","guilds","users","attempts","snapshots"):
                db.execute("DELETE FROM "+table)
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (1,'leader',?,1)",(generate_password_hash("test-password-123"),))
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar,names,statuses) VALUES ('g1','Forever','Guild A',1,1,'public',1,1,1)")
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar) VALUES ('g2','Forever','Guild B',1,1,'private',1)")
            import hashlib
            for key,kind in (("upload-key","upload"),("read-key","calendar")):
                db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1',?,?,?,0)",(hashlib.sha256(key.encode()).hexdigest(),kind,kind))
            db.execute("DELETE FROM portal_config WHERE name IN ('site_guild','setup_token','site_logo','site_preferences','blizzard_settings')")
        self.c=app.test_client()
        self.payload=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=int(time.time()),events=[dict(id="1",title="Test raid",startTime="2099-12-11T20:00:00",description="Test",participantsComplete=True,participants=[dict(name="Testmage",status=6,level=60,**{"class":"MAGE"})])])
    def test_setup_single_guild(self):
        import hashlib
        with connect() as db:
            db.execute("DELETE FROM guild_keys")
            db.execute("DELETE FROM guilds")
            db.execute("DELETE FROM users")
            db.execute("INSERT OR REPLACE INTO portal_config VALUES ('setup_token',?)",
                       (hashlib.sha256(b"setup").hexdigest(),))
        self.addCleanup(self.clear_setup_config)
        def csrf(path):
            return re.search(r'name="csrf" value="([^"]+)"',self.c.get(path).text).group(1)
        data=dict(csrf=csrf("/setup"),username="leader",password="test-password-123",
                  token="setup",name="A & B",region="EU",ruleset="PvE",faction="Alliance")
        self.assertEqual(self.c.post("/setup",data={**data,"region":"bad"}).status_code,400)
        self.oauth(self.c,path="/setup",subject="fixture-setup",data=data)
        with connect() as db:
            gid,visibility=db.execute("SELECT id,visibility FROM guilds").fetchone()
            self.assertEqual(visibility,"private")
        self.assertEqual(self.c.get("/setup").status_code,404)
        self.assertEqual(self.c.get("/").location,"/dashboard")
        page=app.test_client().get("/").text
        self.assertIn("A &amp; B",page)
        self.assertNotIn("Gilden suchen",page)
        data["csrf"]=csrf("/dashboard")
        self.assertEqual(self.c.post("/guilds",data=data).status_code,409)
        self.assertEqual(self.c.post(f"/guild/{gid}/keys",data=dict(csrf=data["csrf"],kind="upload")).status_code,410)
        self.assertEqual(self.upload().status_code,410)
        self.assertEqual(self.c.post("/api/v1/sync/ginvite").status_code,410)
        self.assertEqual(self.c.get("/api/v1/sync/status").status_code,410)

    def test_guild_roles(self):
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO users VALUES (2,'helper',?,0)",(generate_password_hash("test-password-123"),))
            db.execute("INSERT INTO users VALUES (3,'outsider','unused',0)")
            key = db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','member-key','viewer','helper',0)").lastrowid
            db.execute("INSERT INTO members VALUES ('g1',2,?)",(key,))
        self.login()
        member = app.test_client()
        visitor = app.test_client()
        roles = "/guild/g1/roles"
        edit = "/guild/g1/events/edit"
        def csrf(client,path):
            return re.search(r'name="csrf" value="([^"]+)"',client.get(path).text).group(1)
        self.assertIn("helper",self.c.get(roles).text)
        self.assertNotIn("outsider",self.c.get(roles).text)
        owner_csrf = csrf(self.c,roles)
        with member.session_transaction() as s:s["sid"]=fixture_session("helper")
        member_csrf = csrf(member,"/dashboard")
        def assign(uid,role,previous="member"):
            return self.c.post(f"{roles}/{uid}",data=dict(csrf=owner_csrf,role=role,previous=previous))
        self.assertEqual(assign(1,"officer").status_code,404)
        self.assertEqual(assign(3,"officer").status_code,404)
        self.assertEqual(assign(2,"admin").status_code,400)
        self.assertEqual(member.get(edit).status_code,404)
        self.assertEqual(assign(2,"officer").status_code,302)
        self.assertEqual(assign(2,"raid_leader").status_code,409)
        self.assertEqual(member.get("/guild/g1/claims").status_code,200)
        with connect() as db:
            db.execute("INSERT INTO claim_requests VALUES (42,'g1',2,'alt','[]',0)")
        self.assertEqual(member.post("/guild/g1/claims/42",data=dict(csrf=member_csrf,action="reject")).status_code,302)
        self.assertEqual(member.get(roles).status_code,404)
        self.assertEqual(member.post(roles+"/2",data=dict(csrf=member_csrf,role="raid_leader",previous="officer")).status_code,404)
        self.assertEqual(member.get("/guild/g1/settings").status_code,404)
        self.assertEqual(member.get("/admin").status_code,403)
        self.assertEqual(member.get(edit).status_code,404)
        self.assertEqual(assign(2,"raid_leader","officer").status_code,302)
        self.assertIn(edit,member.get("/guild/g1").text)
        self.assertEqual(member.get("/guild/g1/claims").status_code,404)
        self.assertEqual(member.get("/guild/g2/events/edit").status_code,404)
        data = dict(csrf=member_csrf,action="save",title="Test raid",event_type="raid",start="2099-12-11T20:00")
        self.assertEqual(member.post(edit,data=data).status_code,302)
        event_id = self.c.get("/api/v1/guilds/g1/events").json["events"][0]["id"]
        self.assertEqual(member.post("/guild/g1/event-visibility",data=dict(csrf=member_csrf,event_id=event_id,hidden="1")).status_code,302)
        self.assertIn("Test raid",member.get("/guild/g1").text)
        self.assertEqual(member.get("/api/v1/guilds/g1/events").json["events"],[])
        self.assertEqual(visitor.get("/guild/g1").status_code,404)
        self.assertEqual(assign(2,"member","raid_leader").status_code,302)
        self.assertEqual(member.post(edit,data=data).status_code,404)
        self.assertEqual(assign(2,"raid_leader").status_code,302)
        self.assertEqual(self.c.post(f"/guild/g1/keys/{key}/revoke",data=dict(csrf=owner_csrf)).status_code,302)
        self.assertEqual(member.post(edit,data=data).status_code,404)
        with connect() as db:
            self.assertIsNone(db.execute("SELECT role FROM guild_roles WHERE user_id=2").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM security_audit WHERE action='role.assign.raid_leader.2' AND actor=1").fetchone())

    def test_module_switches(self):
        from discord_bot import configs, current_config
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO guild_view_visibility VALUES ('g1','loot',1)")
            db.execute("INSERT INTO guild_view_data VALUES ('g1','loot',1,'[]')")
            db.execute("INSERT INTO discord_config(guild_id,server_id,loot_news) VALUES ('g1','123456789012345678',1)")
        self.login()
        page=self.c.get("/admin").text
        csrf=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
        keys=re.findall(r'name="enabled" value="([^"]+)"',page)
        self.assertEqual(len(keys),7)
        def save(enabled, previous=""):
            return self.c.post("/admin/modules",data=dict(csrf=csrf,enabled=enabled,confirm="modules",previous=previous)).status_code
        self.assertEqual(save(["unknown"]),400)
        self.assertEqual(save(["discord"]),302)
        self.assertEqual(save(keys),409)
        self.assertEqual(current_config("g1")["loot_news"],0)
        self.assertNotIn("Meine Termine",self.c.get("/dashboard").text)
        self.assertEqual(self.c.post("/dashboard/calendar",data=dict(csrf=csrf,mode="all")).status_code,404)
        self.assertEqual(self.c.get("/guild/g1/modules/loot").status_code,404)
        self.assertNotIn("/modules/loot",self.c.get("/guild/g1/overview").text)
        self.assertEqual(self.c.post("/guild/g1/module-visibility",data=dict(csrf=csrf,delete="loot")).status_code,404)
        self.assertEqual(self.c.post("/guild/g1/module-visibility",data=dict(csrf=csrf)).status_code,302)
        self.assertEqual(save([],",".join(sorted(set(keys)-{"discord"}))),302)
        self.assertEqual(configs(),[])
        self.assertIsNone(current_config("g1"))
        self.assertEqual(self.c.post("/guild/g1/discord",data=dict(csrf=csrf)).status_code,404)
        self.assertNotIn("Discord-Integration",self.c.get("/guild/g1/settings").text)
        all_disabled=",".join(sorted(keys))
        self.assertEqual(save(keys,all_disabled),302)
        self.assertEqual(current_config("g1")["loot_news"],1)
        self.assertEqual(app.test_client().get("/guild/g1/modules/loot").status_code,200)
        with connect() as db:
            self.assertEqual(db.execute("SELECT payload FROM guild_view_data WHERE module='loot'").fetchone()[0],"[]")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(save([]),403)

    def test_control_center(self):
        import io
        from PIL import Image
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.assertEqual(self.c.get("/admin").status_code,403)
        self.login()
        page=self.c.get("/admin")
        self.assertEqual(page.status_code,200)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        data=dict(csrf=csrf,theme="forest",registration="closed",welcome="<Test>")
        self.assertEqual(self.c.post("/admin",data={**data,"theme":"bad"}).status_code,400)
        self.assertEqual(self.c.post("/admin",data={**data,"logo":(io.BytesIO(b"bad"),"x.png")}).status_code,400)
        self.assertEqual(app.test_client().get("/register").status_code,200)
        logo=io.BytesIO()
        Image.new("RGB",(400,200),"red").save(logo,"JPEG")
        logo.seek(0)
        self.assertEqual(self.c.post("/admin",data={**data,"logo":(logo,"x.jpg")}).status_code,302)
        guest=app.test_client()
        home=guest.get("/").text
        self.assertIn('data-theme="forest"',home)
        self.assertIn("&lt;Test&gt;",home)
        self.assertNotIn("Registrieren",home)
        self.assertEqual(guest.get("/register").status_code,403)
        self.assertEqual(self.c.post("/register",data=data).status_code,403)
        self.assertEqual(Image.open(io.BytesIO(guest.get("/site/logo.png").data)).size,(256,256))
        self.assertEqual(self.c.post("/admin",data={**data,"reset_logo":"1"}).status_code,302)
        self.assertEqual(guest.get("/site/logo.png").status_code,404)
        with connect() as db:
            db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(self.c.post("/admin",data=data).status_code,403)

    def test_event_signup(self):
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.executemany("INSERT INTO character_claims VALUES ('g1',?,1,?)",[("main","Main"),("alt","Alt")])
        self.login()
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1").text).group(1)
        self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00"))
        def event():
            return app.test_client().get("/api/v1/guilds/g1/events").json["events"][0]
        eid=event()["id"]
        self.assertIn('name="revision" value="1"',self.c.get("/guild/g1").text)
        def reply(**changes):
            data=dict(csrf=csrf,event=eid,character="main",role="H",status="6",revision="1")
            return self.c.post("/guild/g1/events/respond",data={**data,**changes}).status_code
        self.assertEqual(reply(csrf="bad"),400)
        self.assertEqual(reply(character="unclaimed"),403)
        with connect() as db:
            db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
        self.assertEqual(reply(),404)
        self.assertNotIn("/events/respond",self.c.get("/guild/g1").text)
        with connect() as db:
            db.execute("DELETE FROM disabled_modules WHERE module='signups'")
        self.assertEqual(reply(revision="2"),409)
        self.assertEqual(reply(role="bad"),400)
        self.assertEqual(reply(),302)
        self.assertEqual(event()["signedCount"],1)
        def change(mode):
            return self.c.post("/dashboard/calendar",data=dict(csrf=csrf,mode=mode))
        self.assertEqual(change("invalid").status_code,400)
        self.assertEqual(change("mine").status_code,302)
        self.assertIn("#"+eid,self.c.get("/dashboard").text)
        self.assertEqual(change("pending").status_code,302)
        self.assertNotIn("#"+eid,self.c.get("/dashboard").text)
        self.assertEqual(change("all").status_code,302)
        self.assertNotIn("role",event()["participants"][0])
        self.assertIn("Main · Angemeldet",self.c.get("/guild/g1").text)
        with connect() as db:
            db.execute("UPDATE guilds SET owner=NULL WHERE id='g1'")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
            db.execute("INSERT INTO raid_role_visibility VALUES ('g1',1)")
        self.assertEqual(reply(),403)
        with connect() as db:
            key=db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','test','viewer','test',0)").lastrowid
            db.execute("INSERT INTO members VALUES ('g1',1,?)",(key,))
        self.assertEqual(reply(character="alt",role="T",status="8"),302)
        self.assertEqual(event()["participants"],[dict(name="Alt",role="T",status=8)])
        self.assertEqual(event()["signedCount"],0)
        self.assertEqual(reply(status="2"),302)
        self.assertEqual(reply(status="remove"),302)
        self.assertEqual(event()["participants"],[])
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1',?)",(eid,))
        self.assertEqual(reply(),404)
        with connect() as db:
            db.execute("UPDATE guild_keys SET revoked=1 WHERE id=?",(key,))
        self.assertEqual(reply(),403)

    def test_native_calendar_crud(self):
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        path="/guild/g1/events/edit"
        self.assertEqual(self.c.get(path).status_code,404)
        self.login()
        page=self.c.get(path)
        self.assertEqual(page.status_code,200)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        data=dict(csrf=csrf,action="save",title="Web raid",description="<Test>",event_type="raid",start="2099-12-11T20:00")
        self.assertEqual(self.c.post(path,data={**data,"csrf":"wrong"}).status_code,400)
        self.assertEqual(self.c.post(path,data={**data,"start":"invalid"}).status_code,400)
        self.assertEqual(self.c.post("/guild/g2/events/edit",data=data).status_code,404)
        self.assertEqual(self.c.post(path,data=data).status_code,302)
        event=self.c.get("/api/v1/guilds/g1/events").json["events"][0]
        self.assertTrue(event["native"])
        self.assertTrue(event["id"].startswith("web-"))
        self.assertIn("Web raid",app.test_client().get("/guild/g1/calendar.ics").text)
        edit={**data,"id":event["id"],"revision":"1","title":"Updated raid"}
        self.assertEqual(self.c.get(path,query_string={"id":event["id"]}).status_code,200)
        self.assertEqual(self.c.post(path,data=edit).status_code,302)
        self.assertEqual(self.c.post(path,data=edit).status_code,409)
        self.assertIn("Updated raid",self.c.get("/guild/g1").text)
        self.assertEqual(self.c.post("/guild/g1/event-visibility",data=dict(csrf=csrf,event_id=event["id"],hidden="1")).status_code,302)
        self.assertNotIn("Updated raid",app.test_client().get("/guild/g1/calendar.ics").text)
        delete=dict(csrf=csrf,action="delete",id=event["id"],revision="2")
        self.assertEqual(self.c.post(path,data=delete).status_code,400)
        self.assertEqual(self.c.post(path,data={**delete,"confirm":"1"}).status_code,302)
        self.assertEqual(self.c.get("/api/v1/guilds/g1/events").json["events"],[])
        with connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM hidden_events WHERE event_id=?",(event["id"],)).fetchone())
        self.assertEqual(self.upload().status_code,410)

    def clear_setup_config(self):
        with connect() as db:
            db.execute("DELETE FROM portal_config WHERE name IN ('site_guild','setup_token','site_logo','site_preferences')")

    def upload(self,key="upload-key",payload=None):
        return self.c.post("/api/v1/sync/calendar",json=payload or self.payload,headers={"Authorization":"Bearer "+key})
    def login(self):
        with self.c.session_transaction() as s:s["sid"]=fixture_session()
        self.c.get("/dashboard")

    def oauth(self,client,path="/login",subject="fixture-leader",data=None,people=None,expected=302,profile_error=False):
        with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=ORIGIN),patch("bnet_auth.exchange",return_value="fixture-access"),patch("bnet_auth.identity",return_value=(subject,"Fixture#1234")),patch("bnet_auth.account_characters",return_value=people or [],side_effect=OSError() if profile_error else None),patch("bnet_portal.credentials",return_value="app-token"):
            page=client.get(path,base_url=ORIGIN)
            csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
            start=client.post(path,data=dict(data or {},csrf=csrf),base_url=ORIGIN)
            self.assertEqual(start.status_code,200)
            self.assertNotIn("Location",start.headers)
            self.assertIn("form-action 'self';",start.headers["Content-Security-Policy"])
            self.assertIn("bnet-continue.js",start.text)
            target=unescape(re.search(r'id="bnet-continue" href="([^"]+)"',start.text).group(1))
            self.assertEqual(urlsplit(target).hostname,"oauth.battle.net")
            params=parse_qs(urlsplit(target).query)
            self.assertEqual(params["scope"],["openid wow.profile"])
            state=params["state"][0]
            callback="/account/battlenet/callback?"+urlencode(dict(state=state,code="fixture-code"))
            self.assertEqual(app.test_client().get(callback,base_url=ORIGIN).status_code,403)
            response=client.get(callback,base_url=ORIGIN)
            self.assertEqual(response.status_code,expected)
            self.assertEqual(client.get(callback,base_url=ORIGIN).status_code,403)
        cookie=client.get_cookie("session",domain="guildsync.motrish.de")
        if cookie:client.set_cookie("session",cookie.value)
        return response

    def test_scoped_upload_and_public_redaction(self):
        self.assertEqual(self.upload("wrong").status_code,401)
        self.assertEqual(self.upload("read-key").status_code,401)
        self.assertEqual(self.upload(payload=dict(self.payload,guild="Guild B")).status_code,403)
        self.assertEqual(self.upload().status_code,200)
        self.assertFalse(self.upload().json["accepted"])
        self.assertEqual(self.c.get("/api/v1/guilds/g2/events").status_code,404)
        self.assertEqual(self.c.get("/guild/g2/calendar.ics").status_code,404)
        self.assertIn("Testmage",self.c.get("/guild/g1").get_data(as_text=True))
        self.assertIn("Test raid",self.c.get("/guild/g1/calendar.ics").get_data(as_text=True))
        with connect() as db: db.execute("UPDATE guilds SET names=0 WHERE id='g1'")
        self.assertNotIn("Testmage",self.c.get("/api/v1/guilds/g1/events").get_data(as_text=True))
        with connect() as db: db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
        self.assertNotIn("Test raid",self.c.get("/guild/g1/calendar.ics").get_data(as_text=True))
    def test_login_settings_and_csrf(self):
        self.assertEqual(self.c.get("/guild/g1/settings").status_code,404)
        self.login()
        self.assertEqual(self.c.get("/dashboard").status_code,200)
        self.assertEqual(self.c.get("/account").status_code,200)
        self.assertEqual(self.c.get("/guild/g1/settings").status_code,200)
        self.assertEqual(self.c.post("/guild/g1/keys",data={"kind":"upload"}).status_code,400)
    def test_ginvite_scoping_and_visibility(self):
        data=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=int(time.time()),characters=[dict(name="Example",level=60,role="TH",specialization="Protection",private="must-not-store")])
        def send(key,payload):
            return self.c.post("/api/v1/sync/ginvite",json=payload,headers={"Authorization":"Bearer "+key})
        self.assertEqual(send("read-key",data).status_code,401)
        self.assertEqual(send("upload-key",dict(data,guild="Guild B")).status_code,403)
        self.assertEqual(send("upload-key",dict(data,characters=[dict(name="Bad",level=999)])).status_code,400)
        self.assertTrue(send("upload-key",data).json["accepted"])
        self.assertFalse(send("upload-key",data).json["accepted"])
        self.assertEqual(self.c.get("/guild/g1/roster").status_code,404)
        with connect() as db:
            row=db.execute("SELECT payload FROM ginvite_rosters WHERE guild_id='g1'").fetchone()
            self.assertNotIn("must-not-store",row[0])
            db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
        self.assertIn("Example",self.c.get("/guild/g1/roster").get_data(as_text=True))
        self.assertEqual(self.c.get("/guild/g2/roster").status_code,404)
        with connect() as db: db.execute("UPDATE guild_keys SET revoked=1")
        self.assertEqual(send("upload-key",data).status_code,401)
    def test_native_recipe_page_and_discord_use_blizzard_cache(self):
        from discord_bot import lookup
        self.addCleanup(self.clear_setup_config)
        self.login()
        now = int(time.time())
        realm = "Forever:EU:PvE:Alliance"
        roster = [dict(id=101,name="Test Mage",slug="test-mage",classToken="MAGE",level=60),
                  dict(id=102,name="Other Mage",slug="other-mage",classToken="MAGE",level=60)]
        cache = dict(professions=[dict(id=171,name="Alchemie",skill=300,maximum=300,recipes=["Arkanitbarren"])])
        with connect() as db:
            db.execute("UPDATE guilds SET realm=? WHERE id='g1'",(realm,))
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,?,?,?)",(now,now,json.dumps(roster)))
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','professions',?,?)",(now,json.dumps(cache)))
        path = "/guild/g1/recipes"
        result = self.c.get(path,query_string=dict(profession="171")).text
        self.assertIn("Berufsdaten von 1 / 2",result)
        self.assertIn("Arkanitbarren",result)
        self.assertIn("300/300",result)
        self.assertNotIn("Arkanitbarren",self.c.get(path,query_string=dict(profession="164")).text.split("Berufe der Gilde")[0])
        self.assertEqual(app.test_client().get(path).status_code,404)
        self.assertEqual(lookup(dict(guild_id="g1",realm=realm),"Arkanitbarren")[0]["crafters"][0]["name"],"Test Mage")

    def test_recipe_import_search_visibility_and_staleness(self):
        stamp=int(time.time())
        c=dict(name="Crafter",updatedAt=stamp,professions=[dict(professionId=186,name="Mining",skill=300,maxSkill=300,recipes=[dict(spellId=2657,itemId=2840),dict(spellId=2657,itemId=2840)])])
        data=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=stamp,characters=[dict(name="Crafter",level=60)],crafters=[c])
        def send(payload,key="upload-key"):
            return self.c.post("/api/v1/sync/ginvite",json=payload,headers={"Authorization":"Bearer "+key})
        self.assertEqual(send(data,"read-key").status_code,401)
        self.assertEqual(send(dict(data,guild="Guild B")).status_code,403)
        # Existing old client snapshot with same timestamp must not block recipe import.
        old=dict(data); old.pop("crafters")
        self.assertTrue(send(old).json["accepted"])
        self.assertTrue(send(data).json["accepted"])
        self.assertEqual(send(data).json["updatedCrafters"],0)
        self.assertEqual(send(dict(data,crafters=[dict(c,updatedAt=stamp-1,professions=[])])).json["updatedCrafters"],0)
        self.assertEqual(self.c.get("/guild/g1/recipes").status_code,404)
        with connect() as db:
            db.execute("INSERT INTO recipe_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO recipe_catalog VALUES (2657,2840,'Kupfer verhütten','Smelt Copper','mining')")
        page=self.c.get("/guild/g1/recipes?q=kupfer&profession=186")
        self.assertEqual(page.status_code,200)
        self.assertIn("Kupfer verhütten",page.get_data(as_text=True))
        self.assertIn("Crafter",page.get_data(as_text=True))
        self.assertIn('data-wow-item="2840"',page.get_data(as_text=True))
        self.assertIn('width="28" height="28"',page.get_data(as_text=True))
        self.assertIn('data-wow-character="Crafter"',page.get_data(as_text=True))
        self.assertNotIn("Kupfer verhütten",self.c.get("/guild/g1/recipes?q=unmatched").get_data(as_text=True))
        self.assertIn("Kupfer verhütten",self.c.get("/guild/g1/recipes?q=Smelt").get_data(as_text=True))
        self.assertEqual(self.c.get("/guild/g2/recipes").status_code,404)
        with connect() as db: db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
        self.assertEqual(self.c.get("/guild/g1/recipes").status_code,404)
    def test_extended_views_and_assets(self):
        stamp=int(time.time())
        data=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=stamp,characters=[dict(name="Example",level=60)],guildViews={"wishlist":[dict(title="Wunschitem",character="Example",detail="",timestamp=stamp,itemId=2840,classToken="",value=0,private="discard")]})
        def send(payload,key="upload-key"):
            return self.c.post("/api/v1/sync/ginvite",json=payload,headers={"Authorization":"Bearer "+key})
        self.assertEqual(send(data,"read-key").status_code,401)
        self.assertEqual(send(dict(data,guild="Guild B")).status_code,403)
        self.assertEqual(send(dict(data,guildViews={"private":[]})).status_code,400)
        self.assertTrue(send(data).json["accepted"])
        self.assertEqual(self.c.get("/guild/g1/modules/wishlist").status_code,404)
        with connect() as db:
            db.execute("INSERT INTO guild_view_visibility VALUES ('g1','wishlist',1)")
            db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
            self.assertNotIn("discard",db.execute("SELECT payload FROM guild_view_data").fetchone()[0])
        page=self.c.get("/guild/g1/modules/wishlist?q=kupfer")
        self.assertEqual(page.status_code,200)
        self.assertIn("Kupferbarren",page.get_data(as_text=True))
        self.assertIn("/assets/wow/inv_ingot_02.jpg",page.get_data(as_text=True))
        self.assertEqual(self.c.get("/assets/wow/inv_ingot_02.jpg").status_code,200)
        self.assertEqual(self.c.get("/assets/wow/classicon_mage.jpg").status_code,200)
        self.assertEqual(self.c.get("/assets/wow/arbitrary.jpg").status_code,404)
        self.assertEqual(self.c.get("/guild/g2/modules/wishlist").status_code,404)
        self.assertEqual(self.c.get("/guild/g1/overview").status_code,200)
        self.upload()
        self.assertIn("Test raid",self.c.get("/guild/g1/month?month=2099-12").get_data(as_text=True))
        self.login()
        self.assertEqual(self.c.get("/guild/g1/settings").status_code,200)
        self.assertEqual(self.c.get("/guild/g1/modules/groups").status_code,200)
    def test_retired_views(self):
        import json
        stamp=int(time.time())
        retired=("onboarding","achievements","members")
        entry=dict(title="Legacy",character="Example",detail="",timestamp=stamp,itemId=0,classToken="",value=0)
        data=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=stamp,characters=[dict(name="Example",level=60)],guildViews={key:[entry] for key in retired+("community",)})
        with connect() as db:
            for key in retired:
                db.execute("INSERT INTO guild_view_visibility VALUES (?,?,1)",("g1",key))
                db.execute("INSERT INTO guild_view_data VALUES (?,?,?,?)",("g1",key,stamp-1,"[]"))
        response=self.c.post("/api/v1/sync/ginvite",json=data,headers={"Authorization":"Bearer upload-key"})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json["updatedViews"],1)
        self.login()
        html=self.c.get("/guild/g1/settings").get_data(as_text=True)
        for key in retired:
            self.assertEqual(self.c.get("/guild/g1/modules/"+key).status_code,404)
            self.assertNotIn('name="'+key+'"',html)
            self.assertNotIn('/modules/'+key,html)
        self.assertEqual(self.c.get("/guild/g1/roster").status_code,200)
        with connect() as db:
            for key in retired:
                self.assertEqual(db.execute("SELECT payload FROM guild_view_data WHERE guild_id=? AND module=?",("g1",key)).fetchone()[0],"[]")
    def test_discord_settings_and_main_links(self):
        stamp=int(time.time())
        payload=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=stamp,characters=[dict(name="Main",level=60,role="T"),dict(name="Twink",role="HD")])
        def send(p):
            return self.c.post("/api/v1/sync/ginvite",json=p,headers={"Authorization":"Bearer upload-key"})
        self.assertTrue(send(payload).json["accepted"])
        payload["characters"][0].update(main="",classToken="WARRIOR")
        payload["characters"][1].update(main="Main",classToken="PRIEST")
        self.assertTrue(send(payload).json["accepted"])
        self.assertFalse(send(payload).json["accepted"])
        self.assertEqual(self.c.get("/guild/g1/roster").status_code,404)
        self.login()
        view=self.c.get("/guild/g1/roster").get_data(as_text=True)
        self.assertIn("twink-row",view)
        self.assertIn("classicon_priest",view)
        self.assertIn("Heiler",view)
        self.assertIn("Tank",view)
        with self.c.session_transaction() as s:csrf=s["csrf"]
        server="123456789012345678"
        channel="223456789012345678"
        self.assertEqual(self.c.post("/guild/g1/discord",data=dict(csrf=csrf,action="bind",server_id=server)).status_code,302)
        self.assertEqual(self.c.post("/guild/g2/discord",data=dict(csrf=csrf,action="bind",server_id=server)).status_code,409)
        self.assertEqual(self.c.post("/guild/g1/discord",data=dict(csrf=csrf,enabled="on",news_channel=channel,raid_channel=channel,recipe_channel=channel,event_news="on",participant_names="on")).status_code,302)
        self.assertEqual(self.c.post("/guild/g1/discord",data=dict(enabled="on")).status_code,400)
        with connect() as db:
            d=db.execute("SELECT server_id,enabled,news_channel FROM discord_config WHERE guild_id='g1'").fetchone()
            self.assertEqual(d,(server,1,channel))
    def test_tooltip_markup_and_native_classes(self):
        stamp=int(time.time())
        data=dict(self.payload,exportedAt=stamp,guildMembers=[dict(name="Example",level=60,classToken="PRIEST",officerNote="must-not-store")])
        self.assertEqual(self.upload(payload=dict(data,guildMembers=[dict(name="Example",level=60,classToken="FAKE")])).status_code,400)
        self.assertEqual(self.upload(payload=data).status_code,200)
        self.assertNotIn("guildMembers",self.c.get("/api/v1/guilds/g1/events").json)
        self.assertEqual(self.c.get("/guild/g1/roster").status_code,404)
        self.login()
        html=self.c.get("/guild/g1/roster").get_data(as_text=True)
        self.assertIn('data-wow-character="Example"',html)
        self.assertIn('data-wow-class-label="Priester"',html)
        self.assertIn('width="20" height="20"',html)
        self.assertIn("wow-tooltips.css?v=",html)
        self.assertIn("wow-tooltips.js?v=",html)
        self.assertNotIn("must-not-store",html)
        with connect() as db:
            self.assertNotIn("must-not-store",db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
            db.execute("INSERT INTO item_tooltips VALUES (?,?,?)",(2840,stamp,'{"id":2840,"name":"Kupferbarren","quality":1,"lines":[{"t":"Handwerksmaterial","r":"","c":"","k":""}],"notes":[]}'))
        tip=self.c.get("/assets/wow/item/2840/tooltip")
        self.assertEqual(tip.status_code,200)
        self.assertEqual(tip.json["lines"][0]["t"],"Handwerksmaterial")
        self.assertEqual(self.c.get("/assets/wow/item/999999999/tooltip").status_code,404)
        from wow_assets import clean_tooltip
        value=clean_tooltip(dict(id=2840,name="Example",q=2,lines=[dict(t="<script>test</script>",r="right",c="not-css",k="unknown")]),2840)
        self.assertEqual(value["lines"][0]["c"],"")
        self.assertEqual(value["lines"][0]["k"],"")
    def test_realm_migration_and_scope(self):
        self.assertEqual(self.upload().status_code,200)
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
            db.execute("INSERT INTO discord_config(guild_id,server_id) VALUES ('g1','123456789012345678')")
        typed=dict(self.payload,region="EU",ruleset="PvE",faction="Alliance",exportedAt=self.payload["exportedAt"]+1)
        result=self.upload(payload=typed)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json["realm"],"Forever:EU:PvE:Alliance")
        status=self.c.get("/api/v1/sync/status",headers={"Authorization":"Bearer upload-key"}).json
        self.assertEqual((status["guildId"],status["region"],status["ruleset"],status["faction"]),("g1","EU","PvE","Alliance"))
        with connect() as db:
            self.assertEqual(db.execute("SELECT realm FROM snapshots WHERE guild='Guild A'").fetchall(),[("Forever:EU:PvE:Alliance",)])
            self.assertEqual(db.execute("SELECT event_id FROM hidden_events WHERE guild_id='g1'").fetchone()[0],"1")
            self.assertEqual(db.execute("SELECT server_id FROM discord_config WHERE guild_id='g1'").fetchone()[0],"123456789012345678")
        self.assertEqual(self.upload(payload=dict(typed,ruleset="PvP")).status_code,403)
        self.assertEqual(self.upload(payload=dict(typed,faction="Horde")).status_code,403)
        self.assertEqual(self.upload(payload=dict(typed,region="US")).status_code,403)
        self.assertEqual(self.upload().status_code,403)
        self.assertEqual(self.upload(payload=dict(typed,ruleset="invented")).status_code,400)
        self.assertIn("EU · PvE · Allianz",self.c.get("/guild/g1/overview").get_data(as_text=True))
        chars=dict(schemaVersion=1,guild="Guild A",realm="Forever:EU:PvE:Alliance",exportedAt=int(time.time()),characters=[dict(name="Example",level=60)])
        send=lambda d:self.c.post("/api/v1/sync/ginvite",json=d,headers={"Authorization":"Bearer upload-key"})
        self.assertEqual(send(chars).status_code,200)
        self.assertEqual(send(dict(chars,realm="Forever")).status_code,403)
    def test_realm_migration_collision(self):
        with connect() as db:
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved) VALUES ('g3','Forever:EU:PvE:Alliance','Guild A',1,1)")
        self.assertEqual(self.upload(payload=dict(self.payload,region="EU",ruleset="PvE",faction="Alliance")).status_code,409)
        with connect() as db:
            self.assertEqual(db.execute("SELECT realm FROM guilds WHERE id='g1'").fetchone()[0],"Forever")
    def test_mobile_markup(self):
        self.upload()
        page=self.c.get("/guild/g1/month?month=2099-12").get_data(as_text=True)
        self.assertIn('class="month-agenda"',page)
        self.assertIn('class="mobile-guild-nav"',page)
        self.assertIn("Test raid",page)
        self.login()
        html=self.c.get("/dashboard").get_data(as_text=True)
        for name in ("region","ruleset","faction"):self.assertIn('name="'+name+'"',html)
    def test_compact_views_and_role_privacy(self):
        import json
        stamp=int(time.time())
        chars=[dict(name="Testmage",level=60,role="D",classToken="MAGE"),dict(name="Tankname",level=60,role="T",classToken="WARRIOR"),dict(name="Healername",level=60,role="H",classToken="PRIEST"),dict(name="Multi",level=60,role="TH"),dict(name="Unknown",level=60,role="")]
        data=dict(self.payload,events=[dict(self.payload["events"][0],participants=[dict(name=p["name"],status=6,level=60) for p in chars])])
        self.assertEqual(self.upload(payload=data).status_code,200)
        with connect() as db:
            db.execute("INSERT INTO ginvite_rosters VALUES (?,?,?)",("g1",stamp,json.dumps(chars)))
            db.execute("INSERT INTO guild_view_visibility VALUES ('g1','community',1)")
            db.execute("INSERT INTO guild_view_data VALUES (?,?,?,?)",("g1","community",stamp,json.dumps([dict(title="news",character="",detail="Testmage hat etwas erreicht. <script>bad</script>",timestamp=stamp,itemId=0,classToken="",value=0)])))
        page=self.c.get("/guild/g1").get_data(as_text=True)
        self.assertNotIn('class="raid-role-grid"',page)
        community=self.c.get("/guild/g1/modules/community").get_data(as_text=True)
        self.assertNotIn('color:#69CCF0">Testmage',community)
        with connect() as db:
            db.execute("INSERT INTO raid_role_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
        page=self.c.get("/guild/g1").get_data(as_text=True)
        for key in ("T","H","D","multi","unknown"):self.assertIn('data-role="'+key+'"',page)
        self.assertEqual(page.count('data-wow-character="Multi"'),1)
        self.assertIn("Angemeldet",page)
        community=self.c.get("/guild/g1/modules/community").get_data(as_text=True)
        self.assertIn('color:#69CCF0">Testmage',community)
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;",community)
        self.assertNotIn("<script>bad</script>",community)
        with connect() as db:db.execute("UPDATE guilds SET statuses=0 WHERE id='g1'")
        self.assertNotIn('class="raid-status',self.c.get("/guild/g1").get_data(as_text=True))
    def test_personal_feed(self):
        self.upload()
        self.login()
        self.c.get("/guild/g1")
        with self.c.session_transaction() as s: csrf=s["csrf"]
        r=self.c.post("/guild/g1/personal-calendar",data={"csrf":csrf,"character":"Testmage"})
        self.assertEqual(r.status_code,200)
        path=re.search(r'(/personal-calendar/gsp_[A-Za-z0-9_-]+\.ics)',r.get_data(as_text=True)).group(1)
        self.assertIn("Test raid",self.c.get(path).get_data(as_text=True))
        with connect() as db: db.execute("UPDATE guilds SET statuses=0 WHERE id='g1'")
        self.assertEqual(self.c.get(path).status_code,404)

if __name__=="__main__": unittest.main()

class SecurityRegressionTests(PortalTest):
    # Reuse the production test fixture; exercise security controls separately.
    def test_logout_revokes_copied_cookie(self):
        self.login()
        self.c.get("/dashboard")
        cookie=self.c.get_cookie("session")
        with self.c.session_transaction() as s:csrf=s["csrf"]
        self.assertEqual(self.c.post("/logout",data={"csrf":csrf}).status_code,302)
        other=app.test_client()
        other.set_cookie("session",cookie.value)
        self.assertEqual(other.get("/dashboard").status_code,403)
    def security_post(self,path,**data):
        with self.c.session_transaction() as s:csrf=s["csrf"]
        return self.c.post(path,data=dict(csrf=csrf,**data))
    def test_discord_account_link_and_event_identity(self):
        from discord_support import issue_link_code,discord_event_user,unlink_discord,account_link
        server="123456789012345678";discord_id="223456789012345678"
        with connect() as db:
            db.execute("INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',?,1)",(server,))
        self.assertEqual(issue_link_code(connect,"323456789012345678",discord_id,"example")[0],"unavailable")
        result,code=issue_link_code(connect,server,discord_id,"example")
        self.assertEqual(result,"created")
        self.assertEqual(issue_link_code(connect,server,discord_id,"example")[0],"cooldown")
        self.assertEqual(self.c.post("/account/discord/link",data=dict(code=code)).status_code,400)
        self.login()
        self.assertIn("/guildwatch-verknuepfen",self.c.get("/account").text)
        self.assertEqual(self.security_post("/account/discord/link",code=code).status_code,302)
        self.assertIn(discord_id,self.c.get("/account").text)
        with connect() as db:
            self.assertEqual(account_link(db,1)["discord_id"],discord_id)
            self.assertEqual(discord_event_user(db,server,discord_id,"g1"),1)
            self.assertIsNone(discord_event_user(db,server,discord_id,"g2"))
            self.assertEqual(db.execute("SELECT count(*) FROM discord_link_codes").fetchone()[0],0)
            db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
            self.assertIsNone(discord_event_user(db,server,discord_id,"g1"))
            db.execute("DELETE FROM disabled_modules")
        self.security_post("/account/discord/link",code=code)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM discord_account_links").fetchone()[0],1)
        self.assertEqual(unlink_discord(connect,server,discord_id),"unlinked")
        with connect() as db:self.assertIsNone(discord_event_user(db,server,discord_id,"g1"))
        result,code=issue_link_code(connect,server,discord_id,"renamed")
        self.assertEqual(result,"created")
        self.security_post("/account/discord/link",code=code)
        self.assertEqual(self.security_post("/account/discord/unlink").status_code,302)
        with connect() as db:self.assertIsNone(account_link(db,1))

    def test_discord_link_expiry_conflict_and_recovery(self):
        from discord_support import issue_link_code,redeem_link,account_link,discord_event_user
        server="123456789012345678";first="223456789012345678";second="323456789012345678"
        self.login()
        with connect() as db:
            db.execute("INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',?,1)",(server,))
            db.execute("INSERT INTO users VALUES (2,'second','',0)")
            db.execute("INSERT INTO bnet_identity VALUES ('second-subject',2)")
        _,expired=issue_link_code(connect,server,first,"first")
        with connect() as db:
            db.execute("UPDATE discord_link_codes SET expires=0")
            self.assertEqual(redeem_link(db,1,expired),"invalid")
        _,code=issue_link_code(connect,server,first,"first")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(redeem_link(db,2,code),"unavailable")
            self.assertEqual(redeem_link(db,1,code),"linked")
        _,code2=issue_link_code(connect,server,second,"second")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(redeem_link(db,1,code2),"conflict")
            self.assertEqual(account_link(db,1)["discord_id"],first)
            db.execute("UPDATE discord_config SET enabled=0 WHERE guild_id='g1'")
            self.assertIsNone(discord_event_user(db,server,first,"g1"))
            db.execute("UPDATE discord_config SET enabled=1 WHERE guild_id='g1'")
            db.execute("DELETE FROM bnet_identity WHERE user_id=1")
            db.execute("INSERT INTO bnet_identity VALUES ('recovered-subject',1)")
            self.assertIsNone(account_link(db,1))
            self.assertIsNone(discord_event_user(db,server,first,"g1"))

    def test_retired_auth_routes_and_credentials(self):
        self.login()
        self.assertNotIn("Passkey",self.c.get("/account").text)
        for path in ("/mfa","/login/passkey/start","/account/totp/start"):
            self.assertEqual(self.c.get(path).status_code,404)
            self.assertEqual(self.security_post(path).status_code,404)
        with connect() as db:
            for table in ("passkeys","passkey_challenges","totp_enrollment","admin_mfa"):
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name=?",(table,)).fetchone())

    def test_oauth_registration_closed_and_existing_login(self):
        import json
        with connect() as db:
            db.execute("INSERT INTO bnet_identity VALUES ('fixture-leader',1)")
            db.execute("INSERT OR REPLACE INTO portal_config VALUES ('site_preferences',?)",(json.dumps(dict(registration="closed")),))
        self.oauth(self.c,subject="unknown",expected=403)
        self.oauth(app.test_client(),subject="fixture-leader",profile_error=True)

    def test_oauth_recovery_preserves_roles_and_rejects_reuse(self):
        from bnet_auth import create_recovery_token
        self.login()
        token=create_recovery_token(connect,"leader")
        client=app.test_client()
        self.oauth(client,path="/recover",subject="recovered",data=dict(token=token))
        with connect() as db:
            self.assertEqual(db.execute("SELECT user_id FROM bnet_identity WHERE subject='recovered'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT admin FROM users WHERE id=1").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_recovery").fetchone()[0],0)
        self.assertEqual(self.c.get("/dashboard").status_code,403)

    def test_oauth_guild_only_and_rank_mapping(self):
        import json
        from bnet_auth import reconcile_roster
        person=dict(id=42,slug="test-mage",name="Test Mage",level=60,classToken="MAGE",rank=1)
        alt=dict(id=43,slug="test-alt",name="Test Alt",level=60,classToken="MAGE",rank=3)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO portal_config VALUES ('site_preferences',?)",(json.dumps(dict(registration="guild",calendar_ranks=[1])),))
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance',visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES (?,?,?,?,?,?)",("g1","guild-a",1,int(time.time()),0,json.dumps([person,alt])))
        self.oauth(app.test_client(),subject="outsider",expected=403)
        self.oauth(self.c,subject="member",people=[person,alt])
        self.assertEqual(self.c.get("/guild/g1").status_code,200)
        self.assertEqual(self.c.get("/guild/g1/events/edit").status_code,200)
        self.assertEqual(self.c.get("/admin").status_code,403)
        self.assertEqual(self.c.get("/guild/g1/settings").status_code,404)
        self.c.get("/my-characters")
        self.assertEqual(self.security_post("/account/battlenet/main",guild="g1",character="test mage").status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT character_key FROM bnet_main").fetchone()[0],"test mage")
            reconcile_roster(db,"g1",[])
        self.assertEqual(self.c.get("/guild/g1").status_code,404)

    def test_oauth_origin_and_state_validation(self):
        with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=ORIGIN):
            wrong="https://wrong.example"
            page=self.c.get("/login",base_url=wrong)
            csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
            self.assertEqual(self.c.post("/login",data=dict(csrf=csrf),base_url=wrong).status_code,400)
            page=self.c.get("/login",base_url=ORIGIN)
            csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
            self.assertEqual(self.c.post("/login",data=dict(csrf=csrf),base_url=ORIGIN).status_code,200)
            self.assertEqual(self.c.get("/account/battlenet/callback?state=bad&code=x",base_url=ORIGIN).status_code,403)

    def test_quota_rolls_back(self):
        app.config["GUILD_STORAGE_LIMIT"]=1
        self.assertEqual(self.upload().status_code,413)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0],0)
    def test_upload_rate_limit(self):
        for _ in range(12):self.assertEqual(self.upload().status_code,200)
        self.assertEqual(self.upload().status_code,429)
    def test_owner_rechecked_inside_write(self):
        from unittest.mock import patch
        import secrets
        with connect() as db:
            db.execute("INSERT INTO users(id,username,password) VALUES (2,'newowner','unused')")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.login()
        self.c.get("/dashboard")
        with self.c.session_transaction() as s:csrf=s["csrf"]
        original=secrets.token_urlsafe
        transferred=False
        def transfer(*args,**kwargs):
            nonlocal transferred
            if not transferred:
                transferred=True
                with connect() as db:db.execute("UPDATE guilds SET owner=2 WHERE id='g1'")
            return original(*args,**kwargs)
        # Reassign between the initial manage() check and the write transaction.
        with patch("portal.secrets.token_urlsafe",side_effect=transfer):
            response=self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="upload"))
        self.assertTrue(transferred)
        self.assertEqual(response.status_code,404)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM guild_keys").fetchone()[0],2)

class CharacterProfileTests(PortalTest):
    def test_profile_claim_and_calendar(self):
        import json,hashlib
        stamp=int(time.time())
        with connect() as db:
            db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO ginvite_rosters VALUES (?,?,?)",("g1",stamp,json.dumps([dict(name="Testmage",level=60,classToken="MAGE"),dict(name="Twink",level=50,main="Testmage",classToken="PRIEST"),dict(name="Other",level=60)])))
            db.execute("INSERT INTO users(id,username,password) VALUES (2,'member',?)",(generate_password_hash("test-password-123"),))
            db.execute("INSERT INTO users(id,username,password) VALUES (3,'outsider',?)",(generate_password_hash("test-password-123"),))
            kid=db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1',?,'viewer','member',0)",(hashlib.sha256(b"member-key").hexdigest(),)).lastrowid
            db.execute("INSERT INTO members VALUES ('g1',2,?)",(kid,))
        self.assertIn("Ausrüstung",self.c.get("/guild/g1/character/Testmage").get_data(as_text=True))
        self.assertEqual(self.c.get("/guild/g2/character/Testmage").status_code,404)
        def login(client,name):
            with client.session_transaction() as s:s["sid"]=fixture_session(name)
        def post(client,path,**data):
            client.get("/my-characters")
            with client.session_transaction() as s:csrf=s["csrf"]
            return client.post(path,data=dict(csrf=csrf,**data))
        member=app.test_client();login(member,"member")
        outsider=app.test_client();login(outsider,"outsider")
        self.assertEqual(post(outsider,"/guild/g1/claim",name="Testmage").status_code,404)
        self.assertEqual(post(member,"/guild/g1/claim",name="Twink").status_code,302)
        with connect() as db:
            rid=db.execute("SELECT id FROM claim_requests").fetchone()[0]
            self.assertEqual(db.execute("SELECT count(*) FROM character_claims").fetchone()[0],0)
        self.assertEqual(post(member,f"/guild/g1/claims/{rid}",action="approve").status_code,404)
        self.login()
        self.assertEqual(post(self.c,f"/guild/g1/claims/{rid}",action="approve").status_code,302)
        self.assertIn("Twink",member.get("/my-characters").get_data(as_text=True))
        events=[dict(self.payload["events"][0],id="accepted",title="Accepted raid"),dict(self.payload["events"][0],id="invited",title="Invited raid",participants=[dict(name="Twink",status=0,level=50)]),dict(self.payload["events"][0],id="foreign",title="Foreign raid",participants=[dict(name="Other",status=6,level=60)]),dict(self.payload["events"][0],id="available",title="Available raid",participants=[dict(name="Twink",status=1,level=50)])]
        self.assertEqual(self.upload(payload=dict(self.payload,events=events)).status_code,200)
        self.assertIn("Available raid",member.get("/my-characters?mode=accepted").get_data(as_text=True))
        self.assertNotIn("Invited raid",member.get("/my-characters?mode=accepted").get_data(as_text=True))
        for mode in ("all","accepted"):
            page=post(member,"/my-characters/calendar",mode=mode).get_data(as_text=True)
            token=re.search(r"/my-calendar/(gwa_[A-Za-z0-9_-]+)\.ics",page).group(1)
            path="/my-calendar/"+token+".ics"
            feed=self.c.get(path).get_data(as_text=True)
            self.assertIn("Accepted raid",feed)
            self.assertIn("Available raid",feed)
            self.assertEqual("Invited raid" in feed,mode=="all")
            self.assertNotIn("Foreign raid",feed)
        with connect() as db:db.execute("INSERT INTO hidden_events VALUES ('g1','accepted')")
        self.assertNotIn("Accepted raid",self.c.get(path).get_data(as_text=True))
        self.assertIn("Available raid",self.c.get(path).get_data(as_text=True))
        with connect() as db:db.execute("UPDATE guild_keys SET revoked=1 WHERE id=?",(kid,))
        self.assertNotIn("Available raid",self.c.get(path).get_data(as_text=True))
    def test_same_battletag_different_subject(self):
        self.oauth(self.c,subject="one")
        self.oauth(app.test_client(),subject="two")
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_identity").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(DISTINCT username) FROM users").fetchone()[0],3)

    def test_armory_parser(self):
        from armory import clean_equipment,character_slug
        self.assertEqual(character_slug("Test Mage"),"test-mage")
        self.assertEqual(character_slug("../wrong"),"")
        d=dict(character=dict(name="Test Mage"),equipped_items=[dict(item=dict(id=42),name="Test item",slot=dict(name="Kopf"),quality=dict(type="EPIC"),level=dict(value=60))])
        self.assertEqual(clean_equipment(d,"test-mage")[0]["quality"],4)
        with self.assertRaises(ValueError):clean_equipment(d,"other")

    def test_armory_forever_split_name(self):
        from armory import clean_equipment
        d=dict(character=dict(name="Test",surname="Mage"),equipped_items=[dict(item=dict(id=42),name="Test item",slot=dict(type="HEAD"))])
        self.assertEqual(clean_equipment(d,"test-mage")[0]["id"],42)
        with self.assertRaises(ValueError):clean_equipment(d,"test-other")
        with self.assertRaises(ValueError):clean_equipment(d,"test")
        d["character"]=dict(name="Test",name_search="Test Mage")
        self.assertEqual(clean_equipment(d,"test-mage")[0]["id"],42)
    def test_armory_failure_diagnostics_no_secrets(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        from armory import equipment
        with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret"),patch("armory.credentials",side_effect=HTTPError("https://example.invalid/fixture-secret",401,"private-body",{},None)):
            with self.assertLogs("gunicorn.error.armory",level="WARNING") as logs:
                result=equipment(connect,"Forever:EU:PvE:Alliance","Fixture Mage")
        self.assertFalse(result["items"])
        self.assertIn("OAuth HTTP 401",logs.output[0])
        self.assertNotIn("fixture-secret",logs.output[0])
        self.assertNotIn("private-body",logs.output[0])

    def test_armory_v2_cache_visibility_and_render(self):
        import json
        stamp=int(time.time())
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO ginvite_rosters VALUES (?,?,?)",("g1",stamp,json.dumps([dict(name="Test Mage",level=60,classToken="MAGE")])))
            db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu","test-mage","statistics",stamp,json.dumps(dict(rows=[dict(name="Intelligenz",value="314")]))))
        path="/guild/g1/character/Test%20Mage?tab=statistics"
        self.assertEqual(self.c.get(path).status_code,404)
        self.login()
        response=self.c.get(path)
        self.assertEqual(response.status_code,200)
        self.assertIn("314",response.get_data(as_text=True))
        self.assertEqual(self.c.get("/guild/g1/character/Test%20Mage?tab=unknown").status_code,404)
        with connect() as db:db.execute("INSERT INTO armory_visibility VALUES (?,?)",("g1",'["statistics"]'))
        self.assertEqual(app.test_client().get(path).status_code,200)
        self.assertEqual(app.test_client().get("/guild/g1/character/Test%20Mage?tab=history").status_code,404)
    def test_armory_v2_parsers(self):
        from armory_v2 import clean,media_url,tree_nodes,tree_index
        base=dict(character=dict(name="Test",surname="Mage"))
        self.assertEqual(clean("statistics",dict(base,intellect=dict(effective=314)), "test-mage","eu")["rows"][0]["value"],"effective: 314")
        url="https://render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png"
        self.assertEqual(media_url(url,"eu"),url)
        for bad in ("https://evil.invalid/x","https://render.worldofwarcraft.com.evil.invalid/forever-eu/character/20/123-main-raw.png","https://render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png?x=1"):
            self.assertEqual(media_url(bad,"eu"),"")
        self.assertEqual(clean("reputations",dict(base,reputations=[dict(faction=dict(name="Test"),standing=dict(value=50,max=100))]),"test-mage","eu")["reputations"][0]["percent"],50)
        self.assertEqual(tree_index(dict(spec_talent_trees=[dict(key=dict(href="https://example.invalid/data/wow/talent-tree/123/playable-specialization/7?namespace=x"))])),{"7":123})
        nodes=tree_nodes(dict(spec_talent_nodes=[dict(display_row=2,display_col=3,ranks=[dict(tooltip=dict(talent=dict(id=42,name="Talent")))])]))
        self.assertEqual(nodes[0]["column"],3)
    def test_bnet_account_and_roster_identity(self):
        from battlenet import clean_account,clean_roster
        p=dict(id=123,name="Test",surname="Mage",slug="test-mage",level=60,playable_class=dict(id=8))
        data=dict(wow_accounts=[dict(characters=[p])])
        self.assertEqual(clean_account(data)[0]["id"],123)
        guild=dict(realm="Forever:EU:PvE:Alliance",name="Guild A")
        roster=dict(guild=dict(id=12),members=[dict(character=p,rank=1)])
        meta=dict(id=12,name="Guild A",ruleset=dict(name="Normal"),faction=dict(type="ALLIANCE"))
        self.assertEqual(clean_roster(roster,guild,meta)[0]["classToken"],"MAGE")
        with self.assertRaises(ValueError):clean_roster(roster,guild,dict(meta,id=13))
        with self.assertRaises(ValueError):clean_roster(roster,guild,dict(meta,faction=dict(type="HORDE")))
    def test_bnet_callback_without_state_rejected(self):
        self.login()
        response=self.c.get("/account/battlenet/callback?state=bad&code=bad")
        self.assertIn(response.status_code,(400,403))

    def test_equipment_tooltip_set_and_layout(self):
        from armory import clean_equipment
        from armory_v2 import equipment_layout
        d=dict(character=dict(name="Test",surname="Mage"),equipped_items=[dict(item=dict(id=42),name="Test item",slot=dict(type="HEAD",name="Kopf"),enchantments=[dict(display_string="+15 Intelligenz")])],equipped_item_sets=[dict(items=[dict(item=dict(id=42))],effects=[dict(display_string="Test set bonus",is_active=True)])])
        items=clean_equipment(d,"test-mage")
        self.assertIn("+15 Intelligenz",items[0]["tooltip"])
        self.assertIn("Aktiv: Test set bonus",items[0]["tooltip"])
        self.assertEqual(equipment_layout(items)["left"],items)

    def test_bnet_callback_verified_id_and_unlink(self):
        from unittest.mock import patch
        from urllib.parse import urlsplit,parse_qs,urlencode
        import json
        origin="https://guildsync.motrish.de"
        client=app.test_client()
        html=client.get("/login",base_url=origin).get_data(as_text=True)
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        sid=fixture_session()
        serializer=app.session_interface.get_signing_serializer(app)
        client.set_cookie("session",serializer.dumps(dict(sid=sid)),domain="guildsync.motrish.de")
        html=client.get("/my-characters",base_url=origin).get_data(as_text=True)
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        person=dict(id=42,slug="test-mage",name="Test Mage",level=60,classToken="MAGE")
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES (?,?,?,?,?,?)",("g1","guild-a",1,int(time.time()),0,json.dumps([person])))
            db.execute("INSERT INTO character_claims VALUES ('g1','manual',1,'Manual')")
        with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret"):
            start=client.post("/account/battlenet/start",data=dict(csrf=csrf,region="eu"),base_url=origin)
        self.assertEqual(start.status_code,200)
        target=unescape(re.search(r'id="bnet-continue" href="([^"]+)"',start.text).group(1))
        state=parse_qs(urlsplit(target).query)["state"][0]
        callback="/account/battlenet/callback?"+urlencode(dict(state=state,code="fixture-code"))
        with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret"),patch("bnet_auth.exchange",return_value="fixture-access"),patch("bnet_auth.identity",return_value=("fixture-leader","Fixture#1234")),patch("bnet_auth.account_characters",return_value=[person]):
            self.assertEqual(client.get(callback,base_url=origin).status_code,302)
            self.assertEqual(client.get(callback,base_url=origin).status_code,403)
        with connect() as db:
            self.assertEqual(db.execute("SELECT character_id FROM bnet_characters").fetchone()[0],42)
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_claims").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM character_claims").fetchone()[0],2)
        html=client.get("/my-characters",base_url=origin).get_data(as_text=True)
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        self.assertEqual(client.post("/account/battlenet/unlink",data=dict(csrf=csrf),base_url=origin).status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_characters").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_claims").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT name FROM character_claims").fetchone()[0],"Manual")

    def test_completed_quests_separate_endpoint(self):
        from armory_v2 import clean
        data=dict(character=dict(name="Test",surname="Mage"),in_progress=[dict(quest=dict(name="Aktiv"))],completed=dict(href="https://example.invalid"))
        self.assertIsNone(clean("quests",data,"test-mage","eu")["completed_count"])
        completed=dict(character=data["character"],quests=[dict(id=123,name="Erledigt"),dict(id=456)])
        result=clean("quests/completed",completed,"test-mage","eu")
        self.assertEqual(result["total"],2)
        self.assertEqual(result["names"],["Erledigt","#456"])

    def test_character_ui_filtered_stats_and_merged_professions(self):
        from armory_ui import filter_stats,merge_professions,reputation_groups
        source=[dict(key="attack_power",name="Angriffskraft",value="effective: 300 · base: 100"),dict(key="spell_healing",name="Zauberheilung",value="500"),dict(key="melee_haste",name="Melee haste",value="value: 6.5"),dict(key="health",name="Lebenspunkte",value="3000")]
        warrior=filter_stats(source,"WARRIOR")
        self.assertEqual({r["key"] for r in warrior},{"attack_power","melee_haste","health"})
        self.assertEqual(next(r for r in warrior if r["key"]=="attack_power")["value"],"300")
        merged=merge_professions([dict(id=186,name="Bergbau",skill=295,maximum=300,recipes=["Kupfer verhütten","Bronze verhütten"])],[dict(professionId=186,name="Mining",skill=300,maxSkill=300)],[dict(professionId=186,profession="Bergbau",name="Kupfer verhütten",itemId=2840,quality=1)])
        self.assertEqual(merged[0]["skill"],300)
        self.assertEqual(merged[0]["count"],2)
        self.assertEqual(merged[0]["sources"],["Blizzard","Ginvite"])
        self.assertIn("Dampfdruckkartell",reputation_groups([dict(id=21,name="Beutebucht")])[0][0])
        self.assertEqual(reputation_groups([dict(id=529,name="Argentumdämmerung")])[0][0],"Raid- und Endgamefraktionen")
    def test_character_ui_quest_catalog_and_media(self):
        from armory_ui import quest_records,grouped_quests,icon_url
        from armory_v2 import clean
        import json
        with connect() as db:db.execute("INSERT INTO armory_quest_catalog VALUES (?,?,?,?,?)",(42,"Quest A","Westfall",10,json.dumps(["Objective"])))
        qs=quest_records([dict(quest=dict(id=42,name="Quest A")),dict(id=43,name="Quest B")])
        self.assertEqual([x[0] for x in grouped_quests(connect,qs,True)],["Westfall","Zone unbekannt"])
        self.assertEqual(icon_url("https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg"),"https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg")
        self.assertEqual(icon_url("https://render.worldofwarcraft.com.evil.invalid/forever/icons/56/inv_misc_01.jpg"),"")
        with self.assertRaises(ValueError):clean("character-media",dict(assets=[]),"test","eu")
        m=clean("character-media",dict(assets=[dict(key="main-raw",value="render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png"),dict(key="main-sd-raw",value="render.worldofwarcraft.com/forever-eu/character/20/123-main-sd-raw.png")]),"test","eu")
        self.assertEqual(len(m["fallbacks"]),1)
        self.assertEqual(self.c.get("/assets/armory/eu/item/42/bad-signature").status_code,404)
    def test_character_links_respect_roster_visibility(self):
        import json
        with connect() as db:
            db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO ginvite_rosters VALUES (?,?,?)",("g1",int(time.time()),json.dumps([dict(name="Testmage",level=60,classToken="MAGE")])))
        self.assertEqual(self.upload().status_code,200)
        html=self.c.get("/guild/g1").get_data(as_text=True)
        self.assertIn('href="/guild/g1/character/Testmage"',html)
        with connect() as db:db.execute("UPDATE ginvite_visibility SET visible=0 WHERE guild_id='g1'")
        html=self.c.get("/guild/g1").get_data(as_text=True)
        self.assertNotIn('href="/guild/g1/character/Testmage"',html)
        self.assertEqual(self.c.get("/guild/g1/character/Testmage").status_code,404)
    def test_character_removed_tabs_and_combined_quests(self):
        import json
        stamp=int(time.time())
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO ginvite_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO ginvite_rosters VALUES (?,?,?)",("g1",stamp,json.dumps([dict(name="Test Mage",level=60,classToken="MAGE")])))
            db.execute("INSERT INTO armory_visibility VALUES (?,?)",("g1",'["quests","achievements","collections/mounts"]'))
            db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu","test-mage","quests",stamp,json.dumps(dict(active_count=1,active_records=[dict(id=42,name="Active Quest",zone="Westfall",level=10,status="")]))))
            db.execute("INSERT INTO armory_sections VALUES (?,?,?,?,?)",("eu","test-mage","quests/completed",stamp,json.dumps(dict(total=1,records=[dict(id=43,name="Done Quest",zone="Westfall",level=10,status="")]))))
        path="/guild/g1/character/Test%20Mage"
        html=self.c.get(path+"?tab=quests").get_data(as_text=True)
        self.assertIn("Active Quest",html)
        self.assertIn("Done Quest",html)
        self.assertIn("Westfall",html)
        self.assertNotIn("tab=achievements",html)
        self.assertEqual(self.c.get(path+"?tab=achievements").status_code,404)
        self.assertEqual(self.c.get(path+"?tab=quests/completed").status_code,302)
