import sqlite3
import time
import json
import unittest
from unittest.mock import patch
import guild_rank_names
import rank_permissions as policy

class RankPermissionTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("CREATE TABLE guilds(id TEXT PRIMARY KEY,owner INTEGER,approved INTEGER); CREATE TABLE users(id INTEGER PRIMARY KEY,admin INTEGER); CREATE TABLE bnet_rosters(guild_id TEXT,enabled INTEGER,fetched INTEGER,payload TEXT); INSERT INTO guilds VALUES ('a',1,1),('b',1,1); INSERT INTO users VALUES (1,0),(2,0),(3,1);")
        self.db.executescript(guild_rank_names.SCHEMA)
        self.db.executescript(policy.SCHEMA)
        self.db.executescript(policy.SCHEMA)
        self.db.execute("INSERT INTO bnet_rosters VALUES (?,?,?,?)",("a",1,int(time.time()),json.dumps([{"rank":0},{"rank":5}])))
    def test_decisions_and_revision(self):
        self.assertIsNone(policy.allows(self.db,"a",2,"events_read"))
        values={(r,k):0 for r in (0,5) for k in policy.KEYS}
        values[5,"events_read"]=1
        values[5,"events_create"]=2
        policy.save(self.db,"a",0,values)
        with patch("rank_permissions.authoritative_rank",return_value=(5,)):
            self.assertTrue(policy.allows(self.db,"a",2,"events_read"))
            self.assertFalse(policy.allows(self.db,"a",2,"events_read",2))
            self.assertTrue(policy.allows(self.db,"a",2,"events_create",2))
            self.assertFalse(policy.allows(self.db,"a",2,"events_delete",2))
        with patch("rank_permissions.authoritative_rank",return_value=(6,)):
            self.assertFalse(policy.allows(self.db,"a",2,"events_read"))
        with patch("rank_permissions.authoritative_rank",return_value=None):
            self.assertFalse(policy.allows(self.db,"a",2,"events_read"))
        self.assertTrue(policy.allows(self.db,"a",1,"events_delete",2))
        self.assertFalse(policy.allows(self.db,"a",1,"platform_admin",2))
        self.assertIsNone(policy.allows(self.db,"b",2,"events_read"))
        with self.assertRaises(RuntimeError):policy.save(self.db,"a",0,values)
        with self.assertRaises(ValueError):policy.save(self.db,"a",1,{})

    def test_legacy_delegation_is_not_promoted_to_rank_grants(self):
        self.db.executescript("""
            CREATE TABLE portal_config(name TEXT PRIMARY KEY,value TEXT);
            INSERT INTO portal_config VALUES ('site_preferences','{"calendar_ranks":[0,5]}');
            CREATE TABLE guild_roles(guild_id TEXT,user_id INTEGER,role TEXT);
            INSERT INTO guild_roles VALUES ('a',2,'raid_leader');
            CREATE TABLE roster_visibility(guild_id TEXT,visible INTEGER);
            CREATE TABLE recipe_visibility(guild_id TEXT,visible INTEGER);
            CREATE TABLE guild_view_visibility(guild_id TEXT,module TEXT,visible INTEGER);
        """)
        initial=policy.matrix(self.db,"a")
        for rank in (0,5):
            for key in policy.EVENT_WRITES | {"events_signup","guild_visibility","discord_recipe","discord_reminders"}:
                self.assertEqual(initial[rank,key],0,(rank,key))
        with patch("rank_permissions.authoritative_rank",return_value=(5,)):
            self.assertEqual(policy.migration_losses(self.db,"a",initial),[2])
            policy.save(self.db,"a",0,initial)
            self.assertFalse(policy.allows(self.db,"a",2,"events_create",2))
            self.assertTrue(policy.allows(self.db,"a",1,"events_create",2))
        self.assertFalse(policy.publication_allowed(self.db,"a","events_read"))

    def test_publication_stops_after_activation(self):
        self.assertTrue(policy.publication_allowed(self.db,"a","events_read"))
        values={(r,k):2 for r in (0,5) for k in policy.KEYS}
        policy.save(self.db,"a",0,values)
        self.assertFalse(policy.publication_allowed(self.db,"a","events_read"))
        self.assertFalse(policy.publication_allowed(self.db,"a","loot_read"))
        self.assertFalse(policy.publication_allowed(self.db,"a","recipes_read"))
        self.assertTrue(policy.publication_allowed(self.db,"b","events_read"))
