import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from database import PostgreSQLBackend
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from battlenet import clean_roster, refresh_roster, roster_snapshot, suggested_guild_slug

class GuildImportContract:
    def fixture(self):
        self.guild=dict(id="g",realm="Forever:EU:PvE:Alliance",name="Allies im Wunderland",owner=1)
        self.meta=dict(id=12,name=self.guild["name"],ruleset=dict(name="Normal"),faction=dict(type="ALLIANCE"))
        self.member=dict(id=101,name="Test",surname="Mage",slug="test-mage",level=60,playable_class=dict(id=8))
        self.roster=dict(guild=dict(id=12),members=[dict(character=self.member,rank=2)])
        with self.connect() as db:
            db.execute("INSERT INTO users(id,username,password) VALUES (1,'roster-fixture','')")
            from blizzard_config import save
            save(db,dict(client="fixture-client",secret="fixture-value",origin="https://example.invalid"))
            db.execute("INSERT INTO guilds(id,realm,name,approved,owner) VALUES (%s,%s,%s,1,1)",("g",self.guild["realm"],self.guild["name"]))
            db.execute("INSERT INTO bnet_rosters(guild_id,slug,enabled) VALUES ('g','allies-im-wunderland',1)")
    def refresh(self,*responses,force=False):
        with patch("battlenet.credentials",return_value="test"),patch("battlenet.read_json",side_effect=responses) as reader:
            status=refresh_roster(self.connect,self.guild,force=force)
            return status,reader.call_count
    def test_slug_suggestion(self):
        self.assertEqual(suggested_guild_slug("Allies im Wunderland"),"allies-im-wunderland")
        self.assertEqual(suggested_guild_slug("Kael’s Chosen"),"kaels-chosen")
        self.assertEqual(suggested_guild_slug("bad/path"),"")
    def test_import_and_cache(self):
        self.assertEqual(self.refresh(self.meta,self.roster),("imported",2))
        with self.connect() as db:
            result=roster_snapshot(db,"g")
        self.assertGreater(result["exportedAt"],0)
        self.assertEqual(result["characters"][0]["rank"],2)
        self.assertEqual(result["characters"][0]["classToken"],"MAGE")
        self.assertEqual(self.refresh(),("fresh",0))
        self.assertEqual(self.refresh(force=True),("cooldown",0))
    def test_force_bypasses_fresh_cache_after_cooldown(self):
        self.assertEqual(self.refresh(self.meta,self.roster),("imported",2))
        with self.connect() as db:
            db.execute("UPDATE bnet_rosters SET attempted=%s WHERE guild_id='g'",(int(time.time())-61,))
        updated=dict(self.roster,members=self.roster["members"]+[dict(character=dict(id=102,name="New Alt",level=60,playable_class=dict(id=4)),rank=3)])
        self.assertEqual(self.refresh(),("fresh",0))
        self.assertEqual(self.refresh(self.meta,updated,force=True),("imported",2))
        with self.connect() as db:
            self.assertEqual([p["id"] for p in roster_snapshot(db,"g")["characters"]],[101,102])

    def test_background_refresh_loads_professions_without_page_visits(self):
        from armory_refresh import refresh_once
        from armory_v2 import cached_guild_professions, search_guild_recipes
        professions = dict(
            character=dict(name="Test",surname="Mage"),
            primaries=[dict(profession=dict(id=171,name="Alchemie"),skill_points=300,
                            max_skill_points=300,known_recipes=[dict(name="Arkanitbarren")])],
            secondaries=[],
        )
        with self.connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
        with  patch("battlenet.credentials",return_value="test"), patch("battlenet.read_json",side_effect=[self.meta,self.roster]) as roster_reader, patch("armory_v2.credentials",return_value="test"), patch("armory_v2.read_profile_section",return_value=professions) as profession_reader, patch("armory_refresh.equipment") as gear_reader:
            refresh_once(self.connect)
            refresh_once(self.connect)
            self.assertEqual(roster_reader.call_count,2)
            self.assertEqual(profession_reader.call_count,1)
            self.assertEqual(gear_reader.call_count,1)
            self.assertEqual(profession_reader.call_args.args[:3],("eu","test-mage","professions"))
            with self.connect() as db:
                profiles = cached_guild_professions(self.connect,self.guild["realm"],roster_snapshot(db,"g")["characters"])
                db.execute("UPDATE portal_config SET value='0' WHERE name='armory_refresh_tick'")
                db.execute("UPDATE bnet_rosters SET enabled=0 WHERE guild_id='g'")
            refresh_once(self.connect)
            self.assertEqual(profession_reader.call_count,1)
        matches = search_guild_recipes(profiles,"Arkanitbarren","171")
        self.assertEqual(matches,[dict(name="Arkanitbarren",profession="Alchemie",
                                       crafters=[dict(name="Test Mage",classToken="MAGE")])])
        self.assertEqual(search_guild_recipes(profiles,"Arkanitbarren","164"),[])

    def test_profession_cache_fetches_only_current_roster_rows(self):
        from armory_v2 import cached_guild_professions
        now=int(time.time())
        payload=json.dumps(dict(professions=[dict(id=171,name="Alchemie",recipes=["Arkanitbarren"])]))
        with self.connect() as db:
            db.execute("INSERT INTO armory_sections VALUES ('eu','test-mage','professions',%s,%s)",(now,payload))
            db.execute("INSERT INTO armory_sections VALUES ('eu','expired','professions',%s,%s)",(now-8*86400,payload))
            db.execute("INSERT INTO armory_sections VALUES ('us','test-mage','professions',%s,%s)",(now,payload))
            for i in range(100):
                db.execute("INSERT INTO armory_sections VALUES ('eu',%s,'professions',%s,%s)",("other-"+str(i),now,payload))
        materialized=[]
        @contextmanager
        def observed():
            with self.connect() as db:
                class Connection:
                    def execute(self, query, args):
                        rows=db.execute(query,args).fetchall()
                        materialized.extend(rows)
                        return rows
                yield Connection()
        profiles=cached_guild_professions(observed,self.guild["realm"],[
            dict(name="Test Mage",classToken="MAGE"),dict(name="Expired",classToken="MAGE")])
        self.assertEqual([p["name"] for p in profiles],["Test Mage"])
        self.assertEqual(len(materialized),1)
        self.assertEqual(materialized[0][:2],("eu","test-mage"))

    def test_loot_disabled_mid_batch_skips_equipment_not_professions(self):
        from armory_refresh import refresh_once
        with self.connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
        def disable_loot(*args, **kwargs):
            with self.connect() as db:
                db.execute("INSERT INTO disabled_modules VALUES ('g','loot')")
        with  patch("battlenet.credentials",return_value="test"), patch("battlenet.read_json",side_effect=[self.meta,self.roster]), patch("armory_refresh.section_data",side_effect=disable_loot) as professions, patch("armory_refresh.equipment") as gear, patch("recipe_assets.refresh_recipe_products"):
            refresh_once(self.connect)
            professions.assert_called_once()
            gear.assert_not_called()
        with self.connect() as db:
            self.assertIsNotNone(roster_snapshot(db,"g"))
            self.assertEqual(db.execute("SELECT module FROM disabled_modules").fetchone()[0],"loot")

    def test_failed_refresh_preserves_last_good_data(self):
        self.refresh(self.meta,self.roster)
        with self.connect() as db:
            db.execute("UPDATE bnet_rosters SET attempted=0 WHERE guild_id='g'")
            db.execute("DELETE FROM portal_config WHERE name<>\'blizzard_settings\'")
            old=roster_snapshot(db,"g")
        self.assertEqual(self.refresh(dict(self.meta,id=99),self.roster,force=True),("invalid",2))
        with self.connect() as db:self.assertEqual(roster_snapshot(db,"g"),old)
    def test_duplicate_names_rejected(self):
        roster=dict(self.roster,members=self.roster["members"]+[dict(character=dict(self.member,id=102),rank=1)])
        with self.assertRaises(ValueError):clean_roster(roster,self.guild,self.meta)
    def test_departed_character_claim_removed_after_success(self):
        with self.connect() as db:
            db.execute("INSERT INTO bnet_claims VALUES ('g','old',1,'eu',42)")
            db.execute("INSERT INTO character_claims VALUES ('g','old',1,'Old')")
        self.assertEqual(self.refresh(self.meta,self.roster)[0],"imported")
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_claims").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM character_claims").fetchone()[0],0)
    def test_expired_cache_not_exposed(self):
        with self.connect() as db:
            db.execute("UPDATE bnet_rosters SET fetched=%s,payload=%s WHERE guild_id='g'",(int(time.time())-8*86400,json.dumps([self.member])))
            self.assertIsNone(roster_snapshot(db,"g"))

    def test_future_cache_requires_a_new_authoritative_fetch(self):
        with self.connect() as db:
            future=int(time.time())+3600
            db.execute("UPDATE bnet_rosters SET fetched=%s,attempted=%s,payload=%s WHERE guild_id='g'",
                       (future,future,json.dumps([self.member])))
            self.assertIsNone(roster_snapshot(db,"g"))
        self.assertEqual(self.refresh(self.meta,self.roster),("imported",2))
        with self.connect() as db:
            self.assertEqual(roster_snapshot(db,"g")["characters"][0]["rank"],2)
        self.assertEqual(self.refresh(),("fresh",0))

    def test_native_import_reconciles_recent_account_proof(self):
        verified=int(time.time())-300
        with self.connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
            db.execute("INSERT INTO bnet_identity VALUES ('subject',1)")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',101,'test-mage','Test Mage',%s)",(verified,))
        self.assertEqual(self.refresh(self.meta,self.roster)[0],"imported")
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT user_id,expires,rank FROM bnet_access").fetchone(),(1,verified+43200,2))
            self.assertEqual(db.execute("SELECT character_key,user_id FROM bnet_claims").fetchone(),("test mage",1))
            db.execute("UPDATE bnet_rosters SET attempted=0 WHERE guild_id='g'")
            db.execute("UPDATE bnet_characters SET verified=%s",(int(time.time())-43201,))
        self.assertEqual(self.refresh(self.meta,self.roster,force=True)[0],"imported")
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bnet_access").fetchone()[0],0)


    def test_concurrent_roster_refresh_reserves_budget_once(self):
        barrier=Barrier(2)
        def run():
            barrier.wait(timeout=10)
            return refresh_roster(self.connect,self.guild,force=True)
        with patch("battlenet.credentials",return_value="fixture"), patch("battlenet.read_json",side_effect=[self.meta,self.roster]) as reader:
            with ThreadPoolExecutor(max_workers=2) as pool:
                tasks=[pool.submit(run) for _ in range(2)]
                result=sorted(task.result(timeout=30) for task in tasks)
            self.assertEqual(result,["cooldown","imported"])
            self.assertEqual(reader.call_count,2)
        with self.connect() as db:
            budget=db.execute("SELECT value FROM portal_config WHERE name LIKE %s",("armory-budget:%",)).fetchall()
            self.assertEqual([row[0] for row in budget],["2"])
            self.assertEqual(len(roster_snapshot(db,"g")["characters"]),1)


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL DSN required")
class NativeGuildImportTest(GuildImportContract, unittest.TestCase):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from postgres_schema import initialize
        dsn=os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema="roster_test_"+uuid.uuid4().hex
        admin=psycopg.connect(dsn,autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(lambda:admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))))
        backend=PostgreSQLBackend(make_conninfo(dsn,options="-c search_path="+schema))
        self.addCleanup(backend.close)
        self.connect=backend.connect
        initialize(backend)
        self.fixture()
