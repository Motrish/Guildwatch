from database import execute_many, begin_raid_write, table_exists
import json
import os, tempfile, time, unittest, re
from pathlib import Path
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
        uid=db.execute('SELECT id FROM users WHERE username=%s',(username,)).fetchone()[0]
        subject='fixture-'+username
        db.execute('INSERT INTO bnet_identity VALUES (%s,%s) ON CONFLICT DO NOTHING',(subject,uid))
        db.execute('INSERT INTO web_sessions VALUES (%s,%s,%s,%s,%s)',(sha256(sid.encode()).hexdigest(),uid,int(time.time())+3600,1,sha256(subject.encode()).hexdigest()))
    return sid

def reset_postgres_fixture(db):
    from psycopg import sql
    if not re.fullmatch("gw_app_[0-9a-f]{32}", db.execute("SELECT current_schema()").fetchone()[0]):
        raise RuntimeError("Run tests via tests/postgres_application.py in an isolated schema")
    tables = [name for name, in db.execute("""
        SELECT tablename FROM pg_tables WHERE schemaname=current_schema()
        AND tablename NOT IN ('portal_config','guildwatch_schema_versions','ah_schema_versions')
    """)]
    db.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY").format(sql.SQL(", ").join(map(sql.Identifier, tables))))
    # Most fixtures insert explicit IDs in the range 1–3. Reserve that range.
    for table in ('users', 'guild_keys'):
        db.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN id RESTART WITH 100").format(sql.Identifier(table)))


class PortalTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,SESSION_COOKIE_SECURE=False,BNET_ORIGIN=ORIGIN,GUILD_STORAGE_LIMIT=16*1024*1024,GUILD_DAILY_UPLOAD_LIMIT=64*1024*1024)
        with connect() as db:
            reset_postgres_fixture(db)
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (1,'leader',%s,1)",(generate_password_hash("test-password-123"),))
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar,names,statuses) VALUES ('g1','Forever','Guild A',1,1,'public',1,1,1)")
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar) VALUES ('g2','Forever','Guild B',1,1,'private',1)")
            import hashlib
            for key,kind in (("upload-key","upload"),("read-key","calendar")):
                db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1',%s,%s,%s,0)",(hashlib.sha256(key.encode()).hexdigest(),kind,kind))
            db.execute("DELETE FROM portal_config WHERE name IN ('site_guild','setup_token','site_logo','site_preferences','landing_preferences','blizzard_settings','discord_oauth','warcraft_logs','auctionhouse_settings','auctionhouse_activation_receipt')")
        self.c=app.test_client()
        self.payload=dict(schemaVersion=1,guild="Guild A",realm="Forever",exportedAt=int(time.time()),events=[dict(id="1",title="Test raid",startTime="2099-12-11T20:00:00",description="Test",participantsComplete=True,participants=[dict(name="Testmage",status=6,level=60,**{"class":"MAGE"})])])
    def test_untrusted_host_is_rejected_without_portal_or_database_access(self):
        from app import _backend
        trusted = "https://guildwatch.example"
        untrusted = "https://rejected.example"
        with patch.dict(app.config, {"TRUSTED_HOSTS": ["guildwatch.example"]}):
            # A routing-level rejection must not load guild/account state, render
            # portal navigation or use an untrusted host to generate URLs.
            with patch.object(_backend, "connect", side_effect=AssertionError("Rejected host accessed the database")):
                for method, path in (("GET", "/health"), ("GET", "/login"),
                                     ("GET", "/api/v1/sync/"), ("GET", "/static/portal.css"),
                                     ("POST", "/settings/guild")):
                    with self.subTest(method=method, path=path):
                        response = self.c.open(path, method=method, base_url=untrusted,
                                               headers={"X-Forwarded-Host": "guildwatch.example"})
                        self.assertEqual(response.status_code, 400)
                        self.assertNotIn("rejected.example", response.get_data(as_text=True))
                        self.assertNotIn("Location", response.headers)
                        self.assertNotIn("Set-Cookie", response.headers)
                        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
                        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
                        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            health = self.c.get("/health", base_url=trusted)
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json["status"], "ok")
            self.assertEqual(self.c.get("/login", base_url=trusted).status_code, 200)
            self.assertEqual(self.c.get("/does-not-exist", base_url=trusted).status_code, 404)

    def test_fingerprinted_assets_are_public_without_database_access(self):
        from app import _backend
        version = app.config["STATIC_ASSET_VERSIONS"]["portal.css"]
        with patch.object(_backend, "connect", side_effect=AssertionError("Static assets accessed the database")):
            fresh = self.c.get("/static/portal.css?v=" + version)
            self.addCleanup(fresh.close)
            self.assertEqual(fresh.status_code, 200)
            self.assertEqual(fresh.headers["Cache-Control"], "public, max-age=31536000, immutable")
            self.assertNotIn("Set-Cookie", fresh.headers)
            cached = self.c.get("/static/portal.css?v=" + version, headers={"If-None-Match":fresh.headers["ETag"]})
            self.assertEqual(cached.status_code, 304)
            self.assertEqual(cached.headers["Cache-Control"], fresh.headers["Cache-Control"])
            old = self.c.get("/static/portal.css?v=old")
            self.addCleanup(old.close)
            self.assertEqual(old.headers["Cache-Control"], "private, no-store")
        login = self.c.get("/login")
        self.assertEqual(login.headers["Cache-Control"], "private, no-store")
        self.assertNotIn("recipe-search.js", login.text)
        self.assertNotIn("raid-signup.js", login.text)

    def test_single_guild_navigation_and_settings_aliases(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        guest=app.test_client()
        self.assertEqual(guest.get("/settings/account").status_code,403)
        self.assertEqual(guest.get("/settings/admin").status_code,403)
        self.assertEqual(guest.get("/settings/my-characters").status_code,403)
        self.assertEqual(guest.get("/settings/guild").status_code,404)
        self.assertEqual(guest.get("/settings/roles").status_code,404)
        self.assertEqual(guest.get("/guild/overview").status_code,200)
        self.login()
        for path in ("/settings/account","/settings/admin/appearance","/settings/my-characters",
                     "/settings/guild","/settings/roles","/guild","/guild/overview"):
            response=self.c.get(path)
            self.assertEqual(response.status_code,200,path)
            self.assertIn('href="/settings/account"',response.text,path) if path.startswith("/settings/") else None
        html=self.c.get("/settings/account").text
        for path in ("/settings/admin/appearance","/settings/my-characters","/settings/guild","/settings/roles","/guild/overview"):
            self.assertIn('href="'+path+'"',html)
        self.assertNotIn('class="navlinks desktop-nav"',html)
        self.assertEqual(self.c.get("/guild/g1/overview",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.get("/account",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.post("/settings/guild",data={}).status_code,400)

    def test_compact_interface_keeps_actions_and_safety_information(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.seed_events()
        self.login()
        calendar=self.c.get("/guild").text
        self.assertIn('compact-page-heading',calendar)
        self.assertNotIn('class="hero guild-hero"',calendar)
        self.assertNotIn("Plane eure Raids und Gildenveranstaltungen",calendar)
        self.assertIn('class="compact-facts calendar-facts"',calendar)
        self.assertIn('datetime="2099-12-11T20:00:00"',calendar)
        self.assertNotIn("📅 <strong>11.12.2099",calendar)
        self.assertIn("Kalender-Abonnement: Kopiere",calendar)
        self.assertIn('class="context-help calendar-help"',calendar)
        self.assertIn('href="/guild/month"',calendar)
        roster=self.c.get("/guild/roster").text
        self.assertNotIn('class="hero guild-hero"',roster)
        self.assertNotIn("Zum Raidkalender",roster)
        dashboard=self.c.get("/dashboard").text
        self.assertIn("dashboard-heading",dashboard)
        self.assertNotIn('class="dashboard-hero"',dashboard)
        account=self.c.get("/settings/account").text
        self.assertIn("Anmeldung über Battle.net. Kontosicherheit",account)
        self.assertIn("Kontolöschung",account)
        self.assertIn('name="field" value="ui_language"',account)
        self.assertIn('name="field" value="wow_language"',account)
        recipes=self.c.get("/guild/recipes").text
        self.assertNotIn("Wer kann es herstellen?",recipes)
        self.assertIn('data-recipe-search',recipes)

    def test_action_icons_preserve_labels_and_semantics(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        for path in ("/settings/account","/settings/admin/appearance","/settings/my-characters",
                     "/settings/guild","/guild/recipes","/guild/events/edit","/dashboard"):
            page=self.c.get(path)
            self.assertEqual(page.status_code,200,path)
            icons=re.findall(r'<svg class="action-icon"[^>]*>.*?</svg>',page.text,re.S)
            self.assertTrue(icons,path)
            for svg in icons:
                self.assertIn('aria-hidden="true"',svg)
                self.assertIn('focusable="false"',svg)
                self.assertIn('stroke="currentColor"',svg)
                self.assertNotIn('href=',svg)
        html=self.c.get("/settings/admin/appearance").text
        self.assertIn('data-action-icon="save"',html)
        self.assertIn('class="action-label">Änderungen speichern</span>',html)
        self.assertEqual(self.c.post("/settings/admin",data={}).status_code,400)

    def test_navigation_icons_are_local_and_accessible(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        html=self.c.get("/settings/account").text
        for key in ("dashboard","overview","guild","loot","roster","recipes","preferences",
                    "account","my-characters","settings","roles","admin-appearance"):
            self.assertGreaterEqual(html.count('data-nav-icon="'+key+'"'),2,key)
        icons=re.findall(r'<svg class="nav-icon"[^>]*>.*?</svg>',html,re.S)
        self.assertTrue(icons)
        for svg in icons:
            self.assertIn('aria-hidden="true"',svg)
            self.assertIn('focusable="false"',svg)
            self.assertIn('stroke="currentColor"',svg)
            self.assertNotIn('href=',svg)
        self.assertRegex(html,r'aria-current="page" href="/settings/account"><svg')

    def test_navigation_cleanup_legacy_routes_and_widgets(self):
        import dashboard_layout
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO dashboard_layout VALUES (1,1,%s) ON CONFLICT(user_id) DO UPDATE SET version=excluded.version,payload=excluded.payload",
                       (json.dumps({"order":["shortcuts","characters","calendar"],"hidden":["shortcuts","gear"]}),))
            self.assertEqual(dashboard_layout.load(db,1)["order"][:2],["characters","calendar"])
            self.assertEqual(dashboard_layout.load(db,1)["hidden"],["gear"])
        self.login()
        for old,new in (("/account","/settings/account"),("/admin","/settings/admin/appearance"),
                        ("/my-characters","/settings/my-characters"),("/guild/g1","/guild"),
                        ("/guild/g1/overview","/guild/overview"),("/guild/g1/settings","/settings/guild"),
                        ("/guild/g1/roles?q=abc","/settings/roles?q=abc"),
                        ("/guild/g1/series","/guild/events/series"),
                        ("/guild/g1/events/edit","/guild/events/edit")):
            result=self.c.get(old)
            self.assertEqual(result.status_code,302,old)
            self.assertEqual(result.location,new)
        html=self.c.get("/dashboard").text
        self.assertNotIn('data-dashboard-widget="shortcuts"',html)
        self.assertNotIn('data-widget-id="shortcuts"',html)
        self.assertIn('class="profile-languages"',html)
        self.assertIn('name="field" value="ui_language"',html)
        self.assertIn('name="field" value="wow_language"',html)
        self.assertNotIn('class="navlinks desktop-nav"',html)
        self.assertEqual(self.c.post("/settings/account/language",data={}).status_code,400)
        self.assertEqual(self.c.post("/settings/roles/2",data={}).status_code,400)
        self.assertEqual(app.test_client().get("/settings/admin").status_code,403)
        self.assertEqual(app.test_client().get("/settings/roles").status_code,404)

    def test_theme_palettes_and_accent_validation(self):
        from theme_config import PALETTES, contrast, validate_accent, palette
        self.assertGreaterEqual(len(PALETTES),6)
        for key,colors in PALETTES.items():
            self.assertGreaterEqual(contrast(colors["text"],colors["panel"]),4.5,key)
            self.assertGreaterEqual(contrast(colors["muted"],colors["panel"]),4.5,key)
            self.assertGreaterEqual(contrast(colors["gold"],colors["panel"]),4.5,key)
        self.assertFalse(validate_accent("classic","#000000"))
        self.assertFalse(validate_accent("light","#ffffff"))
        self.assertFalse(validate_accent("classic","#ffffff; background:red"))
        self.assertTrue(validate_accent("classic","#ffffff"))
        self.assertTrue(validate_accent("light","#111111"))
        self.assertEqual(palette("classic","#000000"),PALETTES["classic"])
        with connect() as db:db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        html=self.c.get("/admin",follow_redirects=True).text
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        data=dict(csrf=csrf,theme="light",use_accent="1",accent="#111111")
        self.assertEqual(self.c.post("/admin",data={**data,"accent":"#ffffff;--gold:red"}).status_code,400)
        self.assertEqual(self.c.post("/admin",data={**data,"accent":"#ffffff"}).status_code,400)
        self.assertEqual(self.c.post("/admin",data=data).status_code,302)
        html=app.test_client().get("/").text
        self.assertIn('data-theme="light"',html)
        self.assertIn("--gold:#111111",html)
        self.assertIn("guildwatch-icon.svg",html)
        self.assertEqual(self.c.post("/admin",data={**data,"use_accent":"0"}).status_code,302)
        self.assertIn("--gold:"+PALETTES["light"]["gold"],app.test_client().get("/").text)
        self.assertEqual(self.c.post("/admin",data={**data,"theme":"parchment"}).status_code,302)
        html=app.test_client().get("/").text
        self.assertIn('data-theme="parchment"',html)
        self.assertIn("--gold:#111111",html)
        self.assertEqual(self.c.post("/admin",data={**data,"theme":"parchment","use_accent":"0"}).status_code,302)
        self.assertIn("--gold:"+PALETTES["parchment"]["gold"],app.test_client().get("/").text)

    def test_public_landing_opt_in_and_xss(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
        self.login()
        html=self.c.get("/admin",follow_redirects=True).text
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        data=dict(csrf=csrf,landing_enabled="1",show_about="1",show_events="1",show_overview="1",about_de="<script>alert(1)</script>",about_en="English about")
        guest=app.test_client()
        self.assertNotIn("English about",guest.get("/?lang=en").text)
        self.assertEqual(guest.post("/admin/landing",data=data).status_code,400)
        self.assertEqual(self.c.post("/admin/landing",data={**data,"csrf":"wrong"}).status_code,400)
        self.assertEqual(self.c.post("/admin/landing",data={**data,"about_de":"x"*2001}).status_code,400)
        self.assertEqual(self.c.post("/admin/landing",data=data).status_code,303)
        html=guest.get("/").text
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",html)
        self.assertNotIn("<script>alert(1)</script>",html)
        self.assertNotIn("Öffentliche kommende Termine",html)
        self.assertNotIn("/guild/g1/overview",html)
        self.assertIn("English about",guest.get("/?lang=en").text)
        with connect() as db:db.execute("UPDATE guilds SET visibility='public' WHERE id='g1'")
        self.assertIn("Öffentliche kommende Termine",guest.get("/").text)
        self.assertIn("/guild/overview",guest.get("/").text)
        with connect() as db:
            events=[dict(id="web-open",source="web",revision=1,title="VisibleRaidTitle",startTime="2099-12-11T20:00:00",description="PrivateRaidNotes",raidLead="PrivateLeader",participantsComplete=True,participants=[dict(name="PrivateParticipant",status=6)]),
                    dict(id="web-hidden",source="web",revision=1,title="HiddenRaidTitle",startTime="2099-12-12T20:00:00"),
                    dict(id="web-old",source="web",revision=1,title="PastRaidTitle",startTime="2000-12-12T20:00:00")]
            db.execute("INSERT INTO snapshots VALUES ('Forever','Guild A',1,%s)",(json.dumps(dict(events=events,exportedAt=1)),))
            db.execute("INSERT INTO hidden_events VALUES ('g1','web-hidden')")
        html=guest.get("/?lang=en").text
        self.assertIn("VisibleRaidTitle",html)
        for value in ("PrivateRaidNotes","PrivateLeader","PrivateParticipant","HiddenRaidTitle","PastRaidTitle"):
            self.assertNotIn(value,html)
        self.assertEqual(self.c.post("/admin/landing",data={**data,"show_events":"0"}).status_code,303)
        self.assertNotIn("VisibleRaidTitle",guest.get("/").text)
        self.assertEqual(self.c.post("/admin/landing",data=data).status_code,303)
        with connect() as db:db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
        self.assertNotIn("VisibleRaidTitle",guest.get("/").text)
        self.assertEqual(self.c.post("/admin/landing",data={**data,"landing_enabled":"0"}).status_code,303)
        self.assertNotIn("&lt;script&gt;alert(1)&lt;/script&gt;",guest.get("/").text)
        self.assertEqual(self.c.get("/").location,"/dashboard")
        with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(self.c.post("/admin/landing",data=data).status_code,403)

    def test_localization_catalog_and_cache_isolation(self):
        from localization import UI_EN, ui, format_number
        from jinja2 import nodes
        from pathlib import Path
        for path in Path("templates").glob("*.html"):
            tree=app.jinja_env.parse(path.read_text(encoding="utf-8"))
            for node in tree.find_all(nodes.Filter):
                if node.name=="ui" and isinstance(node.node,nodes.Const) and isinstance(node.node.value,str):
                    self.assertIn(node.node.value,UI_EN,(path,node.node.value))
        self.assertTrue(all(isinstance(v,str) and v for v in UI_EN.values()))
        from flask import g
        from armory_v2 import section_data
        from armory import equipment
        now=int(time.time())
        realm="Forever:EU:PvE:Alliance"
        with connect() as db:
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','reputations',%s,%s)",(now,json.dumps({"reputations":[{"name":"Deutsch"}]})))
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','reputations:en_US',%s,%s)",(now,json.dumps({"reputations":[{"name":"English"}]})))
            db.execute("INSERT INTO armory_cache VALUES ('eu','test-mage',%s,%s)",(now,json.dumps([{"id":42,"name":"Deutsch","tooltip":[]}])) )
            db.execute("INSERT INTO armory_cache VALUES ('eu','test-mage:en_US',%s,%s)",(now,json.dumps([{"id":42,"name":"English","tooltip":[]}])) )
        with app.test_request_context():
            g.ui_language="en";g.wow_language="de"
            self.assertEqual(format_number(1234.5),"1,234.5")
            self.assertEqual(section_data(connect,realm,"Test Mage","reputations",True)["data"]["reputations"][0]["name"],"Deutsch")
            self.assertEqual(equipment(connect,realm,"Test Mage",testing=True)["items"][0]["name"],"Deutsch")
            g.ui_language="de";g.wow_language="en"
            self.assertEqual(format_number(1234.5),"1.234,5")
            self.assertEqual(section_data(connect,realm,"Test Mage","reputations",True)["data"]["reputations"][0]["name"],"English")
            self.assertEqual(equipment(connect,realm,"Test Mage",testing=True)["items"][0]["name"],"English")
            self.assertIsNone(section_data(connect,realm,"Test Mage","quests",True))
        self.assertEqual(ui("Anmeldung geschlossen.","en"),"Signup closed.")

    def test_dashboard_statistics_missing_and_permissions(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        html=self.c.get("/dashboard").text
        self.assertIn('data-dashboard-widget="gear"',html)
        self.assertIn('data-dashboard-widget="raid_activity"',html)
        self.assertIn("Keine Cache-Daten",html)
        with connect() as db:
            db.execute("INSERT INTO disabled_modules VALUES ('g1','loot')")
            db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
            db.execute("INSERT INTO users(id,username,password) VALUES (2,'visitor','')")
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
        html=self.c.get("/dashboard").text
        self.assertNotIn('data-dashboard-widget="gear"',html)
        self.assertNotIn('data-dashboard-widget="raid_activity"',html)
        other=app.test_client()
        with other.session_transaction() as s:s["sid"]=fixture_session("visitor")
        html=other.get("/dashboard").text
        self.assertNotIn('data-dashboard-widget="professions"',html)
        self.assertNotIn('data-dashboard-professions',html)
        self.assertNotIn('data-dashboard-widget="guild_activity"',html)

    def test_dashboard_activity_uses_current_roster_and_configured_visibility(self):
        from armory_v2 import record_equipment
        from recipe_activity import record_snapshot

        self.login()
        now=int(time.time())
        player=dict(id=42, name="Current Crafter", slug="current-crafter", classToken="MAGE", rank=3)
        legacy_player=dict(id=43,name="Legacy Crafter",slug="legacy-crafter",classToken="MAGE",rank=3)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance', visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(now,json.dumps([player,legacy_player])))
            for day,item_id in ((now//86400-2,111),(now//86400-1,112)):
                db.execute("INSERT INTO armory_history VALUES (\'eu\',\'legacy-crafter\',%s,%s)",(day,json.dumps([dict(id=item_id,name="Legacy ring",quality=4,slotType="FINGER_1")])))
            db.execute("INSERT INTO recipe_game_catalog VALUES (12321,22797,18168,'engineering','Disk','Disk')")
            for slug in ("current-crafter","former-member"):
                record_equipment(db,"eu",slug,now-90,[dict(id=101,name="Old ring",quality=4,slotType="FINGER_1")])
                record_equipment(db,"eu",slug,now-60,[dict(id=102,name="New ring",quality=4,slotType="FINGER_1"),
                                                     dict(id=103,name="Previously unreported slot",quality=4,slotType="FINGER_2")])
                profession=dict(profession={"id":202},known_recipes=[10])
                record_snapshot(db,"eu",slug,now-90,{"character":{"name":slug},"primaries":[profession]})
                record_snapshot(db,"eu",slug,now-60,{"character":{"name":slug},"primaries":[dict(profession,known_recipes=[10,12321])]})
        html=self.c.get("/dashboard").text
        self.assertIn('data-wow-item="102"',html)
        self.assertIn('data-wow-item="18291"',html)
        self.assertRegex(html,r'src="/assets/armory/eu/item/18291/[a-f0-9]{64}"')
        self.assertIn('/guild/character/Current%20Crafter',html)
        self.assertNotIn('data-wow-item="101"',html)
        self.assertNotIn('data-wow-item="103"',html)
        self.assertNotIn('data-wow-item="112"',html)  # legacy daily observation has no precise timestamp
        self.assertNotIn("Former Member",html)
        with connect() as db:
            db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(now-43201,))
        html=self.c.get("/dashboard").text
        self.assertNotIn('data-wow-item="102"',html)
        self.assertNotIn('data-wow-item="18291"',html)
        with connect() as db:
            db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(now,))
            db.execute("INSERT INTO disabled_modules VALUES ('g1','loot'),('g1','dashboard')")
        html=self.c.get("/dashboard").text
        self.assertNotIn('data-dashboard-widget="gear"',html)
        self.assertNotIn('data-dashboard-widget="new_recipes"',html)
        self.assertIn('data-dashboard-professions',html)

    @patch("quest_tracker.LEGENDARY_READY",True)
    def test_legendary_dashboard_media_with_legacy_and_forever_realm(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        response=self.c.get("/dashboard")
        self.assertEqual(response.status_code,200)
        self.assertIn('data-dashboard-widget="legendary"',response.text)
        self.assertIn('src="/static/icon-fallback.svg"',response.text)
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
        response=self.c.get("/dashboard")
        self.assertEqual(response.status_code,200)
        self.assertIn('/assets/armory/eu/item/266153/',response.text)

    def test_dashboard_widget_order(self):
        with connect() as db:db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        html=self.c.get("/dashboard").text
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        data=dict(csrf=csrf,visibility="available",visible=["calendar","characters"],order=["calendar","characters","gear","professions","raid_activity","guild_activity"])
        self.assertEqual(self.c.post("/dashboard/layout",data=data).status_code,303)
        html=self.c.get("/dashboard").text
        self.assertLess(html.index('data-dashboard-widget="calendar"'),html.index('data-dashboard-widget="characters"'))
        self.c.post("/dashboard/layout",data={**data,"visible":["characters"]})
        self.assertNotIn('data-dashboard-widget="calendar"',self.c.get("/dashboard").text)
        self.c.post("/dashboard/layout",data=data)
        self.c.post("/dashboard/layout",data={**data,"order":["unknown","calendar"]})
        html=self.c.get("/dashboard").text
        self.assertLess(html.index('data-dashboard-widget="calendar"'),html.index('data-dashboard-widget="characters"'))

    def test_dashboard_widget_visibility(self):
        with connect() as db:db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        html=self.c.get("/dashboard").text
        self.assertIn('data-dashboard-widget="calendar"',html)
        self.assertNotIn('data-dashboard-widget="shortcuts"',html)
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        self.assertEqual(self.c.post("/dashboard/layout",data=dict(csrf=csrf,visibility="available",visible=["characters","unknown"])).status_code,303)
        html=self.c.get("/dashboard").text
        self.assertNotIn('data-dashboard-widget="calendar"',html)
        self.assertNotIn('data-dashboard-widget="shortcuts"',html)
        with connect() as db:db.execute("INSERT INTO disabled_modules VALUES ('g1','dashboard')")
        self.c.post("/dashboard/layout",data=dict(csrf=csrf,visibility="available",visible=["calendar","characters"]))
        html=self.c.get("/dashboard").text
        self.assertNotIn('data-dashboard-widget="calendar"',html)
        self.assertNotIn('name="visible" value="calendar"',html)
        self.assertEqual(self.c.post("/dashboard/calendar",data=dict(csrf=csrf,mode="all")).status_code,404)
        with connect() as db:db.execute("DELETE FROM disabled_modules WHERE guild_id='g1'")
        self.c.post("/dashboard/layout",data=dict(csrf=csrf,action="reset"))
        self.assertIn('data-dashboard-widget="calendar"',self.c.get("/dashboard").text)

    def test_dashboard_layout_storage_and_reset(self):
        import dashboard_layout as layout
        with connect() as db:
            db.execute("INSERT INTO users(id,username,password) VALUES (2,'other','')")
            db.execute("INSERT INTO dashboard_calendar VALUES (1,'off')")
            layout.migrate(db)
            self.assertEqual(layout.load(db,1)["hidden"],["calendar"])
            self.assertEqual(layout.load(db,2),layout.normalize({}))
        with self.c.session_transaction() as s:s["sid"]=fixture_session()
        self.c.get("/dashboard")
        with self.c.session_transaction() as s:csrf=s["csrf"]
        self.assertEqual(self.c.post("/dashboard/layout",data=dict(csrf="wrong")).status_code,400)
        self.assertEqual(self.c.post("/dashboard/layout",data=dict(csrf=csrf,action="wrong")).status_code,400)
        self.assertEqual(self.c.post("/dashboard/layout",data=dict(csrf=csrf,order=["calendar","unknown","calendar"],hidden=["shortcuts","unknown"],visibility="1",user_id=2)).status_code,303)
        with connect() as db:
            self.assertEqual(layout.load(db,1),{"order":list(layout.WIDGETS),"hidden":[]})
            self.assertEqual(layout.load(db,2),layout.normalize({}))
            layout.migrate(db)
            self.assertEqual(layout.load(db,1)["hidden"],[])
        other=app.test_client()
        with other.session_transaction() as s:s["sid"]=fixture_session("other")
        other.get("/dashboard")
        with other.session_transaction() as s:other_csrf=s["csrf"]
        self.assertEqual(other.post("/dashboard/layout",data=dict(csrf=other_csrf,action="reset")).status_code,303)
        with connect() as db:self.assertEqual(layout.load(db,1)["hidden"],[])
        self.assertEqual(self.c.post("/dashboard/layout",data=dict(csrf=csrf,action="reset")).status_code,303)
        with connect() as db:
            self.assertEqual(layout.load(db,1),layout.normalize({}))
            self.assertIsNone(db.execute("SELECT mode FROM dashboard_calendar WHERE user_id=1").fetchone())

    def test_local_asset_cache_and_reject_unsigned_sources(self):
        import io
        from PIL import Image
        from local_assets import local_asset_url,allowed_source
        # These tests are also inherited by SecurityRegressionTests. Use a
        # separate disk and negative-cache state for each invocation.
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache=Path(directory.name)/"web-assets"
        patcher=patch("local_assets.cache_dir",return_value=cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        failures=patch("local_assets._failed",{})
        failures.start()
        self.addCleanup(failures.stop)
        source="https://cdn.discordapp.com/emojis/898011741735235645.png?size=64"
        for bad in ("http://cdn.discordapp.com/emojis/898011741735235645.png","https://cdn.discordapp.com.evil.invalid/emojis/898011741735235645.png","https://cdn.discordapp.com/emojis/../../x.png","https://127.0.0.1/x.png","https://wow.zamimg.com/images/wow/icons/large/x.jpg?redirect=evil"):
            self.assertFalse(allowed_source(bad))
        with app.test_request_context():
            path=local_asset_url(source)
            self.assertTrue(path.startswith("/assets/local/"))
        self.assertEqual(self.c.get(path[:-1]+("0" if path[-1]!="0" else "1")).status_code,404)
        self.assertEqual(self.c.get("/assets/local/abc/"+64*"0").status_code,404)
        buffer=io.BytesIO();Image.new("RGBA",(2,2),(1,2,3,255)).save(buffer,format="PNG")
        raw=buffer.getvalue()
        with patch("local_assets.fetch_image",return_value=raw) as fetch,patch.dict(app.config,TESTING=False):
            first=self.c.get(path)
            self.assertEqual(first.status_code,200)
            self.assertEqual(first.mimetype,"image/png")
            self.assertEqual(first.data,raw)
            first.close()
            second=self.c.get(path)
            self.assertEqual(second.data,raw)
            second.close()
            fetch.assert_called_once_with(source)
        self.assertTrue(any(cache.glob("*.png")))
        self.assertNotIn("cdn.discordapp.com",self.c.get("/").headers["Content-Security-Policy"])
        self.assertIn("img-src 'self' data:;",self.c.get("/").headers["Content-Security-Policy"])
        result=self.c.get("/assets/wow/classicon_shaman.jpg")
        self.assertEqual(result.status_code,200)
        self.assertNotIn("Location",result.headers)
        result.close()
        # A failing upstream may not redirect a browser, even for an uncached icon.
        from urllib.error import HTTPError
        with patch("local_assets.fetch_image",side_effect=HTTPError(source,302,"redirect",{},None)),patch.dict(app.config,TESTING=False):
            failed=self.c.get("/assets/wow/classicon_warrior.jpg")
            self.assertEqual(failed.status_code,200)
            self.assertNotIn("Location",failed.headers)
            self.assertEqual(failed.mimetype,"image/svg+xml")
            failed.close()

    def test_asset_original_fallback_chain(self):
        import io
        from PIL import Image
        from local_assets import FOREVER_STAFF_ART,FOREVER_HOPE_ART,FOREVER_COMMUNE_ART,allowed_source,named_icon_sources
        from armory_ui import clean_icon
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache=Path(directory.name)/"web-assets"
        stream=io.BytesIO()
        Image.new("RGB",(4,4),(22,55,77)).save(stream,format="PNG")
        raw=stream.getvalue()
        primary="https://render.worldofwarcraft.com/forever/icons/56/inv_staff_13.jpg"
        question="https://render.worldofwarcraft.com/forever/icons/56/inv_misc_questionmark.jpg"
        with self.assertRaises(ValueError):
            clean_icon(dict(assets=[dict(key="icon",value=question)]))
        self.assertEqual(clean_icon(dict(assets=[dict(key="icon",value=question),dict(key="icon-56",value=primary)])),dict(url=primary))
        self.assertTrue(allowed_source(FOREVER_STAFF_ART))
        self.assertTrue(allowed_source(FOREVER_HOPE_ART))
        for bad in (FOREVER_STAFF_ART+"?x=1",FOREVER_STAFF_ART.replace("7957679","1"),FOREVER_STAFF_ART.replace("assets.wow-forever.gg","assets.wow-forever.gg.evil.invalid")):
            self.assertFalse(allowed_source(bad))
        with app.test_request_context('/'):
            app.preprocess_request()
            context={}
            app.update_template_context(context)
            url=lambda kind,id:context["armory_asset_url"]("Forever:EU:PvE:Alliance",kind,id)
            staff,spell,item,hope=url("item",266153),url("spell",1279507),url("item",2840),url("item",271789)
        with connect() as db:
            db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
        # Primary metadata may resolve while the original raster is unavailable.
        # Test the route end-to-end including signed URL and real image response.
        def image_fetch(source):
            if source==primary:raise OSError("fixture CDN unavailable")
            return raw
        with patch("local_assets.cache_dir",return_value=cache),patch("local_assets._failed",{}),patch("armory_ui.static_data",return_value=dict(url=primary)),patch("local_assets.fetch_image",side_effect=image_fetch) as fetch,patch.dict(app.config,TESTING=False):
            response=self.c.get(staff)
            self.assertEqual(response.mimetype,"image/png")
            self.assertEqual(response.data,raw)
            response.close()
            self.assertEqual([x.args[0] for x in fetch.call_args_list],[primary,FOREVER_STAFF_ART])
            fetch.reset_mock()
            response=self.c.get(staff)
            self.assertEqual(response.data,raw)
            response.close()
            fetch.assert_not_called()
            for path,expected in ((spell,FOREVER_COMMUNE_ART),(item,named_icon_sources("inv_ingot_02")[0]),(hope,FOREVER_HOPE_ART)):
                fetch.reset_mock()
                response=self.c.get(path)
                self.assertEqual(response.mimetype,"image/png")
                response.close()
                fetch.assert_called_once_with(expected)

    def test_tracker_originals_without_blizzard_or_catalog_metadata(self):
        import io
        from PIL import Image
        from quest_tracker import (TALDRAMIR_MEDIA,VESSELS,LATER_STAGES,
                                   TRACKER_ITEM_ICON_NAMES)
        from armory_ui import SPELL_ICON_NAMES,STAFF_ITEM_IDS
        from local_assets import (FOREVER_STAFF_ART,FOREVER_HOPE_ART,
                                  FOREVER_HEXXED_ART,FOREVER_COMMUNE_ART,
                                  allowed_source,named_icon_sources)
        media=set(TALDRAMIR_MEDIA.values())|{("item",266153),("item",266436)}
        media.update((kind,id) for _,kind,id in LATER_STAGES)
        for _,id,_,_,letter,materials in VESSELS:
            media.update((("item",id),("item",letter)))
            media.update(("item",mid) for mid,_,_ in materials)
        fixed={**{("item",id):FOREVER_STAFF_ART for id in STAFF_ITEM_IDS},
               ("item",271789):FOREVER_HOPE_ART,("item",266143):FOREVER_HEXXED_ART,
               ("spell",1279507):FOREVER_COMMUNE_ART}
        sources={}
        for kind,id in media:
            names=TRACKER_ITEM_ICON_NAMES if kind=="item" else SPELL_ICON_NAMES
            candidates=named_icon_sources(names.get(id))
            self.assertTrue((kind,id) in fixed or candidates,(kind,id))
            sources[kind,id]=fixed.get((kind,id)) or candidates[0]
            self.assertTrue(allowed_source(sources[kind,id]))
        self.assertEqual(len(media),42)
        self.assertFalse(allowed_source(FOREVER_HEXXED_ART.replace("5931420","5931421")))
        self.assertFalse(allowed_source(FOREVER_COMMUNE_ART+"?arbitrary=1"))
        with app.test_request_context("/"):
            app.preprocess_request()
            context={}
            app.update_template_context(context)
            urls={key:context["armory_asset_url"]("Forever:EU:PvE:Alliance",*key)
                  for key in media}
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache=Path(directory.name)/"web-assets"
        stream=io.BytesIO()
        Image.new("RGB",(4,4),(22,55,77)).save(stream,format="PNG")
        raw=stream.getvalue()
        with patch("local_assets.cache_dir",return_value=cache),patch("local_assets._failed",{}),patch("armory_ui.static_data",return_value=None),patch("local_assets.fetch_image",return_value=raw) as fetch,patch.dict(app.config,TESTING=False):
            for key,source in sorted(sources.items()):
                with self.subTest(media=key):
                    response=self.c.get(urls[key])
                    self.assertEqual(response.status_code,200)
                    self.assertEqual(response.mimetype,"image/png")
                    self.assertEqual(response.data,raw)
                    self.assertNotEqual(response.headers.get("X-Guildwatch-Asset"),"fallback")
                    response.close()
            self.assertEqual({call.args[0] for call in fetch.call_args_list},set(sources.values()))
            fetch.reset_mock()
            for url in urls.values():
                response=self.c.get(url)
                self.assertEqual(response.data,raw)
                response.close()
            fetch.assert_not_called()

    def test_all_known_named_asset_routes_deliver_raster(self):
        import io
        from PIL import Image
        from wow_assets import CLASS_ICONS,PROF_ICONS,ICON_ROOT
        from characters import SPEC_ICONS
        from quest_tracker import TRACKER_ICONS
        from local_assets import named_icon_sources
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache=Path(directory.name)/"web-assets"
        cache.mkdir()
        stream=io.BytesIO()
        Image.new("RGB",(4,4),(1,2,3)).save(stream,format="PNG")
        raw=stream.getvalue()
        names=set(CLASS_ICONS.values())|set(PROF_ICONS.values())|set(SPEC_ICONS.values())|set(TRACKER_ICONS)
        names.discard("inv_misc_questionmark")
        for name in names:
            (cache/(sha256((ICON_ROOT+name+".jpg").encode()).hexdigest()+".png")).write_bytes(raw)
        with patch("local_assets.cache_dir",return_value=cache),patch("local_assets.fetch_image",side_effect=AssertionError("Fixture should use cache")):
            for name in sorted(names):
                with self.subTest(icon=name):
                    response=self.c.get("/assets/wow/"+name+".jpg")
                    self.assertEqual(response.status_code,200)
                    self.assertEqual(response.mimetype,"image/png")
                    self.assertEqual(response.data,raw)
                    self.assertNotIn("X-Guildwatch-Asset",response.headers)
                    response.close()
        for filename in ("quest-tracker.css","rank-permissions.js","bnet-continue.js","discord-continue.js","icon-fallback.svg","guildwatch-emblem.svg"):
            version=app.config["STATIC_ASSET_VERSIONS"][filename]
            self.assertRegex(version,r"^[0-9a-f]{12}$")
            response=self.c.get("/static/"+filename+"?v="+version)
            self.assertEqual(response.status_code,200)
            self.assertIn("immutable",response.headers["Cache-Control"])
            response.close()

    def test_linked_discord_avatar_asset_and_revocation(self):
        from local_assets import local_asset_url
        did="123456789012345678"
        avatar="b"*32
        with app.test_request_context():
            path=local_asset_url("https://cdn.discordapp.com/avatars/"+did+"/"+avatar+".png?size=64")
        self.assertEqual(self.c.get(path).status_code,404)
        fixture_session("leader")
        with connect() as db:
            db.execute("INSERT INTO discord_account_links VALUES (%s,%s,%s,1)",("fixture-leader",did,"Fixture Discord"))
            db.execute("INSERT INTO discord_oauth_profiles VALUES (%s,%s,%s,1)",(did,avatar,did))
        with patch("local_assets.serve_image",return_value=app.response_class(b"fixture",mimetype="image/png")) as serve:
            response=self.c.get(path)
            self.assertEqual(response.status_code,200)
            self.assertIn("no-store",response.headers["Cache-Control"])
            serve.assert_called_once()
            with connect() as db:
                db.execute("DELETE FROM discord_oauth_profiles WHERE discord_id=%s",(did,))
            self.assertEqual(self.c.get(path).status_code,404)
            serve.assert_called_once()

    def test_local_armory_art_and_render_urls(self):
        from armory_ui import talent_art
        from local_assets import local_asset_url
        with app.test_request_context():
            art=app.jinja_env.filters["talent_art"]({"name":"Elementar"},"SHAMAN")
            self.assertTrue(art["background"].startswith("/assets/local/"))
            self.assertTrue(art["icon"].startswith("/assets/local/"))
            render=local_asset_url("https://render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png")
        result=self.c.get(render)
        self.assertEqual(result.status_code,404)
        self.assertNotIn("Location",result.headers)
        # A missing full-size background must not render the icon placeholder.
        with tempfile.TemporaryDirectory() as directory,patch("local_assets.cache_dir",return_value=Path(directory)):
            missing=self.c.get(art["background"])
            self.assertEqual(missing.status_code,404)
            self.assertEqual(missing.headers.get("X-Guildwatch-Asset"),"fallback")
            self.assertNotEqual(missing.mimetype,"image/svg+xml")
            missing.close()

    def test_independent_language_preferences(self):
        self.login()
        with self.c.session_transaction() as s:csrf=s["csrf"]
        url="/account/language"
        self.assertEqual(self.c.post(url,data={"field":"ui_language","value":"en"}).status_code,400)
        self.assertEqual(self.c.post(url,data={"csrf":csrf,"field":"ui_language","value":"fr"}).status_code,400)
        result=self.c.post(url,data={"csrf":csrf,"field":"ui_language","value":"en","return_to":"/account"})
        self.assertEqual(result.status_code,303)
        page=self.c.get("/account",follow_redirects=True).get_data(as_text=True)
        self.assertIn('lang="en" data-wow-language="de"',page)
        self.assertIn("My account",page)
        self.assertIn('id="profile-menu"',page)
        popup=page.split('class="profile-languages"',1)[1].split('</details>',1)[0]
        self.assertIn('name="field" value="ui_language"',popup)
        self.assertIn('name="field" value="wow_language"',popup)
        self.assertIn('name="csrf" value="'+csrf+'"',popup)
        self.assertIn('name="return_to" value="/settings/account?"',popup)
        guest=app.test_client()
        self.assertNotIn('id="profile-menu"',guest.get("/?lang=en").text)
        self.assertIn('lang="en" data-wow-language="de"',guest.get("/?lang=en").text)
        result=self.c.post(url,data={"csrf":csrf,"field":"wow_language","value":"en","return_to":"//evil.example/"})
        self.assertEqual(result.location,"/settings/account")
        for target in ("/%2fevil.example", "/%5cevil.example", "/%0aevil", "/%7f", "/%6cogout", "/%ff"):
            result=self.c.post(url,data={"csrf":csrf,"field":"wow_language","value":"en","return_to":target})
            self.assertEqual(result.location,"/settings/account")
        result=self.c.post(url,data={"csrf":csrf,"field":"wow_language","value":"en","return_to":"/guild?lang=en#raid"})
        self.assertEqual(result.location,"/guild?lang=en#raid")
        page=self.c.get("/account",follow_redirects=True).get_data(as_text=True)
        self.assertIn('lang="en" data-wow-language="en"',page)
        with connect() as db:
            self.assertEqual(tuple(db.execute("SELECT ui_language,wow_language FROM user_languages WHERE user_id=1").fetchone()),("en","en"))
            db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
        self.assertEqual(self.c.get("/assets/wow/item/2840/tooltip").json["name"],"Copper Bar")
        self.c.post(url,data={"csrf":csrf,"field":"ui_language","value":"de"})
        page=self.c.get("/account",follow_redirects=True).get_data(as_text=True)
        self.assertIn('lang="de" data-wow-language="en"',page)

    def test_setup_readiness_does_not_expose_secrets(self):
        with connect() as db:
            db.execute("DELETE FROM guild_keys")
            db.execute("DELETE FROM guilds")
            db.execute("DELETE FROM users")
        self.addCleanup(self.clear_setup_config)
        page=self.c.get("/setup",base_url=ORIGIN)
        self.assertEqual(page.status_code,200)
        self.assertIn("docker compose exec guildwatch python app.py setup-token",page.text)
        self.assertIn("Noch nicht eingerichtet",page.text)
        self.assertIn("Anmeldung blockiert: Erzeuge zuerst",page.text)
        self.assertRegex(page.text,r'<button type="submit" aria-describedby="setup-blocked" disabled>[\s\S]*?<span class="action-label">Mit Battle.net anmelden</span></button>')
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('setup_token','fixture-private-digest')")
        page=self.c.get("/setup",base_url=ORIGIN)
        self.assertNotIn("fixture-private-digest",page.text)
        self.assertNotIn('id="setup-blocked"',page.text)
        self.assertRegex(page.text,r'<button type="submit" >[\s\S]*?<span class="action-label">Mit Battle.net anmelden</span></button>')
        insecure=self.c.get("/setup",base_url="http://guildsync.motrish.de")
        self.assertIn("HTTPS erforderlich",insecure.text)
        self.assertIn("Anmeldung blockiert: Guildwatch erkennt keine HTTPS-Verbindung",insecure.text)
        self.assertRegex(insecure.text,r'<button type="submit" aria-describedby="setup-blocked" disabled>[\s\S]*?<span class="action-label">Mit Battle.net anmelden</span></button>')

    def test_setup_refuses_insecure_or_invalid_code_before_blizzard(self):
        with connect() as db:
            db.execute("DELETE FROM guild_keys")
            db.execute("DELETE FROM guilds")
            db.execute("DELETE FROM users")
            db.execute("INSERT INTO portal_config VALUES ('setup_token',%s)",(sha256(b"setup").hexdigest(),))
        self.addCleanup(self.clear_setup_config)
        with patch("bnet_portal.credentials") as credentials:
            for origin,token,expected in (("http://guildsync.motrish.de","setup",400),
                                          (ORIGIN,"wrong",403)):
                page=self.c.get("/setup",base_url=origin)
                csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
                response=self.c.post("/setup",base_url=origin,data=dict(csrf=csrf,token=token))
                self.assertEqual(response.status_code,expected)
            credentials.assert_not_called()
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_auth_flow").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM portal_config WHERE name='setup_token'").fetchone()[0],1)

    def test_setup_reports_safe_upstream_failure_details(self):
        from urllib.error import HTTPError, URLError
        with connect() as db:
            db.execute("DELETE FROM guild_keys")
            db.execute("DELETE FROM guilds")
            db.execute("DELETE FROM users")
            db.execute("INSERT INTO portal_config VALUES ('setup_token',%s)",(sha256(b"setup").hexdigest(),))
        self.addCleanup(self.clear_setup_config)
        page=self.c.get("/setup",base_url=ORIGIN)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        data=dict(csrf=csrf,token="setup",name="Fixture",region="EU",ruleset="PvE",faction="Alliance",
                  client_id="fixture-client",client_secret="fixture-secret",origin=ORIGIN)
        response=self.c.post("/setup",base_url=ORIGIN,data=dict(data,token="wrong"))
        self.assertEqual(response.status_code,403)
        self.assertIn("Setup-Code ungültig",response.text)
        for error,status,message in (
            (HTTPError("https://oauth.battle.net/token",401,"private-upstream-detail",{},None),400,"API-Zugangsdaten abgelehnt"),
            (URLError("private-upstream-detail"),503,"DNS, Internetzugang und TLS"),
            (HTTPError("https://oauth.battle.net/token",503,"private-upstream-detail",{},None),503,"derzeit nicht verfügbar"),
            (ValueError("private-upstream-detail"),400,"Ungültige API-Antwort"),
        ):
            with self.subTest(message=message),patch("bnet_portal.credentials",side_effect=error):
                response=self.c.post("/setup",base_url=ORIGIN,data=data)
                self.assertEqual(response.status_code,status)
                self.assertIn(message,response.text)
                self.assertNotIn("private-upstream-detail",response.text)
                self.assertNotIn("fixture-secret",response.text)
                self.assertIn("Zurück zur Einrichtung",response.text)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_auth_flow").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM portal_config WHERE name='setup_token'").fetchone()[0],1)

    def test_setup_single_guild(self):
        import hashlib
        with connect() as db:
            db.execute("DELETE FROM guild_keys")
            db.execute("DELETE FROM guilds")
            db.execute("DELETE FROM users")
            db.execute("INSERT INTO portal_config VALUES ('setup_token',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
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

    def test_modern_invitation_lifecycle(self):
        from concurrent.futures import ThreadPoolExecutor
        with connect() as db:
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO users(id,username,password) VALUES (2,'invite-a','unused'),(3,'invite-b','unused')")
        self.login()
        self.c.get("/guild/g1/settings/access")
        with self.c.session_transaction() as session:csrf=session["csrf"]
        def create(**fields):
            response=self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="viewer",**fields))
            self.assertEqual(response.status_code,200)
            return re.search(r"/invite/(gsv_[A-Za-z0-9_-]+)",response.text).group(1)
        token=create(label="One member",expires_days="7",max_uses="1")
        clients=[]
        for name in ("invite-a","invite-b"):
            client=app.test_client()
            with client.session_transaction() as session:session["sid"]=fixture_session(name)
            page=client.get("/invite/"+token,follow_redirects=True)
            self.assertEqual(page.status_code,200)
            with client.session_transaction() as session:nonce=session["csrf"]
            clients.append((client,nonce))
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM members").fetchone()[0],0)
        def redeem(pair):
            client,nonce=pair
            return client.post("/join",data=dict(csrf=nonce,invite="1",invite_digest=sha256(token.encode()).hexdigest())).status_code
        client,nonce=clients[0]
        self.assertEqual(client.post("/join",data=dict(csrf=nonce,invite="1",invite_digest="0"*64)).status_code,403)
        self.assertEqual(client.post("/join",data=dict(csrf=nonce,invite="1",invite_digest="ä"*64)).status_code,403)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(redeem,clients))
        self.assertEqual(sorted(outcomes),[303,403])
        winner=clients[outcomes.index(303)][0]
        with connect() as db:
            kid,count=db.execute("SELECT id,use_count FROM guild_keys WHERE label='One member'").fetchone()
            self.assertEqual(count,1)
            db.execute("UPDATE guild_keys SET expires=%s WHERE id=%s",(int(time.time())-1,kid))
        self.assertEqual(winner.get("/guild/g1",follow_redirects=True).status_code,200)
        self.assertEqual(app.test_client().get("/invite/"+token).status_code,404)
        self.assertEqual(self.c.post(f"/guild/g1/keys/{kid}/close",data=dict(csrf=csrf)).status_code,302)
        self.assertEqual(winner.get("/guild/g1",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.post(f"/guild/g1/keys/{kid}/revoke",data=dict(csrf=csrf)).status_code,302)
        self.assertEqual(winner.get("/guild/g1",follow_redirects=True).status_code,404)
        self.assertEqual(self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="viewer",expires_days="-1")).status_code,400)
        self.assertEqual(self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="viewer",max_uses="-1")).status_code,400)

    def test_invite_battlenet_login_continuation(self):
        with connect() as db:
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
        self.login()
        with self.c.session_transaction() as session:csrf=session["csrf"]
        created=self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="viewer",max_uses="5"))
        self.assertEqual(created.status_code,200)
        token=re.search(r"/invite/(gsv_[A-Za-z0-9_-]+)",created.text).group(1)
        guest=app.test_client()
        self.assertEqual(guest.get("/invite/"+token,base_url=ORIGIN,follow_redirects=True).status_code,200)
        callback=self.oauth(guest,subject="fixture-invited-new",expected=303)
        self.assertEqual(urlsplit(callback.location).path,"/invite")
        preview=guest.get("/invite",base_url=ORIGIN)
        self.assertIn("Guild A",preview.text)
        self.assertEqual(guest.get("/guild/g1",base_url=ORIGIN,follow_redirects=True).status_code,404)
        nonce=re.search(r'name="csrf" value="([^"]+)"',preview.text).group(1)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM members").fetchone()[0],0)
        self.assertEqual(guest.post("/join",base_url=ORIGIN,data=dict(csrf=nonce,invite="1",invite_digest=sha256(token.encode()).hexdigest())).status_code,303)
        self.assertEqual(guest.get("/guild/g1",base_url=ORIGIN,follow_redirects=True).status_code,200)
        self.assertEqual(guest.get("/guild/g2",base_url=ORIGIN,follow_redirects=True).status_code,404)
        self.assertEqual(guest.post("/guild/g1/keys",base_url=ORIGIN,data=dict(csrf=nonce,kind="calendar")).status_code,404)

    def test_modern_calendar_link_rotation(self):
        self.seed_events()
        self.login()
        page=self.c.get("/guild/g1/settings/calendar-access")
        self.assertEqual(page.status_code,200)
        with self.c.session_transaction() as session:csrf=session["csrf"]
        created=self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="calendar",label="Outlook",expires_days="30"))
        self.assertEqual(created.status_code,200)
        token=re.search(r"/calendar/(gsc_[A-Za-z0-9_-]+)\.ics",created.text).group(1)
        visitor=app.test_client()
        feed=visitor.get("/calendar/"+token+".ics")
        self.assertEqual(feed.status_code,200)
        self.assertIn("Test raid",feed.text)
        self.assertEqual(feed.headers["Cache-Control"],"private, no-store")
        with connect() as db:
            kid,used,count=db.execute("SELECT id,used,use_count FROM guild_keys WHERE label='Outlook'").fetchone()
            self.assertIsNotNone(used)
            self.assertEqual(count,1)
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1','1') ON CONFLICT DO NOTHING")
        self.assertNotIn("Test raid",visitor.get("/calendar/"+token+".ics").text)
        with connect() as db:
            db.execute("DELETE FROM hidden_events WHERE guild_id='g1'")
        rotated=self.c.post(f"/guild/g1/keys/{kid}/rotate",data=dict(csrf=csrf,expires_days="7"))
        self.assertEqual(rotated.status_code,200)
        new=re.search(r"/calendar/(gsc_[A-Za-z0-9_-]+)\.ics",rotated.text).group(1)
        self.assertNotEqual(token,new)
        self.assertEqual(visitor.get("/calendar/"+token+".ics").status_code,404)
        self.assertEqual(visitor.get("/calendar/"+new+".ics").status_code,200)
        with connect() as db:
            db.execute("UPDATE guild_keys SET expires=%s WHERE digest=%s",(int(time.time())-1,sha256(new.encode()).hexdigest()))
        self.assertEqual(visitor.get("/calendar/"+new+".ics").status_code,404)
        self.assertEqual(self.c.post(f"/guild/g1/keys/{kid}/rotate",data=dict(csrf=csrf)).status_code,404)

    def test_guild_roles(self):
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO users VALUES (2,'helper',%s,0)",(generate_password_hash("test-password-123"),))
            db.execute("INSERT INTO users VALUES (3,'outsider','unused',0)")
            key = db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','member-key','viewer','helper',0) RETURNING id").fetchone()[0]
            db.execute("INSERT INTO members VALUES ('g1',2,%s)",(key,))
        self.login()
        member = app.test_client()
        visitor = app.test_client()
        roles = "/settings/roles"
        edit = "/guild/events/edit"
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
        self.assertEqual(member.get("/guild/g1/claims",follow_redirects=True).status_code,404)
        self.assertEqual(member.post("/guild/g1/claim",data=dict(csrf=member_csrf)).status_code,404)
        self.assertEqual(member.get(roles).status_code,404)
        self.assertEqual(member.post(roles+"/2",data=dict(csrf=member_csrf,role="raid_leader",previous="officer")).status_code,404)
        self.assertEqual(member.get("/guild/g1/settings",follow_redirects=True).status_code,404)
        self.assertEqual(member.get("/admin",follow_redirects=True).status_code,403)
        self.assertEqual(member.get(edit).status_code,404)
        self.assertEqual(assign(2,"raid_leader","officer").status_code,302)
        self.assertIn(edit,member.get("/guild/g1",follow_redirects=True).text)
        self.assertEqual(member.get("/guild/g1/claims",follow_redirects=True).status_code,404)
        self.assertEqual(member.get("/guild/g2/events/edit",follow_redirects=True).status_code,404)
        data = dict(csrf=member_csrf,action="save",title="Test raid",event_type="raid",start="2099-12-11T20:00")
        self.assertEqual(member.post(edit,data=data).status_code,302)
        event_id = self.c.get("/api/v1/guilds/g1/events").json["events"][0]["id"]
        self.assertEqual(member.post("/guild/g1/event-visibility",data=dict(csrf=member_csrf,event_id=event_id,hidden="1")).status_code,302)
        self.assertIn("Test raid",member.get("/guild/g1",follow_redirects=True).text)
        self.assertEqual(member.get("/api/v1/guilds/g1/events").json["events"],[])
        self.assertEqual(visitor.get("/guild/g1",follow_redirects=True).status_code,404)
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
        page=self.c.get("/settings/admin/modules").text
        csrf=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
        keys=re.findall(r'name="enabled" value="([^"]+)"',page)
        self.assertEqual(set(keys),{"signups","dashboard","discord","loot","wishlist","auctionhouse"})
        def save(enabled, previous=""):
            return self.c.post("/admin/modules",data=dict(csrf=csrf,enabled=enabled,confirm="modules",previous=previous)).status_code
        self.assertEqual(save(["unknown"]),400)
        self.assertEqual(save(["discord"]),302)
        self.assertEqual(save(keys),409)
        self.assertEqual(current_config("g1")["loot_news"],0)
        self.assertNotIn("Meine Termine",self.c.get("/dashboard").text)
        self.assertEqual(self.c.post("/dashboard/calendar",data=dict(csrf=csrf,mode="all")).status_code,404)
        self.assertEqual(self.c.get("/guild/g1/modules/loot",follow_redirects=True).status_code,404)
        self.assertNotIn("/modules/loot",self.c.get("/guild/g1/overview",follow_redirects=True).text)
        self.assertEqual(self.c.post("/guild/g1/module-visibility",data=dict(csrf=csrf,loot="on")).status_code,404)
        self.assertEqual(self.c.post("/guild/g1/module-visibility",data=dict(csrf=csrf)).status_code,404)
        self.assertEqual(save([],",".join(sorted(set(keys)-{"discord"}))),302)
        self.assertEqual(configs(),[])
        self.assertIsNone(current_config("g1"))
        self.assertEqual(self.c.post("/guild/g1/discord",data=dict(csrf=csrf)).status_code,404)
        self.assertNotIn("Discord-Integration",self.c.get("/guild/g1/settings",follow_redirects=True).text)
        all_disabled=",".join(sorted(keys))
        self.assertEqual(save(keys,all_disabled),302)
        self.assertEqual(current_config("g1")["loot_news"],1)
        self.assertEqual(app.test_client().get("/guild/g1/modules/loot",follow_redirects=True).status_code,200)
        with connect() as db:
            self.assertEqual(db.execute("SELECT payload FROM guild_view_data WHERE module='loot'").fetchone()[0],"[]")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(save([]),403)

    def test_privacy_export_and_confirmed_deletion(self):
        from local_assets import local_asset_url
        member=app.test_client()
        did="123456789012345678"
        avatar="a"*32
        personal_token="personal-fixture-secret"
        calendar_token="calendar-fixture-secret"
        event=dict(id="web-privacy",source="web",revision=1,title="Privacy raid",
                   startTime="2099-12-11T20:00:00",creatorName="Memberchar",creatorUserId=2,
                   raidLead="Memberchar",participantsComplete=True,
                   participants=[dict(name="Memberchar",status=8,role="T"),
                                 dict(name="Otherchar",status=8,role="H")])
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO users VALUES (2,'privacy-member','excluded-credential',0)")
            db.execute("INSERT INTO users VALUES (3,'other-private-user','other-secret',0)")
            db.execute("INSERT INTO character_claims VALUES ('g1','memberchar',2,'Memberchar')")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-privacy',2,'memberchar','Memberchar','T',8,'')")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-privacy',3,'otherchar','Otherchar','H',8,'')")
            db.execute("INSERT INTO raid_signup_notes VALUES ('g1','web-privacy',2,'own-private-note'),('g1','web-privacy',3,'foreign-private-note')")
            db.execute("INSERT INTO snapshots VALUES ('Forever','Guild A',1,%s)",(json.dumps(dict(events=[event],exportedAt=1)),))
            db.execute("INSERT INTO personal_feeds VALUES (%s,'g1',2,'Memberchar',1)",(sha256(personal_token.encode()).hexdigest(),))
            db.execute("INSERT INTO account_calendars VALUES (%s,2,'all',1)",(sha256(calendar_token.encode()).hexdigest(),))
            db.execute("INSERT INTO user_languages VALUES (2,'en','de')")
            db.execute("INSERT INTO bnet_recovery VALUES (2,'fixture-recovery-secret',%s)",(int(time.time())+600,))
            db.execute("INSERT INTO security_audit(stamp,actor,action,guild_id) VALUES (%s,2,'fixture.action','g1')",(int(time.time()),))
        sid=fixture_session("privacy-member")
        other_sid=fixture_session("privacy-member")
        with connect() as db:
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-privacy-member',%s,'member-discord',1)",(did,))
            db.execute("INSERT INTO discord_oauth_profiles VALUES (%s,%s,%s,1)",(did,avatar,did))
            db.execute("INSERT INTO discord_oauth_flows VALUES ('flow','sid','fixture-privacy-member','verifier','fingerprint',%s)",(int(time.time())+600,))
            db.execute("INSERT INTO bnet_auth_flow VALUES ('refresh-flow','state',%s,%s)",
                       (json.dumps(dict(mode="refresh",session=sha256(other_sid.encode()).hexdigest())),int(time.time())+600))
        with member.session_transaction(base_url=ORIGIN) as sess:sess["sid"]=sid
        page=member.get("/account",follow_redirects=True,base_url=ORIGIN)
        self.assertIn("Export my data",page.text)
        self.assertIn("Delete my Guildwatch account",page.text)
        with member.session_transaction(base_url=ORIGIN) as sess:csrf=sess["csrf"]
        def post(path,**data):
            return member.post(path,data=dict(csrf=csrf,**data),base_url=ORIGIN)
        self.assertEqual(app.test_client().post("/account/privacy/export").status_code,400)
        self.assertEqual(member.post("/account/privacy/export",data=dict(csrf="wrong"),base_url=ORIGIN).status_code,400)
        export=post("/account/privacy/export",user_id="3")
        self.assertEqual(export.status_code,200)
        self.assertIn("no-store",export.headers["Cache-Control"])
        self.assertIn("attachment",export.headers["Content-Disposition"])
        self.assertEqual(export.json["account"]["id"],2)
        self.assertEqual(export.json["raid_signups"][0]["name"],"Memberchar")
        self.assertEqual(export.json["raid_signup_notes"],[dict(guild_id="g1",event_id="web-privacy",note="own-private-note")])
        self.assertNotIn("foreign-private-note",export.text)
        self.assertEqual(export.json["discord"][0]["discord_id"],did)
        self.assertEqual(export.json["created_events"][0]["id"],"web-privacy")
        for secret in ("other-private-user","Otherchar","excluded-credential","other-secret","fixture-recovery-secret",
                       personal_token,calendar_token,sha256(personal_token.encode()).hexdigest(),sid,other_sid):
            self.assertNotIn(secret,export.text)
        self.assertEqual(post("/account/privacy/delete",confirm="wrong").status_code,400)
        with app.test_request_context():
            avatar_path=local_asset_url("https://cdn.discordapp.com/avatars/"+did+"/"+avatar+".png?size=64")
        # No actual provider requests in CI; exercise the real OAuth callback
        # and distinguish correct subject from an unrelated Battle.net account.
        def authorize(subject):
            with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=ORIGIN),patch("bnet_auth.exchange",return_value="fixture-access"),patch("bnet_auth.identity",return_value=(subject,"Fixture")):
                start=post("/account/privacy/delete",confirm="DELETE")
                self.assertEqual(start.status_code,200)
                with connect() as db:
                    self.assertIsNotNone(db.execute("SELECT id FROM users WHERE id=2").fetchone())
                target=unescape(re.search(r'id="bnet-continue" href="([^"]+)"',start.text).group(1))
                state=parse_qs(urlsplit(target).query)["state"][0]
                callback="/account/battlenet/callback?"+urlencode(dict(state=state,code="fixture-code"))
                response=member.get(callback,base_url=ORIGIN)
                self.assertEqual(member.get(callback,base_url=ORIGIN).status_code,403)
                return response
        self.assertEqual(authorize("other-subject").status_code,403)
        self.assertEqual(authorize("fixture-privacy-member").status_code,303)
        with connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM users WHERE id=2").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM users WHERE id=3").fetchone())
            self.assertEqual(db.execute("SELECT note FROM raid_signup_notes WHERE user_id=3").fetchone()[0],"foreign-private-note")
            for table in ("raid_signup_notes","event_signups","character_claims","personal_feeds","account_calendars","user_languages","web_sessions","bnet_recovery"):
                self.assertIsNone(db.execute("SELECT 1 FROM "+table+" WHERE user_id=2").fetchone(),table)
            for table in ("discord_account_links","discord_oauth_profiles","discord_oauth_flows","bnet_auth_flow"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0,table)
            self.assertIsNone(db.execute("SELECT 1 FROM security_audit WHERE actor=2").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM security_audit WHERE action='account.delete' AND actor IS NULL").fetchone())
            data=json.loads(db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            self.assertEqual(data["events"][0]["participants"],[dict(name="Otherchar",status=8,role="H")])
            self.assertNotIn("creatorUserId",data["events"][0])
            self.assertNotIn("creatorName",data["events"][0])
            self.assertEqual(data["events"][0]["raidLead"],"")
            self.assertEqual(data["events"][0]["revision"],2)
        copied=app.test_client()
        with copied.session_transaction(base_url=ORIGIN) as sess:sess["sid"]=other_sid
        self.assertEqual(copied.get("/dashboard",base_url=ORIGIN).status_code,403)
        self.assertEqual(copied.get("/personal-calendar/"+personal_token+".ics").status_code,404)
        self.assertEqual(copied.get("/my-calendar/"+calendar_token+".ics").status_code,404)
        self.assertEqual(copied.get(avatar_path).status_code,404)

    def test_privacy_protects_admin_and_guild_owner(self):
        self.login()
        self.c.get("/account",follow_redirects=True)
        with self.c.session_transaction() as sess:csrf=sess["csrf"]
        for admin in (1,0):
            with connect() as db:db.execute("UPDATE users SET admin=%s WHERE id=1",(admin,))
            self.assertEqual(self.c.post("/account/privacy/delete",data=dict(csrf=csrf,confirm="DELETE")).status_code,409)
        with connect() as db:self.assertIsNotNone(db.execute("SELECT 1 FROM users WHERE id=1").fetchone())

    def test_warcraft_logs_control_center(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.c.get("/")
        with self.c.session_transaction() as session: csrf=session["csrf"]
        path="/admin/warcraft-logs"
        data=dict(csrf=csrf,wcl_client="fixture-id",wcl_secret="fixture-value",wcl_report="A"*16,wcl_enabled="1")
        self.assertEqual(self.c.post(path,data=data).status_code,403)
        self.login()
        with self.c.session_transaction() as session: data["csrf"]=session["csrf"]
        self.assertEqual(self.c.post(path,data={**data,"csrf":"bad"}).status_code,400)
        with patch("warcraft_logs.Client.verify_forever",return_value=True) as verify:
            self.assertEqual(self.c.post(path,data=data).status_code,302)
            verify.assert_called_once_with("A"*16)
        page=self.c.get("/settings/admin/warcraft-logs").text
        self.assertIn("warcraft-logs",page)
        self.assertNotIn("fixture-value",page)
        with patch("warcraft_logs.Client.verify_forever",side_effect=__import__("warcraft_logs").WarcraftLogsError("graphql")):
            self.assertEqual(self.c.post(path,data={**data,"wcl_secret":"rotated"}).status_code,302)
        with connect() as db:
            self.assertEqual(__import__("warcraft_logs").config(db)["secret"],"fixture-value")
        with patch("warcraft_logs.post_json") as network:
            self.assertEqual(self.c.post(path,data={**data,"wcl_enabled":"","wcl_secret":""}).status_code,302)
            network.assert_not_called()
        with connect() as db:
            self.assertFalse(__import__("warcraft_logs").config(db)["enabled"])
            db.execute("DELETE FROM portal_config WHERE name='warcraft_logs'")

    def test_native_ah_admin_configuration_and_diagnostics(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
        path="/settings/admin/auctionhouse"
        self.assertEqual(self.c.get(path).status_code,403)
        self.login()
        response=self.c.get(path)
        self.assertEqual(response.status_code,200)
        self.assertIn("eu:2:111",response.text)
        self.assertIn("AH-Aktivierung bis zur technischen Abnahme gesperrt.",response.text)
        self.assertIn("Preflight (nur lesend)",response.text)
        self.assertNotIn('name="preflight_token"',response.text)
        with self.c.session_transaction() as session: token=session["csrf"]
        values=dict(csrf=token,revision="0",provider="openai",model="model",ai_key="fixture-ah-private-marker",
                    poll_minutes="15",ai_minutes="30",news_minutes="15",ai_daily_limit="120")
        self.assertEqual(self.c.post(path,data=dict(values,csrf="invalid")).status_code,400)
        self.assertEqual(self.c.post(path,data=dict(values,enabled="1",confirm_activation="auctionhouse",preflight_token="forged")).status_code,409)
        self.assertEqual(self.c.post(path,data=values).status_code,303)
        self.assertEqual(self.c.post(path,data=values).status_code,409)
        for endpoint in (path,"/settings/admin/diagnostics"):
            page=self.c.get(endpoint)
            self.assertEqual(page.status_code,200)
            self.assertNotIn("fixture-ah-private-marker",page.text)
            self.assertIn("eu:2:111",page.text)
        with connect() as db:
            db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(self.c.get(path).status_code,403)
        self.assertEqual(self.c.post(path,data=dict(values,revision="1")).status_code,403)
        self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)

    def test_ah_reviewed_basis_activation_and_disable_in_isolated_fixture(self):
        from auctionhouse import settings as ah
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO portal_config VALUES ('blizzard_settings',%s)",
                       (json.dumps(dict(client="fixture-id",secret="fixture-secret",origin=ORIGIN)),))
        self.login()
        path="/settings/admin/auctionhouse"
        with self.c.session_transaction() as state: csrf=state["csrf"]
        values=dict(csrf=csrf,revision="0",provider="none",model="",ai_key="",
                    poll_minutes="15",ai_minutes="30",news_minutes="15",ai_daily_limit="120")
        with patch.object(ah,"RUNTIME_READY",True),patch("portal.worker_mode",return_value="external"), \
             patch("auctionhouse.blizzard.Blizzard.get",side_effect=AssertionError("network")), \
             patch("auctionhouse.ai.json_request",side_effect=AssertionError("paid API")):
            response=self.c.get(path)
            self.assertEqual(response.status_code,200)
            review=re.search(r'name="preflight_token" value="([^"]+)"',response.text).group(1)
            self.assertNotIn("fixture-secret",response.text)
            with connect() as db:
                self.assertEqual(ah.load(db)["revision"],0)
                self.assertIsNone(db.execute("SELECT value FROM portal_config WHERE name=%s",(ah.RECEIPT,)).fetchone())
            form=dict(values,enabled="1",preflight_token=review,confirm_activation="auctionhouse")
            self.assertEqual(self.c.post(path,data=dict(form,csrf="invalid")).status_code,400)
            self.assertEqual(self.c.post(path,data=dict(form,preflight_token="forged")).status_code,409)
            self.assertEqual(self.c.post(path,data=dict(form,confirm_activation="")).status_code,409)
            self.assertEqual(self.c.post(path,data=dict(form,poll_minutes="30")).status_code,409)
            self.assertEqual(self.c.post(path,data=form).status_code,303)
            self.assertEqual(self.c.get("/ah").status_code,200)
            self.assertIn("AH aktiv",self.c.get(path).text)
            self.assertEqual(self.c.post(path,data=form).status_code,409)
            self.assertEqual(self.c.post(path,data=dict(values,revision="1")).status_code,303)
            self.assertEqual(self.c.get("/ah").status_code,404)
            with connect() as db:
                self.assertFalse(ah.load(db)["enabled"])
                self.assertIsNone(db.execute("SELECT value FROM portal_config WHERE name=%s",(ah.RECEIPT,)).fetchone())
        self.assertEqual(self.c.get("/ah").status_code,404)

    def test_native_ah_ui_and_market_scoped_history(self):
        from auctionhouse import settings as ah
        from psycopg.types.json import Jsonb
        from datetime import datetime, timezone, timedelta
        value=dict(ah.DEFAULT,revision=1,enabled=True,news_enabled=True,provider="openai",model="model",ai_key="fixture-ah-secret-marker")
        market="eu:2:111"
        now=datetime.now(timezone.utc)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO portal_config VALUES ('auctionhouse_settings',%s)",(json.dumps(value),))
            db.execute("INSERT INTO portal_config VALUES ('blizzard_settings',%s)",(json.dumps(dict(client="fixture-id",secret="fixture-secret",origin=ORIGIN)),))
            sid=db.execute("INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint) VALUES (%s,%s,%s,'fixture') RETURNING id",(market,now,now)).fetchone()[0]
            other=db.execute("INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint) VALUES ('eu:2:999',%s,%s,'other') RETURNING id",(now,now)).fetchone()[0]
            for snapshot,price in ((sid,10000),(other,999999)):
                db.execute("INSERT INTO ah_prices(snapshot_id,item_id,units,listings,minimum,market,maximum,cheap_units) VALUES (%s,13444,20,2,%s,%s,%s,1)",(snapshot,price,price,price))
            db.execute("INSERT INTO ah_news(source_key,revision,topic,title,url,published_at,observed_at,body) VALUES ('forum:1','r','forum:1','Fixture Bluepost','https://us.forums.blizzard.com/en/wow/t/1/1',%s,%s,'body')",(now,now))
            pred=Jsonb(dict(summary="Fixture AH prediction",items=[dict(item_id=13444,direction="up",percent=5,reason="fixture")],evidence="body",similar_events=0))
            event=db.execute("INSERT INTO ah_events(market,source_key,revision,topic,event_type,announced_at,prediction,provider,model) VALUES (%s,'forum:1','r','forum:1','raid',%s,%s,'openai','model') RETURNING id",(market,now,pred)).fetchone()[0]
            other_event=db.execute("INSERT INTO ah_events(market,source_key,revision,topic,event_type,announced_at,prediction,provider,model) VALUES ('eu:2:999','forum:1','r','forum:1','raid',%s,%s,'openai','model') RETURNING id",(now,pred)).fetchone()[0]
            db.execute("INSERT INTO ah_analyses(market,kind,target,snapshot_id,provider,model,payload) VALUES (%s,'market','all',%s,'openai','model',%s)",(market,sid,Jsonb(dict(summary="Fixture AI report",items=[]))))
        self.login()
        paths=("/ah","/ah/items","/ah/items/13444","/ah/news",f"/ah/events/{event}","/api/ah/items/13444/history")
        # No path or widget can bypass the production activation lock, even with a manipulated DB flag.
        for path in paths:self.assertEqual(self.c.get(path).status_code,404,path)
        self.assertNotIn('data-dashboard-widget="ah_prices"',self.c.get("/dashboard").text)
        with patch.object(ah,"RUNTIME_READY",True),patch("auctionhouse.ai.json_request",side_effect=AssertionError("paid API call")),patch("auctionhouse.blizzard.Blizzard.get",side_effect=AssertionError("Blizzard AH API call")):
            # A stored flag alone is insufficient even in a hypothetically unlocked build.
            self.assertEqual(self.c.get("/ah").status_code,404)
            with connect() as db:
                context,blocker=ah.activation_context(db)
                self.assertIsNone(blocker)
                # Synthetic feature-parity fixture, never a production activation.
                db.execute("INSERT INTO portal_config VALUES (%s,%s)",(ah.RECEIPT,ah.receipt(value,context)))
            guest=app.test_client()
            for path in paths:
                self.assertEqual(guest.get(path).status_code,404,path)
                result=self.c.get(path)
                self.assertEqual(result.status_code,200,path)
                self.assertNotIn("fixture-ah-secret-marker",result.text,path)
                self.assertIn("no-store",result.headers["Cache-Control"])
            dashboard=self.c.get("/dashboard").text
            for key in ("ah_prices","ah_intelligence","ah_report","ah_events","blueposts"):
                self.assertIn('data-dashboard-widget="'+key+'"',dashboard)
            self.assertIn("Fixture AI report",dashboard)
            html=self.c.get("/ah").text
            for label in ("Überwachte Items","Günstigste Angebote","Ausreißer-Signale","Marktereignisse (zuletzt)"):
                self.assertNotIn(label,html)
            self.assertIn("Schnäppchenradar",html)
            history=self.c.get("/api/ah/items/13444/history?days=7").json["points"]
            self.assertEqual(len(history),1)
            self.assertEqual(history[0]["market"],10000)
            self.assertEqual(self.c.get("/api/ah/items/13444/history?days=999").status_code,400)
            self.assertEqual(self.c.get("/api/ah/items/999999/history").status_code,404)
            self.assertEqual(self.c.get(f"/ah/events/{other_event}").status_code,404)
            with self.c.session_transaction() as session: token=session["csrf"]
            self.assertEqual(self.c.post("/ah/items/13444/analysis",data={}).status_code,400)
            for _ in range(2):
                self.assertEqual(self.c.post("/ah/items/13444/analysis",data=dict(csrf=token)).status_code,303)
            with connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM ah_item_jobs").fetchone()[0],1)
                db.execute("UPDATE ah_snapshots SET source_at=NULL WHERE id=%s",(sid,))
            self.assertIn("nicht verifiziert",self.c.get("/ah").text)
            self.assertEqual(self.c.post("/ah/items/13444/analysis",data=dict(csrf=token)).status_code,409)
            with connect() as db:
                db.execute("UPDATE ah_snapshots SET observed_at=%s,source_at=%s WHERE id=%s",(now-timedelta(hours=3),now-timedelta(hours=3),sid))
            self.assertIn("Marktdaten sind veraltet",self.c.get("/ah").text)
            self.assertEqual(self.c.post("/ah/items/13444/analysis",data=dict(csrf=token)).status_code,409)
            with connect() as db:
                db.execute("INSERT INTO users(id,username,password) VALUES (2,'newowner','unused')")
                db.execute("UPDATE users SET admin=0 WHERE id=1")
                db.execute("UPDATE guilds SET owner=2 WHERE id='g1'")
            for path in paths:self.assertEqual(self.c.get(path).status_code,404,path)
            self.assertNotIn('data-dashboard-widget="ah_prices"',self.c.get("/dashboard").text)
            self.assertEqual(self.c.post("/ah/items/13444/analysis",data=dict(csrf=token)).status_code,404)
            with connect() as db:
                key=db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','fixture-ah-viewer','viewer','AH test',0) RETURNING id").fetchone()[0]
                db.execute("INSERT INTO members VALUES ('g1',1,%s)",(key,))
            self.assertEqual(self.c.get("/ah").status_code,200)
            with connect() as db:
                db.execute("INSERT INTO disabled_modules VALUES ('g1','auctionhouse')")
            self.assertEqual(self.c.get("/ah").status_code,404)
            with connect() as db:
                db.execute("DELETE FROM disabled_modules WHERE guild_id='g1' AND module='auctionhouse'")
                db.execute("UPDATE guild_keys SET revoked=1 WHERE id=%s",(key,))
            self.assertEqual(self.c.get("/ah").status_code,404)

    def test_admin_sections_permissions_and_isolation(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES (\'site_guild\',\'g1\')")
        self.login()
        sections={"appearance":"logo","blizzard":"bnet_client","warcraft-logs":"wcl_client","discord":"client_id","landing":"landing_enabled","modules":"confirm"}
        for section in sections:
            path="/settings/admin/"+section
            page=self.c.get(path)
            self.assertEqual(page.status_code,200,path)
            self.assertIn("admin-setting",page.text)
            self.assertNotIn("<h1>Control Center</h1>",page.text)
            self.assertEqual(app.test_client().get(path).status_code,403)
            if section!="appearance": self.assertNotIn('name="logo"',page.text)
            if section!="warcraft-logs": self.assertNotIn('name="wcl_client"',page.text)
        self.assertEqual(self.c.get("/settings/admin/unknown").status_code,404)
        with connect() as db:
            db.execute("UPDATE users SET admin=0 WHERE id=1")
        for section in sections:
            self.assertEqual(self.c.get("/settings/admin/"+section).status_code,403)
        self.assertNotIn('href="/settings/admin/appearance"',self.c.get("/settings/account").text)

    def test_guild_settings_sections(self):
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        markers={"access":'name="kind"',"members":'name="slug"',"professions":'name="visible"',"discord":'id="discord"',"loot":'name="loot"',"events":"Einzelne Events"}
        for section,marker in markers.items():
            path="/settings/guild/"+section
            page=self.c.get(path)
            self.assertEqual(page.status_code,200,path)
            self.assertIn(marker,page.text)
            self.assertNotIn('name="timezone"',page.text)
            self.assertEqual(app.test_client().get(path).status_code,404)
        self.assertEqual(self.c.get("/settings/guild/unknown").status_code,404)
        general=self.c.get("/settings/guild").text
        self.assertIn('name="timezone"',general)
        self.assertNotIn('name="slug"',general)
        self.assertNotIn('name="kind"',general)
        with connect() as db:
            db.execute("UPDATE users SET admin=0 WHERE id=1")
            db.execute("INSERT INTO users(id,username,password) VALUES (2,'newowner','unused')")
            db.execute("UPDATE guilds SET owner=2 WHERE id='g1'")
        for section in markers:
            self.assertEqual(self.c.get("/settings/guild/"+section).status_code,404)

    def test_control_center(self):
        import io
        from PIL import Image
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.assertEqual(self.c.get("/admin",follow_redirects=True).status_code,403)
        self.login()
        page=self.c.get("/admin",follow_redirects=True)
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

    def test_discord_and_web_share_signup(self):
        from raid_signup import discord_respond
        from werkzeug.exceptions import HTTPException
        self.addCleanup(self.clear_setup_config)
        self.login()
        server="123456789012345678";channel="223456789012345678";message="323456789012345678";did="423456789012345678"
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            db.execute("INSERT INTO bnet_main VALUES ('g1',1,'main')")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',100,'main','Main',%s)",(int(time.time()),))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',100,'SHAMAN')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','main',1,'eu',100)")
            db.execute("INSERT INTO discord_config(guild_id,server_id,raid_channel,enabled) VALUES ('g1',%s,%s,1)",(server,channel))
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-leader',%s,'example',0)",(did,))
        page=self.c.get("/guild/g1",follow_redirects=True)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00",capacity="1")).status_code,302)
        event=self.c.get("/api/v1/guilds/g1/events").json["events"][0];eid=event["id"]
        with connect() as db:db.execute("INSERT INTO discord_raid_posts VALUES (%s,%s,%s,%s,%s,%s)",("g1",eid,server,channel,message,"1:fixture"))
        self.assertEqual(discord_respond(connect,server,channel,message,did,"6",class_token="SHAMAN",spec="shaman_restoration"),"6")
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,spec FROM event_signups").fetchone()),("H","shaman_restoration"))
        with self.assertRaises(HTTPException):discord_respond(connect,server,channel,message,did,"6","D",class_token="MAGE")
        self.assertIn("Main · Angemeldet",self.c.get("/guild/g1",follow_redirects=True).text)
        other="623456789012345678"
        with connect() as db:
            db.execute("INSERT INTO users VALUES (2,'second','',1)")
            db.execute("INSERT INTO bnet_identity VALUES ('second-subject',2)")
            db.execute("INSERT INTO character_claims VALUES ('g1','second',2,'Second')")
            db.execute("INSERT INTO discord_account_links VALUES ('second-subject',%s,'second',0)",(other,))
        self.assertEqual(discord_respond(connect,server,channel,message,other,"6","T"),"5")
        self.assertEqual(discord_respond(connect,server,channel,message,other,"remove"),"remove")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(csrf=csrf,event=eid,character="main",role="T",status="8",revision="1")).status_code,302)
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,status FROM event_signups").fetchone()),("T",8))
        # A stale Discord post or direct web POST cannot mutate frozen signups.
        from raid_signup import discord_choices
        with connect() as db:
            frozen = [tuple(row) for row in db.execute("SELECT * FROM event_signups")]
            db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(csrf=csrf,event=eid,character="main",role="T",status="6",revision="1")).status_code,404)
        for action in (lambda: discord_choices(connect,server,channel,message,did),
                       lambda: discord_respond(connect,server,channel,message,did,"remove")):
            with self.assertRaises(HTTPException):action()
        with connect() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM event_signups")],frozen)
            db.execute("DELETE FROM disabled_modules WHERE guild_id='g1' AND module='signups'")
            db.execute("INSERT INTO disabled_modules VALUES ('g1','discord')")
        with self.assertRaises(HTTPException):discord_respond(connect,server,channel,message,did,"remove")
        with connect() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM event_signups")],frozen)
            db.execute("DELETE FROM disabled_modules WHERE guild_id='g1' AND module='discord'")
        self.assertEqual(discord_respond(connect,server,channel,message,did,"remove"),"remove")
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],0)
        with self.assertRaises(HTTPException):discord_respond(connect,server,channel,message,"523456789012345678","6","T")
        with self.assertRaises(HTTPException):discord_respond(connect,server,channel,message,did,"6","T",revision="2")

    def test_raid_series_role_cap_and_manager_adjustment(self):
        self.addCleanup(self.clear_setup_config)
        self.login()
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
        page=self.c.get("/guild/g1",follow_redirects=True)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        path="/guild/events/edit"
        data=dict(csrf=csrf,action="save",title="Weekly raid",event_type="raid",start="2099-12-11T20:00",repeat_count="3",repeat_days="7",limit_T="1",reminder_minutes="30")
        self.assertEqual(self.c.post(path,data=data).status_code,302)
        with connect() as db:
            events=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"]
            self.assertEqual([e["startTime"][:10] for e in events],["2099-12-11","2099-12-18","2099-12-25"])
            self.assertTrue(all(e["roleLimits"]["T"]==1 and e["reminderMinutes"]==30 for e in events))
            eid=events[0]["id"]
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(csrf=csrf,event=eid,character="main",role="T",status="6",revision="1")).status_code,302)
        self.assertEqual(self.c.post(path,data=dict(csrf=csrf,action="roster",id=eid,revision="1",participant="1",role="H",status="3")).status_code,302)
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,status FROM event_signups").fetchone()),("H",3))
        self.assertEqual(self.c.post(path,data=dict(csrf=csrf,action="roster",id=eid,revision="1",participant="1",role="H",status="remove")).status_code,302)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],0)

    def test_raid_specialization_and_raidlead(self):
        self.addCleanup(self.clear_setup_config)
        self.login()
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',100,'main','Main',%s)",(int(time.time()),))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',100,'DRUID')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','main',1,'eu',100)")
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1",follow_redirects=True).text).group(1)
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",raid_lead="Main",event_type="raid",start="2099-12-11T20:00",limit_R="5")).status_code,302)
        event=self.c.get("/api/v1/guilds/g1/events").json["events"][0]
        self.assertEqual(event["raidLead"],"Main")
        args=dict(csrf=csrf,event=event["id"],character="main",spec="druid_balance",status="6",revision="1")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=args).status_code,302)
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,spec FROM event_signups").fetchone()),("R","druid_balance"))
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,spec="mage_fire")).status_code,400)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,role="T")).status_code,400)
        self.assertIn("Gleichgewicht (Eule)",self.c.get("/guild/g1",follow_redirects=True).text)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,spec="druid_feral_t")).status_code,302)
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,spec FROM event_signups").fetchone()),("T","druid_feral_t"))
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,spec="druid_feral_m")).status_code,302)
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,spec FROM event_signups").fetchone()),("M","druid_feral_m"))
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,spec="")).status_code,409)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,spec="druid_feral")).status_code,400)
        change=dict(args,action="spec",expected_spec="druid_feral_m",expected_status="6",spec="druid_restoration")
        change.pop("status",None)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=change).status_code,302)
        with connect() as db:self.assertEqual(tuple(db.execute("SELECT role,spec,status FROM event_signups").fetchone()),("H","druid_restoration",6))
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=change).status_code,409)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(change,expected_spec="druid_restoration",spec="mage_fire")).status_code,400)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,status="remove")).status_code,302)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=change).status_code,409)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],0)

    def test_raidlead_defaults_to_creator_and_preserves_override(self):
        self.addCleanup(self.clear_setup_config)
        self.login()
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            db.execute("INSERT INTO bnet_main VALUES ('g1',1,'main')")
        path="/guild/events/edit"
        page=self.c.get(path)
        self.assertIn('name="raid_lead" maxlength="100" value="Main"',page.text)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00")
        self.assertEqual(self.c.post(path,data=data).status_code,302)
        with connect() as db:event=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]
        self.assertEqual(event["raidLead"],"Main")
        self.assertEqual(event["creatorName"],"Main")
        self.assertEqual(self.c.post(path,data=dict(data,id=event["id"],revision=1,raid_lead="Other")).status_code,302)
        self.assertIn('value="Other"',self.c.get(path+"?id="+event["id"]).text)
        self.assertEqual(self.c.post(path,data=dict(data,id=event["id"],revision=2,raid_lead="")).status_code,302)
        with connect() as db:event=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]
        self.assertEqual(event["raidLead"],"Main")
        board=self.c.get("/guild/g1",follow_redirects=True).text
        self.assertIn("web-raid-roles",board)
        self.assertIn("data-role=\"T\"",board)
        self.assertIn("data-countdown=",board)

    def test_event_signup(self):
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            execute_many(db, "INSERT INTO character_claims VALUES ('g1',%s,1,%s)",[("main","Main"),("alt","Alt")])
        self.login()
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1",follow_redirects=True).text).group(1)
        self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00"))
        def event():
            return app.test_client().get("/api/v1/guilds/g1/events").json["events"][0]
        eid=event()["id"]
        self.assertIn('name="revision" value="1"',self.c.get("/guild/g1",follow_redirects=True).text)
        def reply(**changes):
            data=dict(csrf=csrf,event=eid,character="main",role="H",status="6",revision="1")
            return self.c.post("/guild/g1/events/respond",data={**data,**changes}).status_code
        self.assertEqual(reply(csrf="bad"),400)
        self.assertEqual(reply(character="unclaimed"),403)
        with connect() as db:
            db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
        self.assertEqual(reply(),404)
        self.assertNotIn("/events/respond",self.c.get("/guild/g1",follow_redirects=True).text)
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
        self.assertIn("Main · Angemeldet",self.c.get("/guild/g1",follow_redirects=True).text)
        with connect() as db:
            db.execute("UPDATE guilds SET owner=NULL WHERE id='g1'")
            db.execute("UPDATE users SET admin=0 WHERE id=1")
            db.execute("INSERT INTO raid_role_visibility VALUES ('g1',1)")
        self.assertEqual(reply(),403)
        with connect() as db:
            key=db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','test','viewer','test',0) RETURNING id").fetchone()[0]
            db.execute("INSERT INTO members VALUES ('g1',1,%s)",(key,))
        self.assertEqual(reply(character="alt",role="T",status="8"),302)
        self.assertEqual(event()["participants"],[dict(name="Alt",role="T",status=8)])
        self.assertEqual(event()["signedCount"],0)
        self.assertEqual(reply(status="2"),302)
        self.assertEqual(reply(status="remove"),302)
        self.assertEqual(event()["participants"],[])
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1',%s)",(eid,))
        self.assertEqual(reply(),404)
        with connect() as db:
            db.execute("UPDATE guild_keys SET revoked=1 WHERE id=%s",(key,))
        self.assertEqual(reply(),403)

    def test_native_calendar_crud(self):
        self.addCleanup(self.clear_setup_config)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        path="/guild/events/edit"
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
        self.assertIn("Updated raid",self.c.get("/guild/g1",follow_redirects=True).text)
        self.assertEqual(self.c.post("/guild/g1/event-visibility",data=dict(csrf=csrf,event_id=event["id"],hidden="1")).status_code,302)
        self.assertNotIn("Updated raid",app.test_client().get("/guild/g1/calendar.ics").text)
        delete=dict(csrf=csrf,action="delete",id=event["id"],revision="2")
        self.assertEqual(self.c.post(path,data=delete).status_code,400)
        self.assertEqual(self.c.post(path,data={**delete,"confirm":"1"}).status_code,302)
        self.assertEqual(self.c.get("/api/v1/guilds/g1/events").json["events"],[])
        with connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM hidden_events WHERE event_id=%s",(event["id"],)).fetchone())
        self.assertEqual(self.upload().status_code,410)

    def clear_setup_config(self):
        with connect() as db:
            db.execute("DELETE FROM portal_config WHERE name IN ('site_guild','setup_token','site_logo','site_preferences')")
            db.execute("DELETE FROM site_binary_config")

    def upload(self,key="upload-key",payload=None):
        return self.c.post("/api/v1/sync/calendar",json=payload or self.payload,headers={"Authorization":"Bearer "+key})
    def seed_events(self,payload=None):
        data = payload or self.payload
        with connect() as db:
            realm = db.execute("SELECT realm FROM guilds WHERE id='g1'").fetchone()[0]
            db.execute("INSERT INTO snapshots VALUES (%s,%s,%s,%s) ON CONFLICT(realm,guild) DO UPDATE SET exported=excluded.exported,payload=excluded.payload",(realm,data["guild"],data["exportedAt"],json.dumps(data)))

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

    def test_retired_uploads_and_public_redaction(self):
        for path in ("/api/v1/sync/calendar","/api/v1/sync/ginvite","/api/v1/sync/status"):
            self.assertEqual(self.c.post(path,json=self.payload).status_code,410)
        self.seed_events()
        self.assertEqual(self.c.get("/api/v1/guilds/g2/events").status_code,404)
        self.assertEqual(self.c.get("/guild/g2/calendar.ics").status_code,404)
        self.assertIn("Testmage",self.c.get("/guild/g1",follow_redirects=True).get_data(as_text=True))
        self.assertIn("Test raid",self.c.get("/guild/g1/calendar.ics").get_data(as_text=True))
        with connect() as db: db.execute("UPDATE guilds SET names=0 WHERE id='g1'")
        self.assertNotIn("Testmage",self.c.get("/api/v1/guilds/g1/events").get_data(as_text=True))
        with connect() as db: db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
        self.assertNotIn("Test raid",self.c.get("/guild/g1/calendar.ics").get_data(as_text=True))
    def test_login_settings_and_csrf(self):
        self.assertEqual(self.c.get("/guild/g1/settings",follow_redirects=True).status_code,404)
        self.login()
        self.assertEqual(self.c.get("/dashboard").status_code,200)
        self.assertEqual(self.c.get("/account",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.get("/guild/g1/settings",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.post("/guild/g1/keys",data={"kind":"upload"}).status_code,400)
    def test_raid_and_loot_reports_new_epic_equipment_with_visibility(self):
        from armory_v2 import record_equipment
        realm = "Forever:EU:PvE:Alliance"
        now = int(time.time())
        roster = [dict(id=101,name="Test Mage",slug="test-mage",classToken="MAGE")]
        baseline = dict(id=11,name="Alter Ring",quality=4,slot="Ring 1",slotType="FINGER_1")
        epic = dict(id=12,name="Neuer epischer Ring",quality=4,slot="Ring 1",slotType="FINGER_1")
        legendary = dict(id=14,name="Legendärer Ring",quality=5,slot="Ring 1",slotType="FINGER_1")
        rare = dict(id=13,name="Seltener Stab",quality=3,slot="Waffe",slotType="MAIN_HAND")
        with connect() as db:
            db.execute("UPDATE guilds SET realm=%s WHERE id='g1'",(realm,))
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(now,json.dumps(roster)))
            record_equipment(db,"eu","test-mage",now-50,[baseline])
            record_equipment(db,"eu","test-mage",now-40,[epic,dict(baseline,slot="Ring 2",slotType="FINGER_2"),rare])
            record_equipment(db,"eu","test-mage",now-30,[legendary])
            record_equipment(db,"eu","test-mage",now-20,[epic])
            record_equipment(db,"eu","other-guild",now-50,[baseline])
            record_equipment(db,"eu","other-guild",now-30,[dict(legendary,name="Private Fund")])
        path = "/guild/g1/modules/loot"
        self.assertEqual(self.c.get(path).status_code,404)
        self.login()
        html = self.c.get(path).text
        self.assertIn("Zuvor ausgerüstet · Alter Ring",html)
        # Unknown new Forever items must use the signed media endpoint rather
        # than permanently rendering the legacy icon catalog's question mark.
        match=re.search(r'data-wow-item="12"[^>]*>\s*<img[^>]+src="(/assets/armory/eu/item/12/[a-f0-9]{64})"',html)
        self.assertIsNotNone(match)
        url=match.group(1)
        with patch("armory_ui.static_data",return_value=None) as media:
            response=self.c.get(url)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.mimetype,"image/svg+xml")
            self.assertEqual(media.call_args.args[3],"/data/wow/media/item/12")
        with patch("armory_ui.static_data",return_value={"url":"https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg"}),patch("armory_ui.serve_candidates",return_value="fixture-media") as serve:
            self.assertEqual(self.c.get(url).text,"fixture-media")
            self.assertEqual(serve.call_args.args[1][0],"https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg")
        self.assertEqual(self.c.get(url[:-1]+("0" if url[-1]!="0" else "1")).status_code,404)
        self.assertIn("Legendärer Ring",html)
        self.assertEqual(html.count("Armory · Ausrüstungswechsel"),2)
        self.assertNotIn("Seltener Stab",html)
        self.assertNotIn("Private Fund",html)
        with connect() as db:
            db.execute("INSERT INTO guild_view_visibility VALUES ('g1','loot',1)")
            db.execute("INSERT INTO armory_visibility VALUES ('g1','[]')")
        guest = app.test_client()
        self.assertNotIn("Legendärer Ring",guest.get(path).text)
        self.assertIn("Legendärer Ring",self.c.get(path).text)

    def test_my_characters_main_selector_uses_battlenet_membership(self):
        self.login()
        now = int(time.time())
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            player = dict(id=101,name="Test Mage",slug="test-mage",classToken="MAGE")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(now,json.dumps([player])))
            execute_many(db, "INSERT INTO bnet_characters VALUES (1,'eu',%s,%s,%s,%s)",[
                (101,"test-mage","Test Mage",now),(102,"other-mage","Other Mage",now)])
            db.execute("INSERT INTO character_claims VALUES ('g1','test mage',1,'Test Mage')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','test mage',1,'eu',101)")
            db.execute("INSERT INTO bnet_main VALUES ('g1',1,'test mage')")
            data=dict(professions=[dict(id=171,name="Alchemy",skill=266,maximum=300),
                dict(id=185,name="Cooking",skill=250,maximum=275),
                dict(id=356,name="Fishing",skill=2,maximum=None)])
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','professions',%s,%s)",(now,json.dumps(data)))
        page = self.c.get("/my-characters",follow_redirects=True)
        self.assertIn('class="is-main ',page.text)
        self.assertIn('classicon_mage',page.text)
        self.assertRegex(page.text,r'name="unavailable-main"[^>]+disabled')
        self.assertIn("Nicht in der Gilde",page.text)
        self.assertNotIn("beanspruchen",page.text)
        dashboard=self.c.get("/dashboard").text
        self.assertIn('data-dashboard-widget="characters"',dashboard)
        self.assertIn('dashboard-main',dashboard)
        self.assertIn("Test Mage",dashboard)
        self.assertIn("classicon_mage",dashboard)
        self.assertNotIn("Other Mage",dashboard)
        self.assertIn('data-dashboard-professions',dashboard)
        self.assertIn('data-profession-id="171"',dashboard)
        self.assertIn('max="275" value="250"',dashboard)
        self.assertIn('Alchimie',dashboard)
        self.assertIn('2/–',dashboard)
        self.assertIn('alt="Angeln"',dashboard)
        self.assertIn('title="Angeln"',dashboard)
        with connect() as db:
            db.execute("INSERT INTO user_languages VALUES (1,'en','en') ON CONFLICT(user_id) DO UPDATE SET ui_language='en',wow_language='en'")
        localized=self.c.get("/dashboard").text
        self.assertIn('Primary professions',localized)
        self.assertIn('Alchemy',localized)
        self.assertIn('Secondary professions',localized)
        self.assertIn('Cooking',localized)
        with connect() as db:db.execute("UPDATE bnet_characters SET verified=0 WHERE user_id=1")
        self.assertNotIn("Test Mage",self.c.get("/dashboard").text)

    def test_guild_recipe_pagination_bounds_large_crafter_lists(self):
        self.addCleanup(self.clear_setup_config)
        self.login()
        now=int(time.time())
        realm="Forever:EU:PvE:Alliance"
        suffixes=[chr(97+i//26)+chr(97+i%26) for i in range(100)]
        roster=[dict(id=1000+i,name="Fixture Crafter "+suffix.title(),slug="fixture-crafter-"+suffix,classToken="MAGE",level=60) for i,suffix in enumerate(suffixes)]
        cache=dict(professions=[dict(id=171,name="Alchemie",skill=300,maximum=300,recipes=["Fixture Recipe %03d"%i for i in range(35)])])
        with connect() as db:
            db.execute("UPDATE guilds SET realm=%s WHERE id='g1'",(realm,))
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,%s,%s)",(now,now,json.dumps(roster)))
            execute_many(db,"INSERT INTO armory_sections VALUES ('eu',%s,'professions',%s,%s)",
                         [(p["slug"],now,json.dumps(cache)) for p in roster])
        path="/guild/recipes"
        query=dict(profession="171",q="Fixture Recipe")
        for page,count in ((1,15),(2,15),(3,5),(999,5),(-1,15)):
            params=dict(query,page=page)
            full=self.c.get(path,query_string=params)
            self.assertEqual(full.status_code,200)
            self.assertLess(len(full.data),2*1024*1024)
            self.assertEqual(full.text.count('class="module-row profession-recipe"'),count)
            fragment=self.c.get(path,query_string=dict(params,recipe_results="1"))
            self.assertEqual(fragment.status_code,200)
            self.assertIn(fragment.text.strip(),full.text)
            self.assertIn("Fixture Crafter Dv",fragment.text)
        first=self.c.get(path,query_string=query).text
        second=self.c.get(path,query_string=dict(query,page=2)).text
        self.assertIn('data-recipe-page="next"',first)
        self.assertIn('data-recipe-page="previous"',second)
        self.assertIn("Fixture Recipe 000",first)
        self.assertNotIn("Fixture Recipe 000",second)
        self.assertIn("Fixture Recipe 015",second)
        self.assertIn("Fixture Recipe 034",self.c.get(path,query_string=dict(q="Fixture Recipe 034")).text)
        self.assertEqual(app.test_client().get(path,query_string=dict(page=2,recipe_results="1")).status_code,404)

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
            db.execute("UPDATE guilds SET realm=%s WHERE id='g1'",(realm,))
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,%s,%s)",(now,now,json.dumps(roster)))
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','professions',%s,%s)",(now,json.dumps(cache)))
        path = "/guild/recipes"
        result = self.c.get(path,query_string=dict(profession="171")).text
        self.assertIn("Berufsdaten von 1 / 2",result)
        self.assertIn("Arkanitbarren",result)
        self.assertIn('class="prof-link profession-heading"',result)
        self.assertIn("data-recipe-search",result)
        self.assertIn("300/300",result)
        self.assertNotIn("Arkanitbarren",self.c.get(path,query_string=dict(profession="164")).text.split("Berufe der Gilde")[0])
        query=dict(q="arkanit test",profession="171",character="Test")
        full=self.c.get(path,query_string=query)
        with patch("battlenet.refresh_roster",side_effect=AssertionError("Live filter refreshed the roster")):
            fragment=self.c.get(path,query_string=dict(query,recipe_results="1"))
        self.assertEqual(fragment.status_code,200)
        self.assertEqual(fragment.headers["Cache-Control"],"private, no-store")
        self.assertIn('data-recipe-results',fragment.text)
        self.assertIn("Arkanitbarren",fragment.text)
        self.assertIn("Test Mage",fragment.text)
        self.assertNotIn("<!doctype html>",fragment.text)
        self.assertIn(fragment.text.strip(),full.text)
        anon=app.test_client()
        self.assertEqual(anon.get(path).status_code,404)
        self.assertEqual(anon.get(path,query_string=dict(recipe_results="1")).status_code,404)
        self.assertEqual(lookup(dict(guild_id="g1",realm=realm),"Arkanitbarren")[0]["crafters"][0]["name"],"Test Mage")

    def test_external_worker_roster_reads_do_not_refresh_upstream(self):
        self.addCleanup(self.clear_setup_config)
        self.login()
        now=int(time.time())
        realm="Forever:EU:PvE:Alliance"
        roster=[dict(id=101,name="Test Mage",slug="test-mage",classToken="MAGE",level=60)]
        cache=dict(professions=[dict(id=171,name="Alchemie",skill=300,maximum=300,recipes=["Arkanitbarren"])])
        with connect() as db:
            db.execute("UPDATE guilds SET realm=%s WHERE id='g1'",(realm,))
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(now-7*3600,json.dumps(roster)))
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','professions',%s,%s)",(now,json.dumps(cache)))
        with patch("portal.worker_mode",return_value="external"), patch("battlenet.refresh_roster",side_effect=AssertionError("Page attempted upstream roster refresh")):
            for path,expected in (("/guild/overview","Guild A"),("/guild/roster","Test Mage"),("/guild/recipes","Arkanitbarren")):
                page=self.c.get(path)
                self.assertEqual(page.status_code,200,path)
                self.assertIn(expected,page.text,path)
        with patch("portal.worker_mode",return_value="embedded"), patch("battlenet.refresh_roster",return_value="fresh") as refresh:
            self.assertEqual(self.c.get("/guild/roster").status_code,200)
            refresh.assert_called()

    def test_recipe_product_metadata_and_language(self):
        from recipe_assets import parse_catalog, load_resolver
        from armory_v2 import clean
        self.login()
        self.addCleanup(self.clear_setup_config)
        now=int(time.time())
        realm="Forever:EU:PvE:Alliance"
        roster=[dict(id=101,name="Test Mage",slug="test-mage",classToken="MAGE",level=60)]
        raw=dict(primaries=[dict(profession=dict(id=171,name="Alchemy"),skill_points=300,
                 max_skill_points=300,known_recipes=[dict(id=12345,name="Transmute: Arcanite")])],secondaries=[])
        cache=clean("professions",raw,"test-mage","eu")
        self.assertEqual(cache["professions"][0]["recipe_ids"],{"Transmute: Arcanite":12345})
        with connect() as db:
            db.execute("UPDATE guilds SET realm=%s WHERE id='g1'",(realm,))
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,%s,%s)",(now,now,json.dumps(roster)))
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','professions',%s,%s)",(now,json.dumps(cache)))
            execute_many(db, "INSERT INTO recipe_game_catalog VALUES (%s,%s,%s,%s,%s,%s)",parse_catalog({"recipes":[
                dict(recipe=12345,spell=17187,product=12360,profession="alchemy",name="Transmutieren: Arkanit",name_en="Transmute: Arcanite")]}))
            db.execute("INSERT INTO item_catalog VALUES (12360,'Arkanitbarren','Arcanite Bar','inv_misc_stonetablet_05',2)")
        page=self.c.get("/guild/g1/recipes",follow_redirects=True).text
        self.assertIn("Arkanitbarren",page)
        self.assertIn('data-wow-item="12360"',page)
        self.assertIn('data-wow-quality="2"',page)
        self.assertIn("inv_misc_stonetablet_05",page)
        self.assertIn("Alchimie",page)
        self.assertIn("Arkanitbarren",self.c.get("/guild/g1/recipes?q=Arcanite",follow_redirects=True).text)
        with self.c.session_transaction() as session:csrf=session["csrf"]
        self.assertEqual(self.c.post("/account/language",data=dict(csrf=csrf,field="wow_language",value="en")).status_code,303)
        page=self.c.get("/guild/g1/recipes?q=Arkanitbarren",follow_redirects=True).text
        self.assertIn("Arcanite Bar",page)
        self.assertIn('data-wow-item="12360"',page)
        self.assertIn("Alchemy",page)
        self.assertIn('lang="de" data-wow-language="en"',page)
        resolver=load_resolver(connect,"de")
        self.assertEqual(resolver.resolve({"id":171,"name":"Alchemy"},"Transmute: Arcanite")["itemId"],12360)
        self.assertEqual(resolver.resolve({"id":171,"name":"Alchemy"},"Transmute: Arcanite",99999)["itemId"],0)

    def test_mobile_markup(self):
        self.seed_events()
        page=self.c.get("/guild/g1/month?month=2099-12",follow_redirects=True).get_data(as_text=True)
        self.assertIn('class="month-agenda"',page)
        self.assertIn('class="mobile-guild-nav"',page)
        self.assertIn("Test raid",page)
        self.login()
        html=self.c.get("/dashboard").get_data(as_text=True)
        for name in ("region","ruleset","faction"):self.assertIn('name="'+name+'"',html)
    def test_personal_feed(self):
        self.seed_events()
        self.login()
        self.c.get("/guild/g1",follow_redirects=True)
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
        from discord_support import discord_event_user,account_link
        server="123456789012345678";discord_id="223456789012345678"
        with connect() as db:
            db.execute("INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',%s,1)",(server,))
            db.execute("INSERT INTO portal_config VALUES ('discord_oauth',%s)",(json.dumps(dict(client=server,secret="fixture",token="fixture",enabled=True,membership=True)),))
        with self.c.session_transaction(base_url=ORIGIN) as s:s["sid"]=fixture_session()
        self.assertIn("Mit Discord verbinden",self.c.get("/account",follow_redirects=True,base_url=ORIGIN).text)
        with self.c.session_transaction(base_url=ORIGIN) as s:csrf=s["csrf"]
        start=self.c.post("/account/discord/link",data=dict(csrf=csrf),base_url=ORIGIN)
        self.assertEqual(start.status_code,200)
        target=unescape(re.search(r'id="discord-continue" href="([^"]+)"',start.text).group(1))
        args=parse_qs(urlsplit(target).query)
        self.assertEqual(args["code_challenge_method"],["S256"])
        state=args["state"][0]
        self.assertEqual(self.c.get("/auth/discord/callback?state="+"x"*43+"&code=test",base_url=ORIGIN).status_code,400)
        def response(path,authorization="",data=None):
            if path=="/oauth2/token":
                self.assertIn("code_verifier",data)
                return {"access_token":"fake"}
            if path=="/users/@me":return {"id":discord_id,"username":"example"}
            if path=="/users/@me/guilds/"+server+"/member":return {}
            if path=="/oauth2/token/revoke":return {}
            raise AssertionError(path)
        with patch("discord_oauth.api",side_effect=response):
            callback=self.c.get("/auth/discord/callback?"+urlencode(dict(state=state,code="test")),base_url=ORIGIN)
            self.assertEqual(callback.status_code,302)
            self.assertEqual(self.c.get("/auth/discord/callback?"+urlencode(dict(state=state,code="test")),base_url=ORIGIN).status_code,400)
        self.assertIn(discord_id,self.c.get("/account",follow_redirects=True,base_url=ORIGIN).text)
        with connect() as db:
            self.assertEqual(account_link(db,1)["discord_id"],discord_id)
            self.assertEqual(discord_event_user(db,server,discord_id,"g1"),1)
            self.assertIsNone(discord_event_user(db,server,discord_id,"g2"))
        self.assertEqual(self.c.post("/account/discord/unlink",data=dict(csrf=csrf),base_url=ORIGIN).status_code,302)
        with connect() as db:self.assertIsNone(account_link(db,1))

    def test_discord_link_expiry_conflict_and_recovery(self):
        from discord_support import issue_link_code,redeem_link,account_link,discord_event_user
        server="123456789012345678";first="223456789012345678";second="323456789012345678"
        self.login()
        with connect() as db:
            db.execute("INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',%s,1)",(server,))
            db.execute("INSERT INTO users VALUES (2,'second','',0)")
            db.execute("INSERT INTO bnet_identity VALUES ('second-subject',2)")
        _,expired=issue_link_code(connect,server,first,"first")
        with connect() as db:
            db.execute("UPDATE discord_link_codes SET expires=0")
            self.assertEqual(redeem_link(db,1,expired),"invalid")
        _,code=issue_link_code(connect,server,first,"first")
        with connect() as db:
            begin_raid_write(db)
            self.assertEqual(redeem_link(db,2,code),"unavailable")
            self.assertEqual(redeem_link(db,1,code),"linked")
        _,code2=issue_link_code(connect,server,second,"second")
        with connect() as db:
            begin_raid_write(db)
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
        self.assertNotIn("Passkey",self.c.get("/account",follow_redirects=True).text)
        for path in ("/mfa","/login/passkey/start","/account/totp/start"):
            self.assertEqual(self.c.get(path).status_code,404)
            self.assertEqual(self.security_post(path).status_code,404)
        with connect() as db:
            for table in ("passkeys","passkey_challenges","totp_enrollment","admin_mfa"):
                self.assertFalse(table_exists(db, table))

    def test_oauth_registration_closed_and_existing_login(self):
        import json
        with connect() as db:
            db.execute("INSERT INTO bnet_identity VALUES ('fixture-leader',1)")
            db.execute("INSERT INTO portal_config VALUES ('site_preferences',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps(dict(registration="closed")),))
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
        self.assert_recovery_denied(token)

    def assert_recovery_denied(self, token):
        client=app.test_client()
        page=client.get("/recover",base_url=ORIGIN)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        self.assertEqual(client.post("/recover",data=dict(csrf=csrf,token=token),base_url=ORIGIN).status_code,403)

    def test_recovery_preserves_explicit_guild_role(self):
        from bnet_auth import create_recovery_token
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (2,'helper','unused',0)")
            key=db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','recovery-member-key','viewer','helper',0) RETURNING id").fetchone()[0]
            db.execute("INSERT INTO members VALUES ('g1',2,%s)",(key,))
        self.login()
        page=self.c.get("/settings/roles")
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        self.assertEqual(self.c.post("/settings/roles/2",data=dict(csrf=csrf,role="raid_leader",previous="member")).status_code,302)
        token=create_recovery_token(connect,"helper")
        self.oauth(app.test_client(),path="/recover",subject="recovered-helper",data=dict(token=token),profile_error=True)
        with connect() as db:
            self.assertEqual(db.execute("SELECT role FROM guild_roles WHERE guild_id='g1' AND user_id=2").fetchone()[0],"raid_leader")
            self.assertEqual(db.execute("SELECT admin FROM users WHERE id=2").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT user_id FROM bnet_identity WHERE subject='recovered-helper'").fetchone()[0],2)

    def test_recovery_expired_token(self):
        from bnet_auth import create_recovery_token
        token=create_recovery_token(connect,"leader")
        with connect() as db:
            db.execute("UPDATE bnet_recovery SET expires=%s",(int(time.time())-1,))
        self.assert_recovery_denied(token)

    def test_recovery_rejects_existing_foreign_identity(self):
        from bnet_auth import create_recovery_token
        self.login()
        with connect() as db:
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (2,'other','unused',0)")
            db.execute("INSERT INTO bnet_identity VALUES ('foreign',2)")
        token=create_recovery_token(connect,"leader")
        self.oauth(app.test_client(),path="/recover",subject="foreign",data=dict(token=token),expected=403)
        with connect() as db:
            self.assertEqual(db.execute("SELECT user_id FROM bnet_identity WHERE subject='foreign'").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT user_id FROM bnet_identity WHERE subject='fixture-leader'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_recovery").fetchone()[0],1)
        self.assertEqual(self.c.get("/dashboard").status_code,200)

    def test_recovery_parallel_callbacks_and_access_revocation(self):
        from bnet_auth import create_recovery_token
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.login()
        with connect() as db:
            db.execute("INSERT INTO bnet_access VALUES ('g1',1,%s,1)",(int(time.time())+3600,))
            db.execute("INSERT INTO bnet_claims VALUES ('g1','main',1,'eu',100)")
        token=create_recovery_token(connect,"leader")
        clients=[app.test_client(),app.test_client()]
        callbacks=[]
        barrier=Barrier(2,timeout=20)
        def identity(access):
            barrier.wait()
            return ("recovered-"+access,"Fixture#1234")
        with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=ORIGIN),patch("bnet_auth.exchange",side_effect=lambda code,*args:code),patch("bnet_auth.identity",side_effect=identity),patch("bnet_auth.account_characters",side_effect=OSError()),patch("bnet_portal.credentials",return_value="app-token"):
            for i,client in enumerate(clients):
                page=client.get("/recover",base_url=ORIGIN)
                csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
                start=client.post("/recover",data=dict(csrf=csrf,token=token),base_url=ORIGIN)
                self.assertEqual(start.status_code,200)
                target=unescape(re.search(r'id="bnet-continue" href="([^"]+)"',start.text).group(1))
                state=parse_qs(urlsplit(target).query)["state"][0]
                callbacks.append("/account/battlenet/callback?"+urlencode(dict(state=state,code=str(i))))
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda i:clients[i].get(callbacks[i],base_url=ORIGIN).status_code,range(2)))
        self.assertEqual(sorted(results),[302,403])
        winner=results.index(302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT subject FROM bnet_identity WHERE user_id=1").fetchone()[0],"recovered-"+str(winner))
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_recovery").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_access WHERE user_id=1").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_claims WHERE user_id=1").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM guilds WHERE owner=1").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT admin FROM users WHERE id=1").fetchone()[0],1)
        self.assertEqual(self.c.get("/dashboard").status_code,403)
        self.assert_recovery_denied(token)

    def test_oauth_guild_only_and_rank_mapping(self):
        import json
        from bnet_auth import reconcile_roster
        person=dict(id=42,slug="test-mage",name="Test Mage",level=60,classToken="MAGE",rank=1)
        alt=dict(id=43,slug="test-alt",name="Test Alt",level=60,classToken="MAGE",rank=3)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO portal_config VALUES ('site_preferences',%s)",(json.dumps(dict(registration="guild",calendar_ranks=[1])),))
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance',visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,%s,%s,%s,%s,%s)",("g1","guild-a",1,int(time.time()),0,json.dumps([person,alt])))
        self.oauth(app.test_client(),subject="outsider",expected=403)
        outsider=dict(id=44,slug="other-rogue",name="Other Rogue",classToken="ROGUE")
        self.oauth(self.c,subject="member",people=[person,alt,outsider])
        self.assertEqual(self.c.get("/guild/g1",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.get("/guild/g1/events/edit",follow_redirects=True).status_code,200)
        self.assertEqual(self.c.get("/admin",follow_redirects=True).status_code,403)
        self.assertEqual(self.c.get("/guild/g1/settings",follow_redirects=True).status_code,404)
        page=self.c.get("/my-characters",follow_redirects=True).text
        self.assertIn("classicon_mage",page)
        self.assertIn("classicon_rogue",page)
        self.assertIn("Nicht in der Gilde",page)
        self.assertNotIn('<th scope="col">Gildenrang</th>',page)
        self.assertNotIn('<th scope="col">Gilde / Status</th>',page)
        self.assertNotIn('<th scope="col">Region</th>',page)
        self.assertRegex(page,r'(?s)<td class="my-character-identity">(?:(?!</td>).)*<span class="character-guild-name">Rang 1</span>')
        self.assertIn('<span class="character-guild-name">Rang 1</span>',page)
        self.assertIn('<span class="character-guild-name">Rang 3</span>',page)
        self.assertIn("Other Rogue als Main auswählen (nicht verfügbar)",page)
        self.assertNotIn("Verifiziert ",page)
        self.assertEqual(self.security_post("/account/battlenet/main",guild="g1",character="other rogue").status_code,403)
        self.assertEqual(self.security_post("/account/battlenet/main",guild="g1",character="test mage").status_code,302)
        page=self.c.get("/my-characters",follow_redirects=True).text
        self.assertRegex(page,r'(?s)value="test mage"[^>]*checked')
        self.assertIn("character-main-tag",page)
        self.assertEqual(self.security_post("/account/battlenet/main",guild="g1",character="test alt").status_code,302)
        self.assertRegex(self.c.get("/my-characters",follow_redirects=True).text,r'(?s)value="test alt"[^>]*checked')
        self.assertEqual(self.security_post("/account/battlenet/main",guild="g1",character="test mage").status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT character_key FROM bnet_main").fetchone()[0],"test mage")
            db.execute("UPDATE bnet_rosters SET payload=%s WHERE guild_id='g1'",(json.dumps([dict(person,rank=0),dict(alt,rank=None)]),))
        page=self.c.get("/my-characters",follow_redirects=True).text
        self.assertIn('<span class="character-guild-name">Rang 0</span>',page)
        self.assertIn('<span class="character-guild-name">Rang unbekannt</span>',page)
        with connect() as db:
            reconcile_roster(db,"g1",[])
        self.assertEqual(self.c.get("/guild/g1",follow_redirects=True).status_code,404)

    def test_manual_character_refresh_updates_fresh_guild_roster(self):
        import json
        from battlenet import refresh_roster
        main=dict(id=42,slug="test-mage",name="Test Mage",level=60,classToken="MAGE",rank=1)
        alt=dict(id=43,slug="test-alt",name="Test Alt",level=60,classToken="MAGE",rank=3)
        now=int(time.time())
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,%s,%s,%s,%s,%s)",
                       ("g1","guild-a",1,now-120,now-120,json.dumps([main])))
        self.oauth(self.c,subject="member",people=[main,alt])
        self.assertIn("Nicht in der Gilde",self.c.get("/my-characters",follow_redirects=True).text)
        meta=dict(id=12,name="Guild A",ruleset=dict(name="Normal"),faction=dict(type="ALLIANCE"))
        roster=dict(guild=dict(id=12),members=[
            dict(character=dict(id=42,name="Test Mage",level=60,playable_class=dict(id=8)),rank=1),
            dict(character=dict(id=43,name="Test Alt",level=60,playable_class=dict(id=8)),rank=3)])
        def refresh(connect_fn,guild,testing=False,force=False):
            return refresh_roster(connect_fn,guild,force=force)
        def manual_refresh(subject="member"):
            with patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=ORIGIN),patch("bnet_auth.exchange",return_value="fixture-access"),patch("bnet_auth.identity",return_value=(subject,"Fixture#1234")),patch("bnet_auth.account_characters",return_value=[main,alt]):
                page=self.c.get("/my-characters",follow_redirects=True,base_url=ORIGIN)
                csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
                start=self.c.post("/account/battlenet/start",data=dict(csrf=csrf,region="eu"),base_url=ORIGIN)
                self.assertEqual(start.status_code,200)
                target=unescape(re.search(r'id="bnet-continue" href="([^"]+)"',start.text).group(1))
                state=parse_qs(urlsplit(target).query)["state"][0]
                return self.c.get("/account/battlenet/callback?"+urlencode(dict(state=state,code="fixture-code")),base_url=ORIGIN)
        with patch("bnet_portal.refresh_roster",side_effect=refresh) as refresh_call,patch("battlenet.configured",return_value=True),patch("battlenet.credentials",return_value="app-token"),patch("battlenet.read_json",side_effect=[meta,roster]) as reader:
            self.assertEqual(manual_refresh("wrong-subject").status_code,403)
            refresh_call.assert_not_called()
            self.assertEqual(manual_refresh().status_code,302)
            self.assertTrue(refresh_call.call_args.kwargs["force"])
            self.assertEqual(reader.call_count,2)
            with connect() as db:
                self.assertIsNotNone(db.execute("SELECT 1 FROM bnet_claims WHERE guild_id='g1' AND character_id=43").fetchone())
            page=self.c.get("/my-characters",follow_redirects=True,base_url=ORIGIN).text
            self.assertIn("Gildenmitgliederliste aktualisiert.",page)
            self.assertNotIn("Nicht in der Gilde",page)
            self.assertNotIn("Test Alt als Main auswählen (nicht verfügbar)",page)
            self.assertEqual(manual_refresh().status_code,302)
            self.assertEqual(reader.call_count,2)
            self.assertIn("60 Sekunden",self.c.get("/my-characters",follow_redirects=True,base_url=ORIGIN).text)

    def test_invalid_manual_account_refresh_preserves_membership_proof(self):
        main=dict(id=42,slug="test-mage",name="Test Mage",level=60,classToken="MAGE",rank=1)
        now=int(time.time())
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance',visibility='private' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,%s,%s,%s,%s,%s)",
                       ("g1","guild-a",1,now-120,now-120,json.dumps([main])))
        self.oauth(self.c,subject="member",people=[main])
        def snapshot():
            with connect() as db:
                return tuple(db.execute(query).fetchall() for query in (
                    "SELECT * FROM bnet_characters ORDER BY user_id,region,character_id",
                    "SELECT * FROM bnet_access ORDER BY user_id,guild_id",
                    "SELECT * FROM bnet_claims ORDER BY guild_id,character_key"))
        before=snapshot()
        self.assertTrue(all(before))
        person=dict(id=42,name="Test Mage",playable_class=dict(id=8))
        invalid=[
            {"wow_accounts":[{"characters":[person,dict(person,name="Other Mage")]}]},
            {"wow_accounts":[{"characters":[]}]*100+[{"characters":[person]}]},
            {"wow_accounts":[{"characters":[person]*1001}]},
        ]
        for response in invalid:
            with self.subTest(response_kind=len(response["wow_accounts"])),patch.dict(os.environ,BLIZZARD_CLIENT_ID="fixture-client",BLIZZARD_CLIENT_SECRET="fixture-secret",GUILDWATCH_PUBLIC_ORIGIN=ORIGIN),patch("bnet_auth.exchange",return_value="fixture-access"),patch("bnet_auth.identity",return_value=("member","Fixture#1234")),patch("battlenet.read_json",return_value=response) as reader,patch("bnet_portal.refresh_roster",return_value="testing") as refresh:
                page=self.c.get("/my-characters",follow_redirects=True,base_url=ORIGIN)
                csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
                start=self.c.post("/account/battlenet/start",data=dict(csrf=csrf,region="eu"),base_url=ORIGIN)
                self.assertEqual(start.status_code,200)
                target=unescape(re.search(r'id="bnet-continue" href="([^"]+)"',start.text).group(1))
                state=parse_qs(urlsplit(target).query)["state"][0]
                callback="/account/battlenet/callback?"+urlencode(dict(state=state,code="fixture-code"))
                self.assertEqual(self.c.get(callback,base_url=ORIGIN).status_code,302)
                reader.assert_called_once()
                refresh.assert_not_called()
                self.assertEqual(snapshot(),before)
                page=self.c.get("/my-characters",follow_redirects=True,base_url=ORIGIN)
                self.assertIn("Charakterdaten momentan nicht verfügbar.",page.text)

    def test_account_classes_are_parsed(self):
        from battlenet import clean_account
        people=clean_account({"wow_accounts":[{"characters":[
            {"id":101,"name":"Mage","playable_class":{"id":8}},
            {"id":102,"name":"Rogue","character_class":{"id":4}},
            {"id":103,"name":"Unknown"}]}]})
        self.assertEqual([p.get("classToken","") for p in people],["MAGE","ROGUE",""])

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
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
        self.login()
        with self.c.session_transaction() as session: csrf=session["csrf"]
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(
            csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00")).status_code,413)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0],0)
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
            response=self.c.post("/guild/g1/keys",data=dict(csrf=csrf,kind="viewer"))
        self.assertTrue(transferred)
        self.assertEqual(response.status_code,404)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM guild_keys").fetchone()[0],2)

class CharacterProfileTests(PortalTest):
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

    def test_armory_404_preserves_stale_positive_cache(self):
        from urllib.error import HTTPError
        from armory import equipment
        from armory_v2 import section_data
        from localization import locale_key, wow_locale
        realm="Forever:EU:PvE:Alliance"
        now=int(time.time())
        stamp=now-86400
        locale=wow_locale("eu")
        gear=[dict(id=2840,name="Cached",tooltip=[])]
        prof=dict(professions=[dict(id=186,name="Cached")])
        with connect() as db:
            db.execute("INSERT INTO armory_cache VALUES (%s,%s,%s,%s)",("eu",locale_key("cache-mage","eu",locale),stamp,json.dumps(gear)))
            db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu","cache-mage",locale_key("professions","eu",locale),stamp,json.dumps(prof)))
        error=HTTPError("https://example.invalid",404,"fixture",{},None)
        with patch("armory.configured_for",return_value=True),patch("armory.credentials",return_value="fixture"),patch("armory.read_json",side_effect=error):
            result=equipment(connect,realm,"Cache Mage")
            self.assertEqual(result["stamp"],stamp)
            self.assertEqual(result["items"][0]["id"],2840)
        with patch("armory_v2.configured_for",return_value=True),patch("armory_v2.credentials",return_value="fixture"),patch("armory_v2.read_profile_section",side_effect=error):
            result=section_data(connect,realm,"Cache Mage","professions")
            self.assertEqual(result,dict(stamp=stamp,data=prof))

    def test_armory_profile_404_backoff(self):
        from urllib.error import HTTPError
        from armory import equipment
        from armory_v2 import section_data
        realm="Forever:EU:PvE:Alliance"
        now=int(time.time())
        for module,request,call in (
            ("armory","read_json",lambda name:equipment(connect,realm,name)),
            ("armory_v2","read_profile_section",lambda name:section_data(connect,realm,name,"professions")),
        ):
            for status in (404,503):
                name="Backoff "+("Gear" if module=="armory" else "Professions")+" "+("Missing" if status==404 else "Unavailable")
                with patch(module+".configured_for",return_value=True),patch(module+".credentials",return_value="fixture"),patch(module+"."+request,side_effect=HTTPError("https://example.invalid",status,"fixture",{},None)) as fetch:
                    with patch(module+".time.time",return_value=now):
                        call(name)
                    with patch(module+".time.time",return_value=now+901):
                        call(name)
                    self.assertEqual(fetch.call_count,1 if status==404 else 2)
                    with patch(module+".time.time",return_value=now+21601):
                        call(name)
                    self.assertEqual(fetch.call_count,2 if status==404 else 3)

    def test_armory_v2_cache_visibility_and_render(self):
        import json
        stamp=int(time.time())
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO roster_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,'guild-a',1,%s,0,%s)",("g1",stamp,json.dumps([dict(name="Test Mage",level=60,classToken="MAGE")])))
            db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu","test-mage","statistics",stamp,json.dumps(dict(rows=[dict(name="Intelligenz",value="314")]))))
        path="/guild/g1/character/Test%20Mage?tab=statistics"
        self.assertEqual(self.c.get(path).status_code,404)
        self.login()
        response=self.c.get(path)
        self.assertEqual(response.status_code,200)
        self.assertIn("314",response.get_data(as_text=True))
        self.assertEqual(self.c.get("/guild/g1/character/Test%20Mage?tab=unknown",follow_redirects=True).status_code,404)
        with connect() as db:db.execute("INSERT INTO armory_visibility VALUES (%s,%s)",("g1",'["statistics"]'))
        self.assertEqual(app.test_client().get(path).status_code,200)
        self.assertEqual(app.test_client().get("/guild/g1/character/Test%20Mage?tab=history",follow_redirects=True).status_code,404)
    def test_armory_v2_parsers(self):
        from armory_v2 import clean,media_url,tree_nodes,tree_index
        base=dict(character=dict(name="Test",surname="Mage"))
        self.assertEqual(clean("statistics",dict(base,intellect=dict(effective=314)), "test-mage","eu")["rows"][0]["value"],"effective: 314")
        url="https://render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png"
        self.assertEqual(media_url(url,"eu"),url)
        self.assertEqual(media_url(url.removeprefix("https://"),"eu"),url)
        for malformed in ("\x00"+url, url.replace("https://","https://\t"), url+"\n", url.replace("render.", "user@render.")):
            self.assertEqual(media_url(malformed,"eu"),"")
        for bad in ("https://evil.invalid/x","https://render.worldofwarcraft.com.evil.invalid/forever-eu/character/20/123-main-raw.png","https://render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png?x=1"):
            self.assertEqual(media_url(bad,"eu"),"")
        self.assertEqual(clean("reputations",dict(base,reputations=[dict(faction=dict(name="Test"),standing=dict(value=50,max=100))]),"test-mage","eu")["reputations"][0]["percent"],50)
        self.assertEqual(tree_index(dict(spec_talent_trees=[dict(key=dict(href="https://example.invalid/data/wow/talent-tree/123/playable-specialization/7?namespace=x"))])),{"7":123})
        nodes=tree_nodes(dict(spec_talent_nodes=[dict(display_row=2,display_col=3,ranks=[dict(tooltip=dict(talent=dict(id=42,name="Talent")))])]))
        self.assertEqual(nodes[0]["column"],3)
    def test_all_class_trees_including_empty_and_global_coordinates(self):
        from armory_v2 import complete_class_trees, tree_nodes, layout_talent_tree
        groups=[dict(trees=[dict(spec_id=2,name="Verstärkung",points=39,talents=[])]),dict(trees=[dict(spec_id=3,name="Wiederherstellung",points=41,talents=[])])]
        complete_class_trees(groups,"SHAMAN",[dict(id=1,name="Elementar")],"de")
        self.assertEqual([[t["spec_id"] for t in g["trees"]] for g in groups],[[1,2,3],[1,2,3]])
        self.assertEqual([[t["points"] for t in g["trees"]] for g in groups],[[0,39,0],[0,0,41]])
        nodes=tree_nodes(dict(spec_talent_nodes=[dict(id=i,display_row=i,display_col=8+i,ranks=[dict(tooltip=dict(talent=dict(id=i,name="Talent "+str(i))))]) for i in range(1,5)]))
        self.assertEqual([n["column"] for n in nodes],[1,2,3,4])
        tree=dict(talents=[dict(id=999,name="Talent 1",rank=1)])
        layout_talent_tree(tree,nodes)
        self.assertEqual(tree["nodes"][0]["rank"],1)
        self.assertEqual(tree["unplaced"],[])
    def test_character_spec_preferences(self):
        from bnet_auth import character_spec_preferences, sync_characters
        self.login()
        now=int(time.time())
        with connect() as db:
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',999,'test-mage','Test Mage',%s)",(now,))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',999,'MAGE')")
        with self.c.session_transaction() as s:csrf=s["csrf"]
        path="/my-characters/specializations"
        args=dict(csrf=csrf,region="eu",character_id=999,main_spec="mage_fire",off_spec="mage_frost",main_slot=2)
        self.assertEqual(self.c.post(path,data=dict(args,main_spec="shaman_restoration")).status_code,400)
        self.assertEqual(self.c.post(path,data=dict(args,character_id=1000)).status_code,403)
        self.assertEqual(self.c.post(path,data=args).status_code,303)
        with connect() as db:
            self.assertEqual(character_spec_preferences(db,1,"eu",999,"MAGE"),dict(main_spec="mage_fire",off_spec="mage_frost",main_slot=2))
            self.assertTrue(sync_characters(db,1,"eu",[dict(id=999,slug="test-mage",name="Test Mage",classToken="MAGE")]))
            self.assertEqual(character_spec_preferences(db,1,"eu",999,"MAGE")["main_spec"],"mage_fire")
        page=self.c.get("/my-characters",follow_redirects=True).text
        self.assertIn('value="mage_fire" selected',page)
        self.assertIn('name="region" value="eu"',page)
        self.assertRegex(page,r'<button type="submit" class="secondary character-spec-save"[^>]+aria-label="Speichern · Test Mage"><svg')
        self.assertNotIn('<th scope="col">Region</th>',page)
    def test_dual_spec_tree_prerequisites_and_rank_variants(self):
        from armory_v2 import clean, tree_nodes, layout_talent_tree
        from armory_ui import talent_art
        def rank(tid,points):
            return dict(rank=points,tooltip=dict(talent=dict(id=tid,name="Test talent"),spell_tooltip=dict(spell=dict(id=tid+100),description="Rank "+str(points))))
        nodes=tree_nodes(dict(spec_talent_nodes=[
            dict(id=100,display_row=1,display_col=2,ranks=[rank(11,1),rank(12,2)],unlocks=[101]),
            dict(id=101,display_row=3,display_col=2,ranks=[rank(21,1)],locked_by=[100,999]),
            dict(id=102,display_row=2,display_col=4,ranks=[rank(31,1)])]))
        def group(active,ranks):
            return dict(is_active=active,specializations=[dict(specialization=dict(id=1500),specialization_name="Elemental Combat",spent_points=sum(p for _,p in ranks),talents=[dict(talent=dict(id=i,name="Learned"),talent_rank=p) for i,p in ranks])])
        data=clean("specializations",dict(specialization_groups=[group(False,[(12,2),(21,1)]),group(True,[(11,1)])]),"test-mage","eu")
        self.assertEqual([g["active"] for g in data["groups"]],[False,True])
        self.assertEqual([g["slot"] for g in data["groups"]],[1,2])
        main,off=[g["trees"][0] for g in data["groups"]]
        for tree in (main,off):layout_talent_tree(tree,nodes)
        self.assertEqual([n["rank"] for n in main["nodes"]],[2,1,0])
        self.assertEqual([n["rank"] for n in off["nodes"]],[1,0,0])
        self.assertEqual(main["nodes"][0]["max_rank"],2)
        self.assertEqual(main["nodes"][0]["description"],"Rank 2")
        self.assertEqual((main["rows"],main["columns"]),(7,4))
        self.assertEqual(len(main["edges"]),1)
        self.assertTrue(main["edges"][0]["active"])
        self.assertFalse(off["edges"][0]["active"])
        self.assertIn("/261.jpg",talent_art(main,"SHAMAN")["background"])
        self.assertTrue(talent_art(main,"SHAMAN")["icon"])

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
        html=client.get("/my-characters",follow_redirects=True,base_url=origin).get_data(as_text=True)
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        person=dict(id=42,slug="test-mage",name="Test Mage",level=60,classToken="MAGE")
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,%s,%s,%s,%s,%s)",("g1","guild-a",1,int(time.time()),0,json.dumps([person])))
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
        html=client.get("/my-characters",follow_redirects=True,base_url=origin).get_data(as_text=True)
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
        merged=merge_professions([dict(id=186,name="Bergbau",skill=295,maximum=300,recipes=["Kupfer verhütten","Bronze verhütten"])])
        self.assertEqual(merged[0]["skill"],295)
        self.assertEqual(merged[0]["count"],2)
        self.assertEqual(merged[0]["sources"],["Blizzard"])
        self.assertIn("Dampfdruckkartell",reputation_groups([dict(id=21,name="Beutebucht")])[0][0])
        self.assertEqual(reputation_groups([dict(id=529,name="Argentumdämmerung")])[0][0],"Raid- und Endgamefraktionen")
    def test_character_ui_quest_catalog_and_media(self):
        from armory_ui import quest_records,grouped_quests,icon_url
        from armory_v2 import clean
        import json
        with connect() as db:db.execute("INSERT INTO armory_quest_catalog VALUES (%s,%s,%s,%s,%s)",(42,"Quest A","Westfall",10,json.dumps(["Objective"])))
        qs=quest_records([dict(quest=dict(id=42,name="Quest A")),dict(id=43,name="Quest B")])
        self.assertEqual([x[0] for x in grouped_quests(connect,qs,True)],["Westfall","Zone unbekannt"])
        self.assertEqual(icon_url("https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg"),"https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg")
        self.assertEqual(icon_url("https://render.worldofwarcraft.com.evil.invalid/forever/icons/56/inv_misc_01.jpg"),"")
        valid="https://render.worldofwarcraft.com/forever/icons/56/inv_misc_01.jpg"
        self.assertEqual(icon_url(valid.removeprefix("https://")),valid)
        for malformed in ("\x00"+valid,valid+"\n",valid.replace("https://","https://\t"),valid.replace("render.","user@render.")):
            self.assertEqual(icon_url(malformed),"")
        with self.assertRaises(ValueError):clean("character-media",dict(assets=[]),"test","eu")
        m=clean("character-media",dict(assets=[dict(key="main-raw",value="render.worldofwarcraft.com/forever-eu/character/20/123-main-raw.png"),dict(key="main-sd-raw",value="render.worldofwarcraft.com/forever-eu/character/20/123-main-sd-raw.png")]),"test","eu")
        self.assertEqual(len(m["fallbacks"]),1)
        self.assertEqual(self.c.get("/assets/armory/eu/item/42/bad-signature").status_code,404)
    def test_character_links_respect_roster_visibility(self):
        import json
        with connect() as db:
            db.execute("INSERT INTO roster_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,'guild-a',1,%s,0,%s)",("g1",int(time.time()),json.dumps([dict(name="Testmage",level=60,classToken="MAGE")])))
        self.seed_events()
        html=self.c.get("/guild/g1",follow_redirects=True).get_data(as_text=True)
        self.assertIn('href="/guild/g1/character/Testmage"',html)
        with connect() as db:db.execute("UPDATE roster_visibility SET visible=0 WHERE guild_id='g1'")
        html=self.c.get("/guild/g1",follow_redirects=True).get_data(as_text=True)
        self.assertNotIn('href="/guild/g1/character/Testmage"',html)
        self.assertEqual(self.c.get("/guild/g1/character/Testmage",follow_redirects=True).status_code,404)
    def test_character_removed_tabs_and_combined_quests(self):
        import json
        stamp=int(time.time())
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO roster_visibility VALUES ('g1',1)")
            db.execute("INSERT INTO bnet_rosters VALUES (%s,'guild-a',1,%s,0,%s)",("g1",stamp,json.dumps([dict(name="Test Mage",level=60,classToken="MAGE")])))
            db.execute("INSERT INTO armory_visibility VALUES (%s,%s)",("g1",'["quests","achievements","collections/mounts"]'))
            db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu","test-mage","quests",stamp,json.dumps(dict(active_count=1,active_records=[dict(id=42,name="Active Quest",zone="Westfall",level=10,status="")]))))
            db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s)",("eu","test-mage","quests/completed",stamp,json.dumps(dict(total=1,records=[dict(id=43,name="Done Quest",zone="Westfall",level=10,status="")]))))
        path="/guild/g1/character/Test%20Mage"
        html=self.c.get(path+"?tab=quests").get_data(as_text=True)
        self.assertIn("Active Quest",html)
        self.assertIn("Done Quest",html)
        self.assertIn("Westfall",html)
        self.assertNotIn("tab=achievements",html)
        self.assertEqual(self.c.get(path+"?tab=achievements").status_code,404)
        self.assertEqual(self.c.get(path+"?tab=quests/completed").status_code,302)
