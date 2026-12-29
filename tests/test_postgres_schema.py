"""Check native upgrades, startup, constraints and application transactions."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from database import PostgreSQLBackend, apply_postgres_migrations
from postgres_schema import initialize, migration_steps

@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL service required")
class NativeSchemaTests(unittest.TestCase):
    def test_schema_parity_and_constraints(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from psycopg import sql
        import uuid
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "gw_schema_" + uuid.uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                isolated = make_conninfo(dsn, options="-c search_path=" + schema)
                with PostgreSQLBackend(isolated) as backend:
                    apply_postgres_migrations(backend, migration_steps()[:1])
                    with backend.connect() as db:
                        db.execute("INSERT INTO portal_config VALUES ('upgrade-fixture', 'preserved')")
                    # Upgrade a deployed access-link schema before applying rank permissions.
                    apply_postgres_migrations(backend, migration_steps()[:4])
                    with backend.connect() as db:
                        db.execute("INSERT INTO guilds(id,realm,name) VALUES ('upgrade-g','realm','Upgrade fixture')")
                        db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created,expires,max_uses,use_count,closed) VALUES ('upgrade-g','upgrade-digest','viewer','Existing invite',1,9999999999,5,2,1)")
                    # Upgrade an already-deployed raid-notes v7 schema to recipe activity v8.
                    apply_postgres_migrations(backend, migration_steps()[:7])
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT version FROM guildwatch_schema_versions ORDER BY version").fetchall(), [(1,), (2,), (3,), (4,), (5,), (6,), (7,)])
                        self.assertIsNone(db.execute("SELECT to_regclass('recipe_activity_baseline')").fetchone()[0])
                        note_uid = db.execute("INSERT INTO users(username,password) VALUES ('UpgradeNotes','') RETURNING id").fetchone()[0]
                        db.execute("INSERT INTO event_signups(guild_id,event_id,user_id,character_key,name,role,status) VALUES ('upgrade-g','event',%s,'key','Character','R',8)", (note_uid,))
                        db.execute("INSERT INTO raid_signup_notes(guild_id,event_id,user_id,note) VALUES ('upgrade-g','event',%s,'Private upgrade fixture')", (note_uid,))
                    apply_postgres_migrations(backend, migration_steps()[:8])
                    with backend.connect() as db:
                        db.execute("INSERT INTO bnet_identity VALUES ('upgrade-subject',%s)", (note_uid,))
                        db.execute("INSERT INTO web_sessions VALUES ('upgrade-session',%s,9999999999,1,'upgrade-credential')", (note_uid,))
                        db.execute("INSERT INTO bnet_recovery VALUES (%s,'legacy-token',9999999999)", (note_uid,))
                        for mode in ("recover", "login", "refresh", "setup", "delete"):
                            db.execute("INSERT INTO bnet_auth_flow VALUES (%s,%s,%s,9999999999)",
                                       (mode,mode,json.dumps(dict(mode=mode))))
                    initialize(backend)
                    initialize(backend)
                    with backend.connect() as db:
                        self.assertIsNone(db.execute("SELECT to_regclass('bnet_recovery')").fetchone()[0])
                        self.assertEqual(db.execute("SELECT binding FROM bnet_auth_flow ORDER BY binding").fetchall(),
                                         [("delete",), ("login",), ("refresh",), ("setup",)])
                        self.assertEqual(db.execute("SELECT user_id FROM bnet_identity WHERE subject='upgrade-subject'").fetchone()[0],note_uid)
                        self.assertEqual(db.execute("SELECT user_id FROM web_sessions WHERE digest='upgrade-session'").fetchone()[0],note_uid)

                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT note FROM raid_signup_notes WHERE user_id=%s", (note_uid,)).fetchone(), ("Private upgrade fixture",))
                        self.assertEqual(db.execute("SELECT count(*) FROM recipe_activity_baseline").fetchone()[0], 0)
                        self.assertEqual(db.execute("SELECT count(*) FROM recipe_activity_events").fetchone()[0], 0)
                        db.execute("DELETE FROM event_signups WHERE user_id=%s", (note_uid,))
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_signup_notes WHERE user_id=%s", (note_uid,)).fetchone()[0], 0)
                        db.execute("DELETE FROM users WHERE id=%s", (note_uid,))
                        self.assertEqual(db.execute("SELECT expires,max_uses,use_count,closed FROM guild_keys WHERE guild_id='upgrade-g'").fetchone(),(9999999999,5,2,1))
                        self.assertEqual(db.execute("SELECT count(*) FROM rank_permission_revisions").fetchone()[0],0)
                        db.execute("DELETE FROM guild_keys WHERE guild_id='upgrade-g'")
                        db.execute("DELETE FROM guilds WHERE id='upgrade-g'")
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT value FROM portal_config WHERE name='upgrade-fixture'").fetchone()[0], 'preserved')
                    with backend.connect() as db:
                        tables = {r[0] for r in db.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema() AND table_type='BASE TABLE'")}
                        self.assertTrue({"site_binary_config", "worker_jobs", "guildwatch_schema_versions",
                                         "snapshots", "users", "event_signups", "discord_config",
                                         "raid_assignment_stages", "raid_assignment_raids",
                                         "raid_assignment_profiles", "raid_assignment_profile_requirements",
                                         "raid_assignment_tasks", "raid_assignment_task_members"} <= tables)
                        ah_tables = {"ah_snapshots", "ah_prices", "ah_tasks", "ah_ai_usage",
                                     "ah_analyses", "ah_item_jobs", "ah_news", "ah_news_reviews",
                                     "ah_events", "ah_event_checks", "ah_item_metadata",
                                     "ah_item_visual_metadata", "ah_recipe_quotes", "ah_news_deltas",
                                     "ah_schema_versions"}
                        self.assertEqual({name for name in tables if name.startswith("ah_")}, ah_tables)
                        self.assertEqual(len(tables - ah_tables), 92)
                        self.assertEqual(db.execute("SELECT version FROM ah_schema_versions").fetchall(), [(1,)])
                        self.assertEqual(db.execute("""SELECT data_type FROM information_schema.columns
                            WHERE table_schema=current_schema() AND table_name='site_binary_config'
                            AND column_name='value'""").fetchone(), ("bytea",))
                        self.assertFalse(db.execute("""SELECT 1 FROM pg_constraint c
                            JOIN pg_namespace n ON n.oid=c.connamespace
                            WHERE n.nspname=current_schema() AND NOT c.convalidated""").fetchall())
                        self.assertFalse(db.execute("""SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
                            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema()
                            AND NOT i.indisvalid""").fetchall())
                        identities = set(db.execute("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema=current_schema() AND is_identity='YES'").fetchall())
                        self.assertEqual(identities, {("users","id"),("guild_keys","id"),("security_audit","id")})
                        uid = db.execute("INSERT INTO users(username,password) VALUES ('Fixture','') RETURNING id").fetchone()[0]
                        self.assertGreater(uid, 0)
                    with self.assertRaises(psycopg.errors.UniqueViolation):
                        with backend.connect() as db:
                            db.execute("INSERT INTO users(username,password) VALUES ('fixture','')")
                    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                        with backend.connect() as db:
                            db.execute("INSERT INTO user_languages(user_id) VALUES (-1)")
                    with backend.connect() as db:
                        db.execute("INSERT INTO user_languages(user_id) VALUES (%s)", (uid,))
                        db.execute("DELETE FROM users WHERE id=%s", (uid,))
                        self.assertEqual(db.execute("SELECT count(*) FROM user_languages").fetchone()[0], 0)
                        self.assertEqual(db.execute("SELECT version FROM guildwatch_schema_versions ORDER BY version").fetchall(), [(1,), (2,), (3,), (4,), (5,), (6,), (7,), (8,), (9,), (10,), (11,)])
                    from raid_signup import issue_dialog, consume_dialog
                    from security import quota, audit
                    from werkzeug.exceptions import Conflict, RequestEntityTooLarge
                    with backend.connect() as db:
                        db.execute("INSERT INTO guilds(id,realm,name) VALUES ('g','realm','guild')")
                        db.execute("INSERT INTO snapshots VALUES ('realm','guild',1,%s)", ("ä",))
                        quota(db, "g", 2)
                        audit(db, None, "test", "g")
                        first = issue_dialog(db, "g", "e", "s", "c", "m", "d", None, 1)
                        second = issue_dialog(db, "g", "e", "s", "c", "m", "d", None, 1)
                    with self.assertRaises(RequestEntityTooLarge):
                        with backend.connect() as db:
                            quota(db, "g", 1)
                    with self.assertRaises(Conflict):
                        with backend.connect() as db:
                            consume_dialog(db, "g", "e", "s", "c", "m", "d", None, 1, first)
                    with backend.connect() as db:
                        consume_dialog(db, "g", "e", "s", "c", "m", "d", None, 1, second)
                    with self.assertRaises(Conflict):
                        with backend.connect() as db:
                            consume_dialog(db, "g", "e", "s", "c", "m", "d", None, 1, second)
                    with backend.connect() as db:
                        db.execute("INSERT INTO discord_raid_guests VALUES ('g','s','d','key','Name','mage','fire','Guest',1)")
                        db.execute("INSERT INTO discord_guest_signups VALUES ('g','e','s','d','key','Name','mage','fire','R',6,'Guest')")
                        db.execute("INSERT INTO raid_plans(guild_id,event_id) VALUES ('g','e')")
                        db.execute("INSERT INTO raid_guest_plan_positions VALUES ('g','e','draft','s','d',1,'fire','R')")
                        db.execute("DELETE FROM discord_raid_guests WHERE guild_id='g'")
                        self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0], 0)
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_guest_plan_positions").fetchone()[0], 0)
                    # Two independent pooled connections race the actual series generator.
                    import datetime as dt
                    from concurrent.futures import ThreadPoolExecutor
                    from threading import Barrier
                    from raid_series import materialize
                    from database import named_rows
                    from raid_signup import issue_dialog, consume_dialog
                    now = dt.datetime(2030, 1, 1, 12)
                    with backend.connect() as db:
                        db.execute("UPDATE snapshots SET payload=%s WHERE realm='realm' AND guild='guild'", (json.dumps({"events": []}),))
                        db.execute("""INSERT INTO raid_series(guild_id,id,seed_id,anchor,weeks,template)
                            VALUES ('g','series','seed','2030-01-02T20:00',1,'{}')""")
                    barrier = Barrier(2)
                    def generate():
                        with backend.connect() as db:
                            named_rows(db)
                            obj = db.execute("SELECT * FROM guilds WHERE id='g'").fetchone()
                            barrier.wait(timeout=10)
                            return materialize(db, obj, now)
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        futures = [pool.submit(generate) for _ in range(2)]
                        self.assertEqual(sorted(f.result(timeout=20) for f in futures), [0, 1])
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_series_occurrences").fetchone()[0], 1)
                        self.assertEqual(len(json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"]), 1)
                        ticket = issue_dialog(db, "g", "e", "s", "c", "m", "d", None, 1)
                    barrier = Barrier(2)
                    def consume():
                        try:
                            with backend.connect() as db:
                                barrier.wait(timeout=10)
                                consume_dialog(db, "g", "e", "s", "c", "m", "d", None, 1, ticket)
                            return True
                        except Conflict:
                            return False
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        futures = [pool.submit(consume) for _ in range(2)]
                        self.assertEqual(sorted(f.result(timeout=20) for f in futures), [False, True])
                    # Actual web signup and Discord guest signup contend for one slot.
                    from raid_signup import respond, guest_respond, guest_plan_key
                    import raid_plan
                    from characters import SELECTABLE_SPECS
                    spec = next(k for k,v in SELECTABLE_SPECS.items() if v["roles"] == "R")
                    server, channel, message = "123456789012345671", "123456789012345672", "123456789012345673"
                    guest1, guest2 = "123456789012345674", "123456789012345675"
                    event = dict(id="web-race", source="web", revision=1, startTime="2099-01-01T20:00:00",
                                 capacity=1, roleLimits={}, participants=[])
                    with backend.connect() as db:
                        uid = db.execute("INSERT INTO users(username,password,admin) VALUES ('Member','',1) RETURNING id").fetchone()[0]
                        db.execute("UPDATE guilds SET approved=1 WHERE id='g'")
                        db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
                        db.execute("INSERT INTO character_claims VALUES ('g','member',%s,'Member')", (uid,))
                        db.execute("INSERT INTO discord_config(guild_id,server_id,raid_channel,enabled) VALUES ('g',%s,%s,1)", (server,channel))
                        db.execute("INSERT INTO discord_raid_posts VALUES ('g','web-race',%s,%s,%s,'1:fixture')", (server,channel,message))
                        db.execute("UPDATE snapshots SET payload=%s WHERE realm='realm' AND guild='guild'", (json.dumps({"events":[event]}),))
                    def race(*jobs):
                        gate = Barrier(len(jobs))
                        def run(job):
                            gate.wait(timeout=10)
                            try:
                                return job()
                            except Conflict:
                                return "conflict"
                        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                            futures = [pool.submit(run, job) for job in jobs]
                            return [f.result(timeout=20) for f in futures]
                    def member():
                        with backend.connect() as db:
                            return respond(db,"g","web-race",uid,1,"member","R","6")
                    def guest(actor, name):
                        return guest_respond(backend.connect,server,channel,message,actor,"6",revision=1,name=name,spec=spec)
                    self.assertEqual(sorted(race(member,lambda: guest(guest1,"Guest"))), ["5","6"])
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM event_signups WHERE event_id='web-race'").fetchone()[0],1)
                        self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups WHERE event_id='web-race'").fetchone()[0],1)
                        payload = json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])
                        self.assertEqual(sorted(p["status"] for p in payload["events"][0]["participants"]),[5,6])

                    outcomes = race(lambda: guest(guest1,"Guest"),lambda: guest(guest2,"Guest"))
                    self.assertEqual(outcomes[1],"conflict")
                    self.assertIn(outcomes[0],("5","6"))
                    with backend.connect() as db:
                        answers=raid_plan.signups(db,"g","web-race")
                        form={"revision":"0","source":raid_plan.signature(event,answers),"confirm":"1",
                              "position_"+str(uid):"1"}
                    def publish():
                        with backend.connect() as db:
                            raid_plan.save(db,"g",event,answers,form,"publish")
                        return "published"
                    self.assertEqual(sorted(race(publish,publish)),["conflict","published"])
                    with backend.connect() as db:
                        self.assertEqual(raid_plan.head(db,"g","web-race")["revision"],1)
                        self.assertEqual(len(raid_plan.positions(db,"g","web-race","published")),1)
                    # OAuth flows must be bound to the correct browser/account and consumed once.
                    from database import consume_bnet_flow
                    from discord_oauth import consume_flow
                    from bnet_auth import new_user
                    with backend.connect() as db:
                        first_user=new_user(db,"subject-one","OAuthFixture")
                        second_user=new_user(db,"subject-two","oauthfixture")
                        self.assertNotEqual(first_user,second_user)
                        db.execute("INSERT INTO bnet_auth_flow VALUES ('binding','state','{}',9999999999)")
                        db.execute("INSERT INTO discord_oauth_flows VALUES ('state','sid','subject-one','verifier','fingerprint',9999999999)")
                    with backend.connect() as db:
                        self.assertIsNone(consume_bnet_flow(db,"binding","wrong",1))
                        self.assertIsNone(consume_flow(db,"state","wrong","subject-one","fingerprint",1))
                        self.assertIsNone(consume_flow(db,"state","sid","subject-two","fingerprint",1))
                        self.assertIsNone(consume_flow(db,"state","sid","subject-one","wrong",1))
                    def bnet_consume():
                        with backend.connect() as db:
                            return consume_bnet_flow(db,"binding","state",1) is not None
                    def discord_consume():
                        with backend.connect() as db:
                            return consume_flow(db,"state","sid","subject-one","fingerprint",1) is not None
                    self.assertEqual(sorted(race(bnet_consume,bnet_consume)),[False,True])
                    self.assertEqual(sorted(race(discord_consume,discord_consume)),[False,True])
                    # Bootstrap is repeatable and stable across independent connections.
                    from postgres_schema import bootstrap_portal
                    from blizzard_config import save, settings
                    def bootstrap():
                        with backend.connect() as db:
                            return bootstrap_portal(db)
                    secrets_seen=race(bootstrap,bootstrap)
                    self.assertEqual(secrets_seen[0],secrets_seen[1])
                    self.assertEqual(len(secrets_seen[0]),64)
                    with backend.connect() as db:
                        self.assertEqual(bootstrap_portal(db),secrets_seen[0])
                        self.assertEqual(db.execute("SELECT count(*) FROM guilds WHERE id='g'").fetchone()[0],1)
                        cfg=dict(client="fixture-client",secret="fixture-value",origin="https://example.invalid")
                        save(db,cfg)
                    with backend.connect() as db:
                        self.assertEqual(settings(db),cfg)
                    from unittest.mock import patch
                    with self.assertRaises(RuntimeError):
                        settings()
                    # Exercise production history and catalog readers against real PostgreSQL.
                    import time
                    from character_history import record_stats, observations
                    from armory_v2 import record_equipment, guild_equipment_changes, static_data
                    from warcraft_logs import config as wcl_config
                    from database import table_exists
                    now=int(time.time())
                    realm="Forever:EU:PvE:Alliance"
                    with backend.connect() as db:
                        record_stats(db,"eu","fixture",now,[{"name":"Health","value":100}])
                        record_stats(db,"eu","fixture",now,[{"name":"Health","value":200}])
                        self.assertEqual(observations(db,("eu","fixture"),"stats")[0][1][0]["value"],100)
                        record_equipment(db,"eu","fixture",now-60,[{"id":123,"name":"Old","slot":"Head"}])
                        record_equipment(db,"eu","fixture",now,[{"id":124,"name":"New","slot":"Head"}])
                        self.assertEqual(len(observations(db,("eu","fixture"),"gear")),2)
                        self.assertTrue(table_exists(db,"recipe_game_catalog"))
                        self.assertFalse(table_exists(db,"missing_catalog_fixture"))
                        self.assertIsInstance(wcl_config(db),dict)
                    guild_equipment_changes(backend.connect,realm,[{"name":"Fixture"}])
                    # Shared minute budget: two concurrent callers, only one reservation.
                    from unittest.mock import patch as mock
                    def request_static(key):
                        return static_data(backend.connect,"eu",key,"/data/fixture",lambda data:data,False,
                                           budget_prefix="fixture-budget",maximum=1)
                    with mock("armory_v2.credentials",return_value=None):
                        race(lambda:request_static("one"),lambda:request_static("two"))
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM armory_section_attempt WHERE slug='@static' AND section IN ('one','two')").fetchone()[0],1)






            finally:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def test_assignment_layout_v9_upgrade_constraints_and_cascade(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        import uuid
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "gw_schema_" + uuid.uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                with PostgreSQLBackend(make_conninfo(dsn, options="-c search_path=" + schema)) as backend:
                    apply_postgres_migrations(backend, migration_steps()[:9])
                    with backend.connect() as db:
                        db.execute("INSERT INTO guilds(id,realm,name) VALUES ('g','realm','Guild'),('other','realm','Other')")
                        ids = [db.execute("INSERT INTO users(username,password) VALUES (%s,'') RETURNING id",
                                          ("Layout"+str(i),)).fetchone()[0] for i in range(4)]
                        db.execute("INSERT INTO raid_plans(guild_id,event_id,revision,draft_source) VALUES ('g','e',7,'legacy'),('other','e',0,'')")
                        db.execute("INSERT INTO raid_plan_positions VALUES ('g','e','draft',%s,1,'fire','R')",(ids[0],))
                        db.execute("INSERT INTO discord_raid_guests VALUES ('g','s','d','key','Guest','MAGE','fire','Guest',1)")
                        db.execute("INSERT INTO discord_guest_signups VALUES ('g','e','s','d','key','Guest','MAGE','fire','R',6,'Guest')")
                        db.execute("INSERT INTO raid_guest_plan_positions VALUES ('g','e','draft','s','d',2,'fire','R')")
                    initialize(backend)
                    initialize(backend)
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT revision,draft_source FROM raid_plans WHERE guild_id='g' AND event_id='e'").fetchone(),(7,"legacy"))
                        self.assertEqual(db.execute("SELECT position,raid_index,assignment_stage,locked,is_lead FROM raid_plan_positions").fetchone(),(1,1,None,False,False))
                        self.assertEqual(db.execute("SELECT position,raid_index,assignment_stage,locked FROM raid_guest_plan_positions").fetchone(),(2,1,None,False))
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_stages").fetchone()[0],0)
                        db.execute("INSERT INTO raid_assignment_stages VALUES ('g','e','published',2,%s,%s)",("a"*64,"b"*64))
                        db.execute("INSERT INTO raid_assignment_raids(guild_id,event_id,stage,raid_count,raid_index,capacity) VALUES ('g','e','published',2,1,20),('g','e','published',2,2,20)")
                        statement = """INSERT INTO raid_plan_positions
                            (guild_id,event_id,stage,user_id,position,spec,role,assignment_stage,raid_index,raid_capacity,locked,is_lead)
                            VALUES (%s,'e',%s,%s,%s,'fire','R',%s,%s,%s,%s,%s)"""
                        def seat(uid,number,position,*,guild="g",stage="published",assignment="published",capacity=20,locked=True,lead=False):
                            db.execute(statement,(guild,stage,uid,position,assignment,number,capacity,locked,lead))
                        seat(ids[0],1,1,lead=True)
                        seat(ids[1],2,1,lead=True)
                        # No duplicate same-raid seat, event-wide duplicate member or extra raid lead.
                        for uid,number,position,lead in ((ids[2],1,1,False),(ids[0],2,2,False),(ids[2],1,2,True)):
                            with self.assertRaises(psycopg.errors.UniqueViolation):
                                with db.transaction():
                                    seat(uid,number,position,lead=lead)
                        for kwargs in (dict(stage="draft"),dict(locked=False,lead=True),dict(assignment=None),dict(capacity=None)):
                            with self.assertRaises(psycopg.errors.CheckViolation):
                                with db.transaction():
                                    seat(ids[2],2,2,**kwargs)
                        for kwargs in (dict(guild="other"),dict(capacity=19)):
                            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                                with db.transaction():
                                    seat(ids[2],2,2,**kwargs)
                        with self.assertRaises(psycopg.errors.CheckViolation):
                            with db.transaction():
                                seat(ids[2],2,21)
                        with self.assertRaises(psycopg.errors.CheckViolation):
                            with db.transaction():
                                seat(ids[2],2,0)
                        db.execute("""INSERT INTO raid_guest_plan_positions
                            (guild_id,event_id,stage,server_id,discord_id,position,spec,role,assignment_stage,raid_index,raid_capacity)
                            VALUES ('g','e','published','s','d',2,'fire','R','published',2,20)""")
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_plan_positions WHERE stage='published'").fetchone()[0],2)
                        db.execute("DELETE FROM raid_assignment_stages WHERE guild_id='g' AND event_id='e' AND stage='published'")
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_plan_positions").fetchone()[0],1)
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_guest_plan_positions").fetchone()[0],1)
                        self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],0)
                        self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],1)
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_raids").fetchone()[0],0)
                        db.execute("DELETE FROM raid_plans WHERE guild_id='g' AND event_id='e'")
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_plan_positions").fetchone()[0],0)
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_guest_plan_positions").fetchone()[0],0)
            finally:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def test_assignment_tasks_v10_upgrade_scope_and_cascade(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        import uuid
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "gw_schema_" + uuid.uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                with PostgreSQLBackend(make_conninfo(dsn, options="-c search_path=" + schema)) as backend:
                    apply_postgres_migrations(backend, migration_steps()[:10])
                    with backend.connect() as db:
                        db.execute("INSERT INTO guilds(id,realm,name) VALUES ('g','r','Guild'),('other','r','Other')")
                        ids = [db.execute("INSERT INTO users(username,password) VALUES (%s,'') RETURNING id",
                                          ("Task"+str(i),)).fetchone()[0] for i in range(4)]
                        db.execute("INSERT INTO raid_plans(guild_id,event_id,revision,draft_source) VALUES ('g','e',7,'legacy'),('g','other',0,''),('other','e',0,'')")
                        db.execute("INSERT INTO raid_assignment_stages VALUES ('g','e','draft',2,%s,%s)", ("a"*64,"b"*64))
                        db.execute("INSERT INTO raid_assignment_raids(guild_id,event_id,stage,raid_count,raid_index,capacity) VALUES ('g','e','draft',2,1,20),('g','e','draft',2,2,20)")
                        for uid, raid, pos in ((ids[0],1,1),(ids[1],2,1),(ids[2],1,0)):
                            db.execute("""INSERT INTO raid_plan_positions
                                (guild_id,event_id,stage,user_id,position,spec,role,assignment_stage,raid_index,raid_capacity)
                                VALUES ('g','e','draft',%s,%s,'fire','R','draft',%s,20)""",(uid,pos,raid))
                        db.execute("INSERT INTO raid_plan_positions(guild_id,event_id,stage,user_id,position,spec,role) VALUES ('g','e','published',%s,1,'fire','R')",(ids[3],))
                        db.execute("INSERT INTO discord_raid_guests VALUES ('g','s','d','key','Guest','MAGE','fire','Guest',1)")
                        db.execute("INSERT INTO discord_guest_signups VALUES ('g','e','s','d','key','Guest','MAGE','fire','R',6,'Guest')")
                        db.execute("""INSERT INTO raid_guest_plan_positions
                            (guild_id,event_id,stage,server_id,discord_id,position,spec,role,assignment_stage,raid_index,raid_capacity)
                            VALUES ('g','e','draft','s','d',2,'fire','R','draft',1,20)""")
                    initialize(backend)
                    initialize(backend)
                    with backend.connect() as db:
                        self.assertEqual(db.execute("SELECT profile_key,profile_revision FROM raid_assignment_stages").fetchone(),(None,None))
                        self.assertEqual(db.execute("SELECT revision FROM raid_plans WHERE guild_id='g' AND event_id='e'").fetchone(),(7,))
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_plan_positions").fetchone()[0],4)
                        db.execute("INSERT INTO raid_assignment_profiles VALUES ('g','standard',1,%s),('other','foreign',1,%s)",("a"*64,"a"*64))
                        db.execute("INSERT INTO raid_assignment_profile_requirements VALUES ('g','standard',1,'kick','kick','enemy',1,1)")
                        for key, rev, err in (("foreign",1,psycopg.errors.ForeignKeyViolation),
                                              ("standard",2,psycopg.errors.ForeignKeyViolation),
                                              ("standard",None,psycopg.errors.CheckViolation)):
                            with self.assertRaises(err), db.transaction():
                                db.execute("UPDATE raid_assignment_stages SET profile_key=%s,profile_revision=%s",(key,rev))
                        db.execute("UPDATE raid_assignment_stages SET profile_key='standard',profile_revision=1")
                        with self.assertRaises(psycopg.errors.ForeignKeyViolation), db.transaction():
                            db.execute("UPDATE raid_assignment_stages SET profile_digest=%s",("c"*64,))
                        with self.assertRaises(psycopg.errors.ForeignKeyViolation), db.transaction():
                            db.execute("DELETE FROM raid_assignment_profiles WHERE guild_id='g'")
                        db.execute("""INSERT INTO raid_assignment_tasks
                            (guild_id,event_id,stage,raid_index,task_key,kind,target_key,primary_count,backup_count)
                            VALUES ('g','e','draft',1,'kick','kick','enemy',1,1),
                                   ('g','e','draft',2,'kick','kick','enemy',1,1)""")
                        def member(uid=None, *, raid=1, role="primary", ordinal=1, pos=1, server=None, discord=None, guild="g", event="e", stage="draft"):
                            db.execute("""INSERT INTO raid_assignment_task_members
                                (guild_id,event_id,stage,raid_index,task_key,assignment_role,ordinal,user_id,server_id,discord_id,position)
                                VALUES (%s,%s,%s,%s,'kick',%s,%s,%s,%s,%s,%s)""",
                                (guild,event,stage,raid,role,ordinal,uid,server,discord,pos))
                        member(ids[0])
                        member(server="s",discord="d",pos=2,role="backup")
                        member(ids[1],raid=2)
                        for kwargs, error in (
                            (dict(uid=ids[1],role="backup",ordinal=2),psycopg.errors.ForeignKeyViolation),
                            (dict(uid=ids[3],role="backup",ordinal=2),psycopg.errors.ForeignKeyViolation),
                            (dict(uid=ids[2],pos=0,ordinal=2),psycopg.errors.CheckViolation),
                            (dict(uid=ids[0],role="backup",ordinal=2),psycopg.errors.UniqueViolation),
                            (dict(server="s",discord="d",pos=2,ordinal=2),psycopg.errors.UniqueViolation),
                            (dict(server="s",ordinal=2),psycopg.errors.CheckViolation),
                            (dict(uid=ids[0],server="s",discord="d",ordinal=2),psycopg.errors.CheckViolation),
                            (dict(uid=ids[0],guild="other",ordinal=2),psycopg.errors.ForeignKeyViolation),
                            (dict(uid=ids[0],event="other",ordinal=2),psycopg.errors.ForeignKeyViolation),
                            (dict(uid=ids[0],stage="published",ordinal=2),psycopg.errors.ForeignKeyViolation)):
                            with self.assertRaises(error), db.transaction():
                                member(**kwargs)
                        db.execute("DELETE FROM users WHERE id=%s",(ids[0],))
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_task_members").fetchone()[0],2)
                        db.execute("DELETE FROM discord_raid_guests WHERE guild_id='g' AND server_id='s' AND discord_id='d'")
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_task_members").fetchone()[0],1)
                        db.execute("DELETE FROM raid_assignment_stages WHERE guild_id='g' AND event_id='e' AND stage='draft'")
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_task_members").fetchone()[0],0)
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_tasks").fetchone()[0],0)
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_plan_positions").fetchone()[0],1)
                        db.execute("DELETE FROM raid_assignment_profiles WHERE guild_id='g'")
                        self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_profile_requirements").fetchone()[0],0)
            finally:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
