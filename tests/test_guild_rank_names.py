import json
import sqlite3
import time
import unittest
import guild_rank_names as ranks

class RankNamesTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("PRAGMA foreign_keys=ON; CREATE TABLE guilds(id TEXT PRIMARY KEY); INSERT INTO guilds VALUES ('a'),('b'); CREATE TABLE bnet_rosters(guild_id TEXT PRIMARY KEY,enabled INTEGER,fetched INTEGER,payload TEXT);")
        self.db.executescript(ranks.SCHEMA)
        self.db.executescript(ranks.SCHEMA)
        self.db.execute("INSERT INTO bnet_rosters VALUES (?,?,?,?)",("a",1,int(time.time()),json.dumps([{"rank":0},{"rank":6},{"rank":True},{"rank":101}])))

    def test_names_and_refresh(self):
        self.assertEqual(ranks.known_ranks(self.db,"a"),[0,6])
        ranks.save(self.db,"a",0,{0:"Leitung",6:"Mitglied"})
        self.db.execute("UPDATE bnet_rosters SET payload='[]'")
        self.assertEqual(ranks.known_ranks(self.db,"a"),[0,6])
        self.assertEqual(ranks.names(self.db,"a"),{0:"Leitung",6:"Mitglied"})
        self.assertEqual(ranks.names(self.db,"b"),{})
        with self.assertRaises(RuntimeError):
            ranks.save(self.db,"a",0,{0:"",6:""})
        ranks.save(self.db,"a",1,{0:"",6:"Mitglied"})
        self.assertEqual(ranks.names(self.db,"a"),{6:"Mitglied"})

    def test_reject_invalid(self):
        for values in ({0:"A",6:"B",9:"C"},{0:"A"},{0:"x"*81,6:"B"},{0:"A",6:"bad\nname"}):
            with self.assertRaises(ValueError):
                ranks.save(self.db,"a",0,values)
        self.assertEqual(ranks.revision(self.db,"a"),0)
        self.assertEqual(ranks.names(self.db,"a"),{})
