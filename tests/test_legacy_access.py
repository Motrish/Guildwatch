import time
import unittest
from contextlib import closing
from discord_support import link_member

class LegacyAccessTests(unittest.TestCase):
    def test_scoped_key_revocation_and_independent_access(self):
        import os, psycopg
        with psycopg.connect(os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]) as db:
            db.execute("""
            CREATE TEMP TABLE guilds(id TEXT PRIMARY KEY,owner INTEGER,approved INTEGER);
            CREATE TEMP TABLE users(id INTEGER PRIMARY KEY,admin INTEGER);
            CREATE TEMP TABLE guild_keys(id INTEGER PRIMARY KEY,guild_id TEXT,kind TEXT,revoked INTEGER);
            CREATE TEMP TABLE members(guild_id TEXT,user_id INTEGER,key_id INTEGER);
            CREATE TEMP TABLE bnet_access(guild_id TEXT,user_id INTEGER,rank INTEGER,expires INTEGER);
            CREATE TEMP TABLE bnet_rosters(guild_id TEXT,enabled INTEGER,fetched INTEGER);
            INSERT INTO guilds VALUES ('g',1,1),('other',1,1);
            INSERT INTO users VALUES (1,0),(2,0),(3,0),(4,1);
            INSERT INTO guild_keys VALUES (1,'g','viewer',0),(2,'other','viewer',0),(3,'g','calendar',0);
            INSERT INTO members VALUES ('g',2,1),('g',3,2);
            """)
            self.assertTrue(link_member(db,"g",1))
            self.assertTrue(link_member(db,"g",4))
            self.assertTrue(link_member(db,"g",2))
            self.assertFalse(link_member(db,"g",3))
            db.execute("UPDATE members SET key_id=3 WHERE user_id=3")
            self.assertFalse(link_member(db,"g",3))
            db.execute("UPDATE guild_keys SET revoked=1 WHERE id=1")
            self.assertFalse(link_member(db,"g",2))
            now=int(time.time())
            db.execute("INSERT INTO bnet_rosters VALUES ('g',1,%s)",(now,))
            db.execute("INSERT INTO bnet_access VALUES ('g',2,1,%s)",(now+60,))
            self.assertTrue(link_member(db,"g",2))
            db.execute("UPDATE bnet_access SET expires=0")
            self.assertFalse(link_member(db,"g",2))
