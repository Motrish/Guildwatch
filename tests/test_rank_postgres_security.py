"""Native PostgreSQL security regressions for rank policy and bearer feeds.

Tests deliberately activate the database policy in the isolated test schema;
the production HTTP activation endpoint remains locked.
"""
import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from hashlib import sha256
from unittest.mock import patch

from app import app, connect
from database import begin_raid_write, begin_consistent_read
from test_portal import reset_postgres_fixture, fixture_session
import guild_rank_names
import rank_permissions
from discord_support import recipe_actor_allowed

SERVER="123456789012345678"
CHANNEL="323456789012345678"
ACTOR="223456789012345678"

class RankPostgresSecurityTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True,SESSION_COOKIE_SECURE=False)
        self.now=int(time.time())
        self.people=[dict(id=42,slug="main",name="Main",rank=1),dict(id=43,slug="alt",name="Alt",rank=3)]
        with connect() as db:
            reset_postgres_fixture(db)
            db.execute("DELETE FROM portal_config WHERE name IN ('site_guild','site_preferences','discord_oauth')")
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (1,'leader','unused',1),(2,'member','unused',0)")
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar,names,statuses) VALUES ('g1','Forever:EU:PvE:Alliance','Guild A',1,1,'public',1,1,1),('g2','Forever:EU:PvE:Alliance','Guild B',1,1,'public',1,1,1)")
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO bnet_identity VALUES ('fixture-member',2)")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(self.now,json.dumps(self.people)))
            db.execute("INSERT INTO bnet_access VALUES ('g1',2,%s,1)",(self.now+3600,))
            for person in self.people:
                key=person["name"].casefold()
                db.execute("INSERT INTO bnet_characters VALUES (2,'eu',%s,%s,%s,%s)",(person["id"],person["slug"],person["name"],self.now))
                db.execute("INSERT INTO character_claims VALUES ('g1',%s,2,%s)",(key,person["name"]))
                db.execute("INSERT INTO bnet_claims VALUES ('g1',%s,2,'eu',%s)",(key,person["id"]))
            db.execute("INSERT INTO bnet_main VALUES ('g1',2,'main')")
            db.execute("INSERT INTO discord_config(guild_id,server_id,recipe_channel,enabled) VALUES ('g1',%s,%s,1)",(SERVER,CHANNEL))
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-member',%s,'member',%s)",(ACTOR,self.now))
            payload=dict(schemaVersion=1,guild="Guild A",realm="Forever:EU:PvE:Alliance",exportedAt=self.now,events=[dict(id="1",title="Secret raid",startTime="2099-12-11T20:00:00",eventType="raid",participantsComplete=True,participants=[dict(name="Main",status=6)])])
            db.execute("INSERT INTO snapshots VALUES (%s,%s,%s,%s)",(payload["realm"],payload["guild"],self.now,json.dumps(payload)))

    def values(self,level=0):
        return {(r,k):level for r in (1,3) for k in rank_permissions.KEYS}

    def activate(self,level=0):
        with connect() as db:
            rank_permissions.save(db,"g1",0,self.values(level))

    def member_client(self):
        c=app.test_client()
        with c.session_transaction() as s:s["sid"]=fixture_session("member")
        c.get("/dashboard")
        return c

    def post(self,c,path,**data):
        with c.session_transaction() as s:csrf=s["csrf"]
        return c.post(path,data=dict(csrf=csrf,**data))

    def test_future_roster_is_not_membership_or_character_proof(self):
        from bnet_auth import auto_access, character_overview, matched_roster
        from discord_support import link_member

        with connect() as db:
            db.execute("UPDATE guilds SET visibility='private' WHERE id='g1'")
            self.assertTrue(auto_access(db,"g1",2))
            self.assertTrue(link_member(db,"g1",2))
            self.assertEqual(matched_roster(db,"g1","eu",self.people,now=self.now),self.people)
            self.assertTrue(any(p["is_main"] for p in character_overview(db,2,"g1")))
            db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(self.now+3600,))
            with self.subTest(path="legacy membership"):
                self.assertIsNone(auto_access(db,"g1",2))
            with self.subTest(path="Discord membership"):
                self.assertFalse(link_member(db,"g1",2))
            with self.subTest(path="account-to-roster match"):
                self.assertEqual(matched_roster(db,"g1","eu",self.people,now=self.now),[])
            with self.subTest(path="character overview"):
                self.assertFalse(any(p["eligible"] or p["is_main"] for p in character_overview(db,2,"g1")))
        self.assertEqual(self.member_client().get("/guild").status_code,404)

    def test_matrix_no_privilege_union_and_stale_identity(self):
        values=self.values()
        values[1,"events_read"]=2
        values[3,"events_read"]=1
        values[1,"events_edit"]=2
        with connect() as db:
            rank_permissions.save(db,"g1",0,values)
            self.assertTrue(rank_permissions.allows(db,"g1",2,"events_read"))
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_read",2))
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_edit",2))
            db.execute("UPDATE bnet_main SET character_key='alt' WHERE guild_id='g1'")
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_edit",2))
            self.assertFalse(rank_permissions.allows(db,"g1",None,"events_read"))
            self.assertTrue(rank_permissions.allows(db,"g1",1,"events_edit",2))
            self.assertIsNone(rank_permissions.allows(db,"g2",2,"events_read"))
            db.execute("UPDATE bnet_characters SET verified=0 WHERE user_id=2")
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_read"))

    def test_parallel_policy_saves_only_one_revision_wins(self):
        self.activate()
        first=Event()
        second=Event()
        def writer():
            with connect() as db:
                rank_permissions.save(db,"g1",1,self.values(1))
                first.set()
                if not second.wait(10):raise AssertionError("contender did not start")
        def contender():
            if not first.wait(10):raise AssertionError("writer did not start")
            with connect() as db:
                second.set()
                with self.assertRaises(RuntimeError):
                    rank_permissions.save(db,"g1",1,self.values(2))
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(writer);b=pool.submit(contender)
            a.result(timeout=20);b.result(timeout=20)
        with connect() as db:
            self.assertEqual(rank_permissions.revision(db,"g1"),2)
            self.assertEqual(rank_permissions.matrix(db,"g1"),self.values(1))

    def test_parallel_rank_names_reject_stale_revision(self):
        with connect() as db:guild_rank_names.save(db,"g1",0,{1:"Officer",3:"Member"})
        first=Event()
        second=Event()
        def writer():
            with connect() as db:
                guild_rank_names.save(db,"g1",1,{1:"Lead",3:"Member"})
                first.set()
                if not second.wait(10):raise AssertionError("contender did not start")
        def contender():
            if not first.wait(10):raise AssertionError("writer did not start")
            with connect() as db:
                second.set()
                with self.assertRaises(RuntimeError):
                    guild_rank_names.save(db,"g1",1,{1:"Unexpected",3:"Member"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(writer);b=pool.submit(contender)
            a.result(timeout=20);b.result(timeout=20)
        with connect() as db:
            self.assertEqual(guild_rank_names.revision(db,"g1"),2)
            self.assertEqual(guild_rank_names.names(db,"g1")[1],"Lead")

    def test_permission_revocation_serializes_with_writer(self):
        self.activate(2)
        first=Event()
        second=Event()
        def revoke():
            with connect() as db:
                rank_permissions.save(db,"g1",1,self.values(0))
                first.set()
                if not second.wait(10):raise AssertionError("writer did not start")
        def writer():
            if not first.wait(10):raise AssertionError("revoker did not start")
            with connect() as db:
                second.set()
                begin_raid_write(db)
                self.assertFalse(rank_permissions.allows(db,"g1",2,"events_edit",2))
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(revoke);b=pool.submit(writer)
            a.result(timeout=20);b.result(timeout=20)

    def test_settings_read_write_and_direct_post(self):
        values=self.values()
        for rank in (1,3):values[rank,"settings_professions"]=1
        with connect() as db:rank_permissions.save(db,"g1",0,values)
        c=self.member_client()
        page=c.get("/settings/guild/professions")
        self.assertEqual(page.status_code,200)
        self.assertIn("disabled",page.text)
        self.assertEqual(c.get("/settings/guild/access").status_code,404)
        self.assertEqual(c.get("/settings/guild/members").status_code,404)
        self.assertEqual(self.post(c,"/settings/guild/recipe-visibility",visible="1").status_code,404)
        for rank in (1,3):values[rank,"settings_professions"]=2
        with connect() as db:rank_permissions.save(db,"g1",1,values)
        self.assertEqual(self.post(c,"/settings/guild/recipe-visibility",visible="1").status_code,302)
        with connect() as db:rank_permissions.save(db,"g1",2,self.values(0))
        self.assertEqual(self.post(c,"/settings/guild/recipe-visibility",visible="1").status_code,404)
        self.assertEqual(c.get("/settings/guild/professions").status_code,404)

    def test_discord_recipe_requires_both_grants_and_bound_actor(self):
        self.activate(2)
        with connect() as db:
            self.assertTrue(recipe_actor_allowed(db,"g1",SERVER,CHANNEL,ACTOR))
            self.assertFalse(recipe_actor_allowed(db,"g1",SERVER,CHANNEL,"423456789012345678"))
            self.assertFalse(recipe_actor_allowed(db,"g2",SERVER,CHANNEL,ACTOR))
            self.assertFalse(recipe_actor_allowed(db,"g1",SERVER,"423456789012345678",ACTOR))
            db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
            self.assertTrue(recipe_actor_allowed(db,"g1",SERVER,CHANNEL,ACTOR))
            values=self.values(2)
            values[3,"recipes_read"]=0
            rank_permissions.save(db,"g1",1,values)
            self.assertFalse(recipe_actor_allowed(db,"g1",SERVER,CHANNEL,ACTOR))
            rank_permissions.save(db,"g1",2,self.values(2))
            db.execute("DELETE FROM discord_account_links WHERE discord_id=%s",(ACTOR,))
            self.assertFalse(recipe_actor_allowed(db,"g1",SERVER,CHANNEL,ACTOR))

    def test_ics_token_revoke_and_repeatable_snapshot(self):
        self.activate(2)
        token="fixture-personal"
        digest=sha256(token.encode()).hexdigest()
        with connect() as db:
            db.execute("INSERT INTO personal_feeds VALUES (%s,'g1',2,'Main',%s)",(digest,self.now))
        c=app.test_client()
        path="/personal-calendar/"+token+".ics"
        self.assertEqual(c.get(path).status_code,200)
        self.assertEqual(c.get("/guild/g1/calendar.ics").status_code,404)
        # Revoke after the feed transaction established its snapshot.
        from unittest.mock import patch
        import portal
        original=portal.snapshot_payload
        revoked=Event()
        def concurrent_revoke(*args,**kwargs):
            if not revoked.is_set():
                with connect() as other:
                    begin_raid_write(other)
                    other.execute("DELETE FROM personal_feeds WHERE digest=%s",(digest,))
                revoked.set()
            return original(*args,**kwargs)
        with patch("portal.snapshot_payload",side_effect=concurrent_revoke):
            response=c.get(path)
        self.assertTrue(revoked.is_set())
        self.assertEqual(response.status_code,200)
        self.assertIn("Secret raid",response.text)
        self.assertEqual(c.get(path).status_code,404)

    def test_account_bound_guild_calendar_checks_scope_and_current_rank(self):
        import re
        member=self.member_client()
        create="/settings/my-characters/calendar"
        self.assertEqual(self.post(member,create,mode="guild").status_code,404)
        self.activate(2)
        response=self.post(member,create,mode="guild")
        self.assertEqual(response.status_code,200)
        token=re.search(r"gwa_[A-Za-z0-9_-]+",response.text).group(0)
        digest=sha256(token.encode()).hexdigest()
        path="/my-calendar/"+token+".ics"
        visitor=app.test_client()
        with connect() as db:
            self.assertEqual(db.execute("SELECT user_id,mode FROM account_calendars WHERE digest=%s",(digest,)).fetchone(),(2,"guild:g1"))
        response=visitor.get(path)
        self.assertEqual(response.status_code,200)
        self.assertIn("Secret raid",response.text)
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertEqual(visitor.get("/guild/g1/calendar.ics").status_code,404)
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
        self.assertNotIn("Secret raid",visitor.get(path).text)
        with connect() as db:
            db.execute("DELETE FROM hidden_events WHERE guild_id='g1'")
            db.execute("UPDATE portal_config SET value='g2' WHERE name='site_guild'")
        self.assertEqual(visitor.get(path).status_code,404)
        with connect() as db:
            db.execute("UPDATE portal_config SET value='g1' WHERE name='site_guild'")
            rank_permissions.save(db,"g1",1,self.values(0))
        self.assertEqual(visitor.get(path).status_code,404)
        with connect() as db:
            rank_permissions.save(db,"g1",2,self.values(2))
        self.assertEqual(visitor.get(path).status_code,200)
        self.assertEqual(self.post(member,"/settings/my-characters/calendar/revoke",id=digest).status_code,302)
        self.assertEqual(visitor.get(path).status_code,404)

    def test_private_discord_agenda_denies_unlinked_hidden_and_revoked(self):
        from discord_support import private_raid_events
        self.activate(2)
        with connect() as db:
            begin_consistent_read(db)
            agenda=private_raid_events(db,SERVER,ACTOR,self.now)
            self.assertEqual([title for _,title in agenda],["Secret raid"])
            self.assertIsNone(private_raid_events(db,SERVER,"423456789012345678",self.now))
            self.assertIsNone(private_raid_events(db,"423456789012345678",ACTOR,self.now))
            self.assertFalse(rank_permissions.publication_allowed(db,"g1","events_read"))
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
        with connect() as db:
            begin_consistent_read(db)
            self.assertEqual(private_raid_events(db,SERVER,ACTOR,self.now),[])
        with connect() as db:
            db.execute("DELETE FROM hidden_events WHERE guild_id='g1'")
            rank_permissions.save(db,"g1",1,self.values(0))
        with connect() as db:
            begin_consistent_read(db)
            self.assertIsNone(private_raid_events(db,SERVER,ACTOR,self.now))
        with connect() as db:
            rank_permissions.save(db,"g1",2,self.values(2))
            db.execute("DELETE FROM discord_account_links WHERE discord_id=%s",(ACTOR,))
        with connect() as db:
            begin_consistent_read(db)
            self.assertIsNone(private_raid_events(db,SERVER,ACTOR,self.now))

    def test_modern_calendar_shares_fail_closed_after_rank_activation(self):
        token="gsc_fixture-rank-policy"
        digest=sha256(token.encode()).hexdigest()
        with connect() as db:
            kid=db.execute("""INSERT INTO guild_keys(guild_id,digest,kind,label,created,expires)
                VALUES ('g1',%s,'calendar','Existing share',%s,%s) RETURNING id""",
                (digest,self.now,self.now+3600)).fetchone()[0]
        visitor=app.test_client()
        path="/calendar/"+token+".ics"
        self.assertIn("Secret raid",visitor.get(path).text)
        self.activate(2)
        self.assertEqual(visitor.get(path).status_code,404)
        leader=app.test_client()
        with leader.session_transaction() as s:s["sid"]=fixture_session("leader")
        self.assertEqual(leader.get("/settings/guild/calendar-access").status_code,200)
        self.assertEqual(self.post(leader,"/settings/guild/keys",kind="calendar").status_code,409)
        self.assertEqual(self.post(leader,f"/settings/guild/keys/{kid}/rotate").status_code,409)
        member=self.member_client()
        self.assertEqual(member.get("/settings/guild/calendar-access").status_code,404)
        with connect() as db:
            self.assertEqual(db.execute("SELECT revoked,use_count FROM guild_keys WHERE id=%s",(kid,)).fetchone(),(0,1))
        self.assertEqual(self.post(leader,f"/settings/guild/keys/{kid}/revoke").status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT revoked FROM guild_keys WHERE id=%s",(kid,)).fetchone()[0],1)

    def test_tracker_release_gates_default_closed(self):
        self.tracker_fixture()
        self.activate(2)
        c=self.member_client()
        for tab in ("legendary","attunement"):
            self.assertEqual(c.get("/guild/character/Main?tab="+tab).status_code,404)
        quests=c.get("/guild/character/Main?tab=quests")
        self.assertEqual(quests.status_code,200)
        for tab in ("legendary","attunement"):
            self.assertNotIn("tab="+tab,quests.text)
        self.assertNotIn('data-dashboard-widget="legendary"',c.get("/dashboard").text)
        self.assertEqual(self.post(c,"/dashboard/legendary",character="Main").status_code,404)
        with patch("quest_tracker.ATTUNEMENT_READY",True):
            self.assertEqual(c.get("/guild/character/Main?tab=attunement").status_code,200)
            self.assertEqual(c.get("/guild/character/Main?tab=legendary").status_code,404)
        with patch("quest_tracker.LEGENDARY_READY",True):
            self.assertEqual(c.get("/guild/character/Main?tab=legendary").status_code,200)
            self.assertEqual(c.get("/guild/character/Main?tab=attunement").status_code,404)

    def tracker_fixture(self):
        people=[dict(p,classToken="DRUID",level=60) for p in self.people]
        with connect() as db:
            db.execute("UPDATE bnet_rosters SET payload=%s WHERE guild_id='g1'",(json.dumps(people),))
            db.execute("INSERT INTO armory_visibility VALUES ('g1','[\"quests\"]')")
        return people

    @patch("quest_tracker.LEGENDARY_READY",True)
    @patch("quest_tracker.ATTUNEMENT_READY",True)
    def test_legendary_watchlist_requires_character_grant_and_quest_visibility(self):
        self.tracker_fixture()
        values=self.values()
        for rank in (1,3):values[rank,"roster_read"]=1
        with connect() as db:rank_permissions.save(db,"g1",0,values)
        c=self.member_client()
        self.assertNotIn('data-dashboard-widget="legendary"',c.get("/dashboard").text)
        self.assertEqual(self.post(c,"/dashboard/legendary",character="Main").status_code,404)
        for tab in ("legendary","attunement"):
            self.assertEqual(c.get("/guild/character/Main?tab="+tab).status_code,404)
        for rank in (1,3):values[rank,"characters_read"]=1
        with connect() as db:rank_permissions.save(db,"g1",1,values)
        self.assertEqual(self.post(c,"/dashboard/legendary",character="Main").status_code,303)
        self.assertIn('data-dashboard-widget="legendary"',c.get("/dashboard").text)
        with connect() as db:db.execute("UPDATE armory_visibility SET public_sections='[]' WHERE guild_id='g1'")
        self.assertNotIn('data-dashboard-widget="legendary"',c.get("/dashboard").text)
        self.assertEqual(self.post(c,"/dashboard/legendary",character="Main").status_code,404)

    @patch("quest_tracker.LEGENDARY_READY",True)
    @patch("quest_tracker.ATTUNEMENT_READY",True)
    def test_tracker_revocation_during_external_read_blocks_response(self):
        self.tracker_fixture()
        self.activate(2)
        c=self.member_client()
        path="/guild/character/Main?tab=legendary"
        self.assertEqual(c.get(path).status_code,200)
        revoked=Event()
        def fetch(*args,**kwargs):
            if not revoked.is_set():
                with connect() as db:
                    rank_permissions.save(db,"g1",1,self.values(0))
                revoked.set()
            return None
        with patch("armory_v2.section_data",side_effect=fetch):
            self.assertEqual(c.get(path).status_code,404)
        self.assertTrue(revoked.is_set())
        self.assertEqual(c.get(path).status_code,404)

    def test_discord_reminder_opt_in_requires_rank_permissions(self):
        with connect() as db:
            db.execute("INSERT INTO discord_dm_config VALUES ('g1',%s,1)",(SERVER,))
        values=self.values()
        for rank in (1,3):values[rank,"events_read"]=1
        with connect() as db:rank_permissions.save(db,"g1",0,values)
        c=self.member_client()
        path="/settings/account/discord/reminders"
        self.assertEqual(self.post(c,path,enabled="1",minutes="30",server_id=SERVER).status_code,403)
        for rank in (1,3):values[rank,"discord_reminders"]=1
        with connect() as db:rank_permissions.save(db,"g1",1,values)
        self.assertEqual(self.post(c,path,enabled="1",minutes="30",server_id=SERVER).status_code,303)
        with connect() as db:rank_permissions.save(db,"g1",2,self.values(0))
        self.assertEqual(self.post(c,path,enabled="1",minutes="30",server_id=SERVER).status_code,403)
        self.assertEqual(self.post(c,path,minutes="30",server_id=SERVER).status_code,303)

    def test_discord_publication_rechecks_bound_channel_and_policy(self):
        from discord_bot import current_config, publication_target
        with connect() as db:
            db.execute("UPDATE discord_config SET raid_channel=%s WHERE guild_id='g1'",(CHANNEL,))
        c=current_config("g1")
        self.assertTrue(publication_target(c,"events_read","raid_channel","1"))
        with connect() as db:
            db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
        self.assertFalse(publication_target(c,"events_read","raid_channel","1"))
        with connect() as db:
            db.execute("DELETE FROM hidden_events WHERE guild_id='g1'")
            db.execute("UPDATE discord_config SET raid_channel='423456789012345678' WHERE guild_id='g1'")
        self.assertFalse(publication_target(c,"events_read","raid_channel","1"))
        c=current_config("g1")
        self.assertTrue(publication_target(c,"events_read","raid_channel","1"))
        self.activate(2)
        self.assertFalse(publication_target(c,"events_read","raid_channel","1"))
        self.assertFalse(publication_target(c,"recipes_read","recipe_channel"))

    def test_rank_grants_cannot_open_admin_diagnostics_or_invitation_settings(self):
        self.activate(2)
        c=self.member_client()
        self.assertEqual(c.get("/settings/admin/diagnostics").status_code,403)
        self.assertEqual(c.get("/settings/guild/access").status_code,404)
        self.assertEqual(c.get("/settings/guild/calendar-access").status_code,404)
        self.assertEqual(self.post(c,"/settings/guild/keys",kind="viewer").status_code,404)

    def test_revoked_raid_management_read_paths(self):
        self.activate(2)
        c=self.member_client()
        self.assertEqual(c.get("/guild/events/series").status_code,200)
        self.assertEqual(c.get("/guild/events/edit").status_code,200)
        with connect() as db:
            rank_permissions.save(db,"g1",1,self.values(0))
        for path in ("/guild/events/series","/guild/events/edit","/guild/events/plan?id=web-fixture"):
            self.assertEqual(c.get(path).status_code,404)

    def test_partial_identity_proof_cannot_promote_officer_alt(self):
        values=self.values()
        values[1,"events_read"]=2
        values[1,"events_edit"]=2
        values[3,"events_read"]=1
        with connect() as db:
            rank_permissions.save(db,"g1",0,values)
            self.assertTrue(rank_permissions.allows(db,"g1",2,"events_read"))
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_edit",2))
            db.execute("UPDATE bnet_characters SET verified=0 WHERE user_id=2 AND character_id=43")
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_edit",2))
            db.execute("UPDATE bnet_characters SET verified=%s WHERE user_id=2 AND character_id=43",(self.now,))
            db.execute("DELETE FROM bnet_claims WHERE guild_id='g1' AND character_key='alt'")
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_edit",2))

    def test_wishlist_requires_verified_owner_and_current_character_permission(self):
        self.tracker_fixture()
        self.activate(2)
        with connect() as db:
            db.execute("INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
        c=self.member_client()
        path="/guild/wishlist/Main"
        form=dict(action="save",spec="druid_balance",item_id="2840",slot="OTHER",priority="1",status="wanted")
        self.assertEqual(c.get(path+"?spec=druid_balance").status_code,200)
        self.assertEqual(self.post(c,path,**form).status_code,303)
        self.assertEqual(c.get("/guild/g2/wishlist/Main").status_code,404)
        with connect() as db:rank_permissions.save(db,"g1",1,self.values(0))
        self.assertEqual(c.get(path+"?spec=druid_balance").status_code,404)
        self.assertEqual(self.post(c,path,**form).status_code,404)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM character_wishlist WHERE user_id=2").fetchone()[0],1)
            rank_permissions.save(db,"g1",2,self.values(2))
            db.execute("UPDATE bnet_characters SET verified=0 WHERE user_id=2 AND character_id=42")
        self.assertEqual(c.get(path+"?spec=druid_balance").status_code,404)

    def test_background_legendary_release_gate_blocks_saved_selection(self):
        import os
        import dashboard_layout
        from armory_refresh import refresh_once
        self.tracker_fixture()
        self.activate(2)
        with connect() as db:
            dashboard_layout.save(db,2,{"legendary_selection":{"guild":"g1","names":["Main"]}})
            db.execute("DELETE FROM portal_config WHERE name='armory_refresh_tick'")
        self.addCleanup(self.clear_armory_tick)
        with patch("armory_refresh.configured_for",return_value=True),patch("armory_refresh.refresh_roster",return_value="fresh"),patch("armory_refresh.section_data") as fetch,patch("armory_refresh.equipment"),patch("recipe_assets.refresh_recipe_products"),patch.dict(os.environ,{"GUILDWATCH_HISTORY_BACKGROUND":"0"}):
            refresh_once(connect)
            self.assertFalse(any(x.args[3]=="quests/completed" for x in fetch.call_args_list))

    @patch("quest_tracker.LEGENDARY_READY",True)
    @patch("quest_tracker.ATTUNEMENT_READY",True)
    def test_background_legendary_selection_stops_after_rank_revocation(self):
        import os
        import dashboard_layout
        from armory_refresh import refresh_once
        self.tracker_fixture()
        self.activate(2)
        with connect() as db:
            dashboard_layout.save(db,2,{"legendary_selection":{"guild":"g1","names":["Main"]}})
            db.execute("DELETE FROM portal_config WHERE name='armory_refresh_tick'")
        self.addCleanup(self.clear_armory_tick)
        with patch("armory_refresh.configured_for",return_value=True),patch("armory_refresh.refresh_roster",return_value="fresh"),patch("armory_refresh.section_data") as fetch,patch("armory_refresh.equipment"),patch("recipe_assets.refresh_recipe_products"),patch.dict(os.environ,{"GUILDWATCH_HISTORY_BACKGROUND":"0"}):
            refresh_once(connect)
            self.assertEqual([x.args[2] for x in fetch.call_args_list if x.args[3]=="quests/completed"],["Main"])
            fetch.reset_mock()
            with connect() as db:
                rank_permissions.save(db,"g1",1,self.values(0))
                db.execute("DELETE FROM portal_config WHERE name='armory_refresh_tick'")
            refresh_once(connect)
            self.assertFalse(any(x.args[3]=="quests/completed" for x in fetch.call_args_list))

    def clear_armory_tick(self):
        with connect() as db:db.execute("DELETE FROM portal_config WHERE name='armory_refresh_tick'")

    def test_warcraft_logs_admin_revocation_during_failed_probe(self):
        from warcraft_logs import config, WarcraftLogsError
        c=app.test_client()
        with c.session_transaction() as s:s["sid"]=fixture_session("leader")
        self.assertEqual(c.get("/settings/admin/warcraft-logs").status_code,200)
        with connect() as db:previous=config(db)
        def revoke(*args,**kwargs):
            with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
            raise WarcraftLogsError("graphql")
        with patch("warcraft_logs.Client.verify_forever",side_effect=revoke):
            self.assertEqual(self.post(c,"/settings/admin/warcraft-logs",wcl_client="fixture-id",wcl_secret="fixture-secret",wcl_report="A"*16,wcl_enabled="1").status_code,403)
        with connect() as db:
            self.assertEqual(config(db),previous)
            self.assertFalse(db.execute("SELECT 1 FROM diagnostic_state WHERE guild_id='g1' AND component='wcl_probe'").fetchone())
        self.assertEqual(c.get("/settings/admin/warcraft-logs").status_code,403)
        self.assertEqual(c.get("/settings/admin/security-audit").status_code,404)

    def test_non_ascii_csrf_is_rejected_without_server_error(self):
        c=self.member_client()
        self.assertEqual(c.post("/dashboard/calendar",data={"csrf":"ä","mode":"all"}).status_code,400)

    def test_visibility_delegation_does_not_grant_owner_or_admin_rights(self):
        values=self.values()
        for rank in (1,3):values[rank,"guild_visibility"]=1
        with connect() as db:rank_permissions.save(db,"g1",0,values)
        c=self.member_client()
        self.assertEqual(c.get("/settings/guild").status_code,200)
        self.assertEqual(self.post(c,"/settings/guild",visibility="private",timezone="UTC").status_code,404)
        for rank in (1,3):values[rank,"guild_visibility"]=2
        with connect() as db:
            rank_permissions.save(db,"g1",1,values)
            previous=db.execute("SELECT timezone FROM guilds WHERE id='g1'").fetchone()[0]
        self.assertEqual(self.post(c,"/settings/guild",visibility="private",timezone="Pacific/Honolulu").status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT visibility,timezone FROM guilds WHERE id='g1'").fetchone(),("private",previous))
        self.assertEqual(c.get("/settings/roles").status_code,404)
        self.assertEqual(c.get("/settings/admin/modules").status_code,403)
        self.assertEqual(self.post(c,"/settings/admin/modules",confirm="modules").status_code,403)
        self.assertEqual(c.get("/settings/guild/access").status_code,404)

    def test_discord_binding_changed_during_channel_validation_rejects_write(self):
        c=app.test_client()
        with c.session_transaction() as s:s["sid"]=fixture_session("leader")
        c.get("/dashboard")
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('discord_oauth',%s)",(json.dumps(dict(client=SERVER,secret="fixture-secret",token="fixture-token",enabled=True,membership=True)),))
        def catalog(*args,**kwargs):
            with connect() as db:db.execute("UPDATE discord_config SET server_id='423456789012345678' WHERE guild_id='g1'")
            return dict(servers=[],channels=[dict(id=CHANNEL,name="fixture")],error=False)
        with patch("discord_oauth.catalog",side_effect=catalog):
            self.assertEqual(self.post(c,"/settings/guild/discord",news_channel=CHANNEL,enabled="1").status_code,409)
        with connect() as db:
            self.assertEqual(db.execute("SELECT news_channel FROM discord_config WHERE guild_id='g1'").fetchone()[0],"")
            db.execute("DELETE FROM portal_config WHERE name='discord_oauth'")

    def test_malformed_asset_signature_returns_not_found(self):
        self.assertEqual(app.test_client().get("/assets/armory/eu/item/42/"+("ä"*64)).status_code,404)

    def test_dashboard_rechecks_revoked_session_after_request_initialization(self):
        from flask import request, session
        c=self.member_client()
        self.assertEqual(c.get("/dashboard").status_code,200)
        def revoke_after_initialization():
            if request.endpoint=="portal.dashboard":
                with connect() as db:
                    begin_raid_write(db)
                    db.execute("DELETE FROM web_sessions WHERE digest=%s",(sha256(session["sid"].encode()).hexdigest(),))
        hooks=app.before_request_funcs[None]
        hooks.append(revoke_after_initialization)
        try:
            self.assertEqual(c.get("/dashboard").status_code,403)
        finally:
            hooks.remove(revoke_after_initialization)
        self.assertEqual(c.get("/dashboard").status_code,403)

    def test_visibility_delegate_can_restore_hidden_web_events_without_private_details(self):
        values=self.values()
        for rank in (1,3):
            values[rank,"events_read"]=1
            values[rank,"events_visibility"]=1
        with connect() as db:
            rank_permissions.save(db,"g1",0,values)
            row=db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()
            payload=json.loads(row[0])
            payload["events"].append(dict(id="web-hidden",source="web",revision=1,title="Hidden web event",startTime="2099-12-12T20:00:00",eventType="raid",description="Private description fixture",participantsComplete=True,participants=[dict(name="Private participant fixture",status=6)]))
            db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(payload),))
            db.execute("INSERT INTO hidden_events VALUES ('g1','web-hidden')")
        c=self.member_client()
        path="/settings/guild/events"
        response=c.get(path)
        self.assertEqual(response.status_code,200)
        self.assertIn("Hidden web event",response.text)
        self.assertNotIn("Secret raid",response.text)
        self.assertNotIn("Private description fixture",response.text)
        self.assertNotIn("Private participant fixture",response.text)
        self.assertNotIn("Hidden web event",c.get("/guild").text)
        self.assertEqual(self.post(c,"/guild/event-visibility",event_id="web-hidden",hidden="0").status_code,404)
        for rank in (1,3):values[rank,"events_visibility"]=2
        with connect() as db:rank_permissions.save(db,"g1",1,values)
        self.assertEqual(self.post(c,"/guild/event-visibility",event_id="web-hidden",hidden="0").status_code,302)
        self.assertIn("Hidden web event",c.get("/guild").text)
        self.assertEqual(self.post(c,"/guild/event-visibility",event_id="1",hidden="1").status_code,404)

    def test_activation_preflight_reports_default_impact_without_mutation(self):
        import runpy
        from pathlib import Path
        inventory=runpy.run_path(str(Path(__file__).resolve().parents[1]/"scripts/rank-permission-preflight.py"))["inventory"]
        fixture_session("leader")
        with connect() as db:
            db.execute("INSERT INTO guild_roles VALUES ('g1',2,'raid_leader')")
            db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','fixture-calendar-digest','calendar','fixture',%s)",(self.now,))
        with connect() as db:
            report=inventory(db)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(report["revision"],0)
            self.assertTrue(report["roster_fresh_and_valid"])
            self.assertEqual(report["observed_rank_numbers"],[1,3])
            self.assertEqual(report["counts"]["legacy_members"],1)
            self.assertEqual(report["counts"]["legacy_members_without_template_signup_grant"],1)
            self.assertEqual(report["counts"]["legacy_raid_delegates_losing_any_write"],1)
            self.assertEqual(report["accounts_with_template_grant"]["events_read"],1)
            self.assertEqual(report["calendar"]["active_shared_calendar_keys"],1)
            self.assertFalse(report["activation_authorized"])
            self.assertNotIn("fixture-calendar-digest",json.dumps(report))
            self.assertNotIn("fixture-member",json.dumps(report))
        with connect() as db:
            self.assertEqual(rank_permissions.revision(db,"g1"),0)
            self.assertEqual(db.execute("SELECT count(*) FROM rank_permissions WHERE guild_id='g1'").fetchone()[0],0)
            db.execute("UPDATE bnet_rosters SET fetched=0 WHERE guild_id='g1'")
        with connect() as db:
            report=inventory(db)
            self.assertIn("fresh_authoritative_roster_required",report["blockers"])
            self.assertFalse(report["activation_authorized"])

    def test_review_exact_matrix_and_server_confirmation(self):
        import rank_activation as activation
        sid=fixture_session("leader")
        values=self.values()
        for rank in (1,3):
            values[rank,"events_read"]=1
            values[rank,"events_signup"]=2
        with connect() as db:
            db.execute("INSERT INTO guild_roles VALUES ('g1',2,'raid_leader')")
        with connect() as db:
            begin_consistent_read(db)
            review,token=activation.reviewed(db,"g1",sid,app.secret_key,0,values)
            self.assertTrue(token)
            self.assertEqual(review["permissions"]["events_signup"]["after"],1)
            self.assertEqual(review["permissions"]["events_edit"]["lost"],1)
            self.assertFalse(review["activation_authorized"])
            self.assertNotIn("fixture-member",json.dumps(review))
        other=fixture_session("leader")
        altered=dict(values)
        altered[1,"events_read"]=0
        for session_id,matrix,proof,confirmation in (
                (sid,values,token,[]),(sid,values,token,["1","1"]),
                (sid,values,"forged",["1"]),(sid,altered,token,["1"]),
                (other,values,token,["1"])):
            with self.assertRaises((ValueError,RuntimeError)):
                with connect() as db:
                    activation.commit_review(db,"g1",session_id,app.secret_key,0,matrix,proof,confirmation)
        with connect() as db:
            self.assertEqual(rank_permissions.revision(db,"g1"),0)
            self.assertEqual(db.execute("SELECT count(*) FROM rank_policy_rollback").fetchone()[0],0)
            self.assertEqual(activation.commit_review(db,"g1",sid,app.secret_key,0,values,token,["1"]),1)
        with self.assertRaises(RuntimeError):
            with connect() as db:activation.commit_review(db,"g1",sid,app.secret_key,0,values,token,["1"])
        with connect() as db:
            self.assertTrue(rank_permissions.allows(db,"g1",2,"events_signup",2))
            self.assertFalse(rank_permissions.publication_allowed(db,"g1","events_read"))

    def test_review_invalidates_changed_roster_and_expired_proof(self):
        import rank_activation as activation
        sid=fixture_session("leader")
        values=self.values(1)
        with connect() as db:
            begin_consistent_read(db)
            _,token=activation.reviewed(db,"g1",sid,app.secret_key,0,values)
        with connect() as db:
            db.execute("UPDATE bnet_rosters SET fetched=fetched-1 WHERE guild_id='g1'")
        with self.assertRaises(RuntimeError):
            with connect() as db:activation.commit_review(db,"g1",sid,app.secret_key,0,values,token,["1"])
        with connect() as db:
            begin_consistent_read(db)
            _,token=activation.reviewed(db,"g1",sid,app.secret_key,0,values)
        with patch("rank_activation.TTL",-1):
            with self.assertRaises(ValueError):
                with connect() as db:activation.commit_review(db,"g1",sid,app.secret_key,0,values,token,["1"])
        with connect() as db:
            db.execute("DELETE FROM web_sessions WHERE digest=%s",(sha256(sid.encode()).hexdigest(),))
        with self.assertRaises(PermissionError):
            with connect() as db:activation.commit_review(db,"g1",sid,app.secret_key,0,values,token,["1"])

    def test_reviewed_first_save_serializes_concurrent_confirmation(self):
        import rank_activation as activation
        from threading import Barrier
        sid=fixture_session("leader")
        values=self.values(1)
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_preferences',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps({"calendar_ranks":[1]}),))
        with connect() as db:
            begin_consistent_read(db)
            review,token=activation.reviewed(db,"g1",sid,app.secret_key,0,values)
            self.assertEqual(review["counts"]["legacy_delegates"],1)
            self.assertEqual(review["counts"]["delegates_losing_write"],1)
        gate=Barrier(2,timeout=10)
        def contender():
            gate.wait()
            try:
                with connect() as db:
                    return activation.commit_review(db,"g1",sid,app.secret_key,0,values,token,["1"])
            except RuntimeError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(contender) for _ in range(2)]
            self.assertCountEqual([future.result(timeout=20) for future in futures],[1,None])
        with connect() as db:
            self.assertEqual(rank_permissions.revision(db,"g1"),1)
            self.assertEqual(db.execute("SELECT applied_revision,previous_revision FROM rank_policy_rollback WHERE guild_id='g1'").fetchone(),(1,0))
            self.assertEqual(db.execute("SELECT count(*) FROM security_audit WHERE action='rank.permissions.reviewed_save'").fetchone()[0],1)

    def test_reviewed_forward_rollback_preserves_business_data_and_revision(self):
        import rank_activation as activation
        sid=fixture_session("leader")
        def apply(expected,values,mode="apply"):
            with connect() as db:
                begin_consistent_read(db)
                review,token=activation.reviewed(db,"g1",sid,app.secret_key,expected,values,mode)
            self.assertTrue(token)
            with connect() as db:
                result=activation.commit_review(db,"g1",sid,app.secret_key,expected,values,token,["1"],mode)
            return result,review
        self.assertEqual(apply(0,self.values(2))[0],1)
        with connect() as db:
            db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','rollback-fixture','calendar','fixture',%s)",(self.now,))
            db.execute("INSERT INTO guild_roles VALUES ('g1',2,'raid_leader')")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-rollback',2,'main','Main','T',6,'')")
        result,review=apply(1,{},"rollback")
        self.assertEqual(result,2)
        self.assertEqual(review["rollback_kind"],"deny_all_nonprivileged")
        with connect() as db:
            self.assertEqual(rank_permissions.revision(db,"g1"),2)
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_read"))
            self.assertTrue(rank_permissions.allows(db,"g1",1,"events_read"))
            self.assertFalse(rank_permissions.publication_allowed(db,"g1","events_read"))
            self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM guild_keys WHERE digest='rollback-fixture'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT user_id,status FROM event_signups WHERE guild_id='g1' AND event_id='web-rollback'").fetchone(),(2,6))
            self.assertEqual(db.execute("SELECT count(*) FROM guild_roles WHERE guild_id='g1'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM rank_policy_rollback").fetchone()[0],0)
        self.assertEqual(apply(2,self.values(1))[0],3)
        self.assertEqual(apply(3,self.values(2))[0],4)
        result,review=apply(4,{},"rollback")
        self.assertEqual(result,5)
        self.assertEqual(review["rollback_kind"],"previous_rank_policy")
        with connect() as db:
            self.assertEqual(rank_permissions.matrix(db,"g1"),self.values(1))
            self.assertEqual(db.execute("SELECT count(*) FROM rank_policy_rollback").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM security_audit WHERE action='rank.permissions.rollback'").fetchone()[0],2)

    def test_locked_preview_http_owner_csrf_and_rollback(self):
        import rank_activation as activation
        import re
        sid=fixture_session("leader")
        c=app.test_client()
        with c.session_transaction() as s:s["sid"]=sid
        c.get("/settings/roles")
        values={("perm_%s_%s"%(rank,key)):str(value) for (rank,key),value in self.values(2).items()}
        path="/settings/roles/permissions"
        self.assertEqual(c.post(path+"/preview",data=dict(revision="0",**values)).status_code,400)
        member=self.member_client()
        self.assertEqual(self.post(member,path+"/preview",revision="0",**values).status_code,404)
        response=self.post(c,path+"/preview",revision="0",mode="apply",**values)
        self.assertEqual(response.status_code,200)
        self.assertIn("Migrationsvorschau",response.text)
        self.assertRegex(response.text,r'<input\b[^>]*name="confirm_migration"[^>]*\bdisabled\b')
        self.assertRegex(response.text,r'<button\b[^>]*type="submit"[^>]*\bdisabled\b')
        token=re.search(r'name="review_token" value="([^"]+)"',response.text).group(1)
        self.assertEqual(self.post(c,path,revision="0",review_token=token,confirm_migration="1",**values).status_code,409)
        with connect() as db:
            self.assertEqual(rank_permissions.revision(db,"g1"),0)
            self.assertEqual(db.execute("SELECT count(*) FROM rank_policy_rollback").fetchone()[0],0)
            activation.commit_review(db,"g1",sid,app.secret_key,0,self.values(2),token,["1"])
        response=self.post(c,path+"/preview",revision="1",mode="rollback")
        self.assertEqual(response.status_code,200)
        self.assertIn("Rollback-Vorschau",response.text)
        self.assertRegex(response.text,r'<input\b[^>]*name="confirm_migration"[^>]*\bdisabled\b')
        self.assertRegex(response.text,r'<button\b[^>]*type="submit"[^>]*\bdisabled\b')
        token=re.search(r'name="review_token" value="([^"]+)"',response.text).group(1)
        self.assertEqual(self.post(c,path+"/rollback",revision="1",review_token=token,confirm_migration="1").status_code,409)
        with connect() as db:self.assertEqual(rank_permissions.revision(db,"g1"),1)

    def test_http_activation_stays_locked(self):
        c=app.test_client()
        with c.session_transaction() as s:s["sid"]=fixture_session("leader")
        c.get("/settings/roles")
        values={"perm_%s_%s"%(rank,key):str(value) for (rank,key),value in self.values(2).items()}
        self.assertEqual(self.post(c,"/settings/roles/permissions",revision="0",confirm_migration="1",**values).status_code,409)
        with connect() as db:self.assertEqual(rank_permissions.revision(db,"g1"),0)

    def test_api_authorization_and_projection_share_snapshot(self):
        self.activate(2)
        c=self.member_client()
        path="/api/v1/guilds/g1/events"
        self.assertEqual(c.get(path).status_code,200)
        import portal
        original=portal.snapshot_payload
        revoked=Event()
        def revoke_during_projection(*args,**kwargs):
            if not revoked.is_set():
                with connect() as other:
                    rank_permissions.save(other,"g1",1,self.values(0))
                revoked.set()
            return original(*args,**kwargs)
        with patch("portal.snapshot_payload",side_effect=revoke_during_projection):
            response=c.get(path)
        self.assertTrue(revoked.is_set())
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json["events"][0]["title"],"Secret raid")
        self.assertEqual(c.get(path).status_code,404)
        self.assertFalse(any(s["guildId"]=="g1" for s in c.get("/api/v1/events").json["snapshots"]))

    def test_emergency_rollback_during_roster_outage_is_deny_only(self):
        import rank_activation as activation
        sid=fixture_session("leader")
        def review(expected,values,mode="apply"):
            with connect() as db:
                begin_consistent_read(db)
                return activation.reviewed(db,"g1",sid,app.secret_key,expected,values,mode)
        def commit(expected,values,token,mode="apply"):
            with connect() as db:
                return activation.commit_review(db,"g1",sid,app.secret_key,expected,values,token,["1"],mode)
        self.assertEqual(commit(0,self.values(2),review(0,self.values(2))[1]),1)
        self.assertEqual(commit(1,self.values(1),review(1,self.values(1))[1]),2)
        healthy,old_token=review(2,{},"rollback")
        self.assertEqual(healthy["rollback_kind"],"previous_rank_policy")
        self.assertTrue(old_token)
        for enabled,fetched,payload in (
                (1,0,json.dumps(self.people)),
                (1,self.now+3600,json.dumps(self.people)),
                (1,self.now,"{}"),
                (1,self.now,"{"),
                (0,self.now,json.dumps(self.people))):
            with self.subTest(enabled=enabled,fetched=fetched,payload=payload):
                with connect() as db:
                    db.execute("UPDATE bnet_rosters SET enabled=%s,fetched=%s,payload=%s WHERE guild_id='g1'",
                               (enabled,fetched,payload))
                result,token=review(2,{},"rollback")
                self.assertEqual(result["rollback_kind"],"emergency_deny_all")
                self.assertTrue(result["roster_unavailable"])
                self.assertTrue(token)
                self.assertTrue(result["matrix"])
                self.assertTrue(all(v==0 for _,_,v in result["matrix"]))
                self.assertFalse(review(2,self.values(2))[1])
        with connect() as db:
            db.execute("DELETE FROM bnet_rosters WHERE guild_id='g1'")
            db.execute("INSERT INTO event_signups VALUES ('g1','web-emergency',2,'main','Main','T',6,'')")
        result,token=review(2,{},"rollback")
        self.assertTrue(token)
        self.assertEqual(result["rollback_kind"],"emergency_deny_all")
        with self.assertRaises(RuntimeError):commit(2,{},old_token,"rollback")
        c=app.test_client()
        with c.session_transaction() as session:session["sid"]=sid
        c.get("/settings/roles")
        path="/settings/roles/permissions"
        self.assertEqual(self.post(c,path+"/preview",revision="2",mode="rollback").status_code,200)
        self.assertEqual(self.post(c,path+"/rollback",revision="2",review_token=token,confirm_migration="1").status_code,409)
        # Re-review after the host roster changes; the previous emergency proof
        # must not silently restore the old write grants after recovery.
        with connect() as db:
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",(self.now,json.dumps(self.people)))
        with self.assertRaises(RuntimeError):commit(2,{},token,"rollback")
        with connect() as db:
            db.execute("UPDATE bnet_rosters SET fetched=0 WHERE guild_id='g1'")
        _,token=review(2,{},"rollback")
        self.assertEqual(commit(2,{},token,"rollback"),3)
        with self.assertRaises(RuntimeError):commit(2,{},token,"rollback")
        with connect() as db:
            db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(self.now,))
            self.assertEqual(rank_permissions.matrix(db,"g1"),self.values(0))
            self.assertFalse(rank_permissions.allows(db,"g1",2,"events_read"))
            self.assertTrue(rank_permissions.allows(db,"g1",1,"events_read"))
            self.assertFalse(rank_permissions.publication_allowed(db,"g1","events_read"))
            self.assertEqual(db.execute("SELECT status FROM event_signups WHERE event_id='web-emergency'").fetchone()[0],6)
            self.assertEqual(db.execute("SELECT count(*) FROM rank_policy_rollback").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM security_audit WHERE action='rank.permissions.emergency_containment'").fetchone()[0],1)

    def test_private_discord_board_signup_requires_current_account_event_and_policy(self):
        from discord_support import private_raid_board
        from raid_signup import private_discord_choices as choose, private_discord_respond as respond
        from werkzeug.exceptions import HTTPException
        eid="web-private"
        context=(SERVER,ACTOR,"g1",eid)
        self.activate(2)
        with connect() as db:
            db.execute("INSERT INTO bnet_character_classes VALUES (2,'eu',42,'SHAMAN')")
            data=json.loads(db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            data["events"].append(dict(id=eid,source="web",revision=1,title="Private native raid",
                startTime="2099-12-12T20:00:00",eventType="raid",participantsComplete=True,
                participants=[dict(name="Foreign participant",status=6)],capacity=1))
            db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(data),))
        with connect() as db:
            begin_consistent_read(db)
            gid,board=private_raid_board(db,SERVER,ACTOR,self.now)
            self.assertEqual(gid,"g1")
            eligible=[e for e in board if e["can_signup"]]
            self.assertEqual([e["id"] for e in eligible],[eid])
            self.assertNotIn("Foreign participant",json.dumps(board))
            self.assertIsNone(private_raid_board(db,SERVER,"423456789012345678",self.now))
            self.assertFalse(rank_permissions.publication_allowed(db,"g1","events_read"))
        people,old,ticket=choose(connect,*context,1)
        self.assertEqual({p["character_key"] for p in people},{"main","alt"})
        self.assertIsNone(old)
        def submit(proof,ctx=context,revision=1,status="6",key="main"):
            return respond(connect,*ctx,status,key=key,revision=revision,spec="shaman_restoration",ticket=proof)
        for proof,ctx,revision,key in (
                (None,context,1,"main"),
                (ticket,(SERVER,"423456789012345678","g1",eid),1,"main"),
                (ticket,(SERVER,ACTOR,"g2",eid),1,"main"),
                (ticket,("423456789012345678",ACTOR,"g1",eid),1,"main"),
                (ticket,context,2,"main"),
                (ticket,context,1,"foreign")):
            with self.assertRaises(HTTPException):submit(proof,ctx,revision,key=key)
        self.assertEqual(submit(ticket),"6")
        with self.assertRaises(HTTPException):submit(ticket)
        with connect() as db:
            self.assertEqual(db.execute("SELECT user_id,character_key,role,status,spec FROM event_signups WHERE event_id=%s",(eid,)).fetchone(),
                             (2,"main","H",6,"shaman_restoration"))
            self.assertEqual(db.execute("SELECT count(*) FROM discord_raid_posts").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)
        _,old,ticket=choose(connect,*context,1)
        self.assertEqual(old["status"],6)
        self.assertEqual(respond(connect,*context,"8",key="main",revision=1,spec="shaman_restoration",ticket=ticket,note="private-board-note"),"8")
        with self.assertRaises(HTTPException):
            respond(connect,*context,"8",key="main",revision=1,spec="shaman_restoration",ticket=ticket,note="replay")
        _,old,ticket=choose(connect,*context,1)
        self.assertEqual(old["note"],"private-board-note")
        with connect() as db:
            self.assertNotIn("private-board-note",db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            _,board=private_raid_board(db,SERVER,ACTOR,self.now)
            self.assertNotIn("private-board-note",json.dumps(board))
        with connect() as db:rank_permissions.save(db,"g1",1,self.values(2))
        with self.assertRaises(HTTPException):submit(ticket)
        _,_,ticket=choose(connect,*context,1)
        with connect() as db:db.execute("INSERT INTO hidden_events VALUES ('g1',%s)",(eid,))
        with self.assertRaises(HTTPException):submit(ticket)
        with connect() as db:db.execute("DELETE FROM hidden_events WHERE guild_id='g1'")
        _,_,ticket=choose(connect,*context,1)
        with connect() as db:db.execute("INSERT INTO disabled_modules VALUES ('g1','signups')")
        with self.assertRaises(HTTPException):submit(ticket)
        with connect() as db:db.execute("DELETE FROM disabled_modules WHERE guild_id='g1' AND module='signups'")
        _,_,ticket=choose(connect,*context,1)
        self.assertEqual(respond(connect,*context,"remove",revision=1,ticket=ticket),"remove")
        _,_,ticket=choose(connect,*context,1)
        with connect() as db:db.execute("UPDATE bnet_characters SET verified=0 WHERE user_id=2")
        with self.assertRaises(HTTPException):submit(ticket)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM event_signups WHERE event_id=%s",(eid,)).fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM raid_signup_notes WHERE event_id=%s",(eid,)).fetchone()[0],0)
            self.assertIsNone(private_raid_board(db,SERVER,ACTOR,self.now))

    def test_all_ics_modes_rank_revocation_and_cache_policy(self):
        member=self.member_client()
        visitor=app.test_client()
        public="/guild/g1/calendar.ics"
        self.assertIn("no-store",visitor.get(public).headers["Cache-Control"])
        tokens={mode:"fixture-ics-"+mode for mode in ("all","accepted","guild","personal","shared")}
        paths={mode:"/my-calendar/"+tokens[mode]+".ics" for mode in ("all","accepted","guild")}
        paths.update(personal="/personal-calendar/"+tokens["personal"]+".ics",
                     shared="/calendar/"+tokens["shared"]+".ics")
        with connect() as db:
            data=json.loads(db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            data["events"].append(dict(id="declined",title="Declined raid",startTime="2099-12-12T20:00:00",
                eventType="raid",participantsComplete=True,participants=[dict(name="Main",status=2),dict(name="Other",status=6)]))
            db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(data),))
            for mode in ("all","accepted","guild"):
                db.execute("INSERT INTO account_calendars VALUES (%s,2,%s,%s)",
                    (sha256(tokens[mode].encode()).hexdigest(),"guild:g1" if mode=="guild" else mode,self.now))
            db.execute("INSERT INTO personal_feeds VALUES (%s,'g1',2,'Main',%s)",
                (sha256(tokens["personal"].encode()).hexdigest(),self.now))
            db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1',%s,'calendar','fixture',%s)",
                (sha256(tokens["shared"].encode()).hexdigest(),self.now))
        self.assertEqual(visitor.get(paths["guild"]).status_code,404)
        self.assertIn("no-store",visitor.get(paths["shared"]).headers["Cache-Control"])
        self.activate(2)
        for mode in ("all","accepted","guild","personal"):
            response=visitor.get(paths[mode])
            self.assertEqual(response.status_code,200)
            self.assertIn("Secret raid",response.text)
            self.assertIn("no-store",response.headers["Cache-Control"])
            self.assertNotIn("Other",response.text)
            if mode in ("all","guild"):self.assertIn("Declined raid",response.text)
            else:self.assertNotIn("Declined raid",response.text)
        self.assertEqual(visitor.get(public).status_code,404)
        self.assertEqual(visitor.get(paths["shared"]).status_code,404)
        with connect() as db:db.execute("INSERT INTO hidden_events VALUES ('g1','1')")
        for mode in ("all","accepted","guild","personal"):
            self.assertNotIn("Secret raid",visitor.get(paths[mode]).text)
        with connect() as db:
            db.execute("DELETE FROM hidden_events WHERE guild_id='g1'")
            db.execute("UPDATE bnet_rosters SET fetched=0 WHERE guild_id='g1'")
        for mode in ("guild","personal"):self.assertEqual(visitor.get(paths[mode]).status_code,404)
        for mode in ("all","accepted"):self.assertNotIn("Secret raid",visitor.get(paths[mode]).text)
        with connect() as db:db.execute("UPDATE bnet_rosters SET fetched=%s WHERE guild_id='g1'",(self.now,))
        self.assertIn("Secret raid",visitor.get(paths["guild"]).text)
        with connect() as db:db.execute("UPDATE guilds SET calendar=0 WHERE id='g1'")
        for mode in ("guild","personal"):self.assertEqual(visitor.get(paths[mode]).status_code,404)
        for mode in ("all","accepted"):self.assertNotIn("Secret raid",visitor.get(paths[mode]).text)
        with connect() as db:
            db.execute("UPDATE guilds SET calendar=1 WHERE id='g1'")
            rank_permissions.save(db,"g1",1,self.values(0))
        for mode in ("guild","personal"):self.assertEqual(visitor.get(paths[mode]).status_code,404)
        for mode in ("all","accepted"):self.assertNotIn("Secret raid",visitor.get(paths[mode]).text)
        with connect() as db:rank_permissions.save(db,"g1",2,self.values(2))
        for mode in ("all","accepted","guild"):
            self.assertEqual(self.post(member,"/settings/my-characters/calendar/revoke",
                id=sha256(tokens[mode].encode()).hexdigest()).status_code,302)
            self.assertEqual(visitor.get(paths[mode]).status_code,404)
        self.assertEqual(self.post(member,"/settings/account/revoke-calendar",
            id=sha256(tokens["personal"].encode()).hexdigest()).status_code,302)
        self.assertEqual(visitor.get(paths["personal"]).status_code,404)

    def test_guest_adoption_respects_active_rank_and_current_character_proof(self):
        from raid_signup import guest_cleanup
        eid="web-guest-adoption"
        self.activate(0)
        with connect() as db:
            db.execute("INSERT INTO bnet_character_classes VALUES (2,'eu',42,'SHAMAN')")
            data=json.loads(db.execute("SELECT payload FROM snapshots WHERE guild='Guild A'").fetchone()[0])
            data["events"].append(dict(id=eid,source="web",revision=1,title="Existing guest raid",
                startTime="2099-12-12T20:00:00",eventType="raid",participantsComplete=True,
                participants=[]))
            db.execute("UPDATE snapshots SET payload=%s WHERE guild='Guild A'",(json.dumps(data),))
        for index,(level,verified,expected) in enumerate((
                (0,self.now,False),(1,self.now,False),(2,0,False),(2,self.now,True))):
            with self.subTest(level=level,verified=verified):
                with connect() as db:
                    begin_raid_write(db)
                    rank_permissions.save(db,"g1",index+1,self.values(level))
                    db.execute("UPDATE bnet_characters SET verified=%s WHERE user_id=2",(verified,))
                    # Existing guest reservation from before account linking/activation.
                    db.execute("INSERT INTO discord_raid_guests VALUES ('g1',%s,%s,'main','Main','SHAMAN','shaman_restoration','Guest',%s)",
                               (SERVER,ACTOR,self.now))
                    db.execute("INSERT INTO discord_guest_signups VALUES ('g1',%s,%s,%s,'main','Main','SHAMAN','shaman_restoration','H',6,'Guest')",
                               (eid,SERVER,ACTOR))
                    result=guest_cleanup(db,ACTOR,uid=2)
                    self.assertEqual(result,dict(adopted=int(expected),withdrawn=int(not expected)))
                    self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups WHERE event_id=%s",(eid,)).fetchone()[0],0)
                    self.assertEqual(db.execute("SELECT count(*) FROM event_signups WHERE event_id=%s AND user_id=2",(eid,)).fetchone()[0],int(expected))
