from database import execute_portable
import json
import time
import unittest
import test_portal as fixture
from app import connect
from discord_bot import attach_main_context

class DiscordMainContextTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        now=int(time.time())
        with connect() as db:
            execute_portable(db, "INSERT INTO portal_config VALUES ('site_guild','g1')")
            execute_portable(db, "UPDATE guilds SET realm='Forever:EU:PvE:Alliance',names=1,statuses=1 WHERE id='g1'")
            execute_portable(db, "INSERT INTO roster_visibility VALUES ('g1',1)")
            people=[dict(id=i,slug=n.lower(),name=n,classToken="MAGE",rank=2) for i,n in [(42,"Main"),(43,"Alt"),(44,"Other")]]
            execute_portable(db, "INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,?,?,?)",(now,now,json.dumps(people)))
            for p in people:
                key=p["name"].lower()
                execute_portable(db, "INSERT INTO bnet_characters VALUES (1,'eu',?,?,?,?)",(p["id"],p["slug"],p["name"],now))
                execute_portable(db, "INSERT INTO character_claims VALUES ('g1',?,1,?)",(key,p["name"]))
                execute_portable(db, "INSERT INTO bnet_claims VALUES ('g1',?,1,'eu',?)",(key,p["id"]))
            execute_portable(db, "INSERT INTO bnet_main VALUES ('g1',1,'main')")
            execute_portable(db, "INSERT INTO event_signups VALUES ('g1','web-group',1,'alt','Alt','R',6,'mage_fire')")
    def event(self):
        return dict(id="web-group",source="web",participantsComplete=True,participants=[dict(name="Alt",role="R",status=6,spec="mage_fire")])
    def test_verified_main_switch_and_visibility(self):
        with connect() as db:
            e=self.event()
            attach_main_context(db,"g1",[e])
            self.assertEqual(e["participants"][0]["mainContext"]["name"],"Main")
            self.assertEqual(len(e["participants"]),1)
            execute_portable(db, "UPDATE bnet_main SET character_key='other'")
            e=self.event()
            attach_main_context(db,"g1",[e])
            self.assertEqual(e["participants"][0]["mainContext"]["name"],"Other")
            execute_portable(db, "UPDATE bnet_characters SET verified=0 WHERE character_id=44")
            e=self.event()
            attach_main_context(db,"g1",[e])
            self.assertNotIn("mainContext",e["participants"][0])
            execute_portable(db, "UPDATE bnet_main SET character_key='main'")
            execute_portable(db, "UPDATE roster_visibility SET visible=0")
            e=self.event()
            attach_main_context(db,"g1",[e])
            self.assertNotIn("mainContext",e["participants"][0])
            execute_portable(db, "UPDATE roster_visibility SET visible=1")
            execute_portable(db, "UPDATE guilds SET statuses=0")
            e=self.event()
            attach_main_context(db,"g1",[e])
            self.assertNotIn("mainContext",e["participants"][0])
