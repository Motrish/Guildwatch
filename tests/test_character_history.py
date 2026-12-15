from database import execute_portable
import json
import time
import unittest
from unittest.mock import patch
import test_portal as fixture
from app import connect
from character_history import compare,gear_changes,stat_changes,record_stats,limits
from armory_v2 import record_equipment

class HistoryTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        with connect() as db:execute_portable(db, "DELETE FROM armory_stat_samples")
    def test_exact_time_and_legacy_gap(self):
        now=int(time.time())
        realm="Forever:EU:PvE:Alliance"
        with connect() as db:
            execute_portable(db, "INSERT INTO armory_history VALUES ('eu','main',?,?)",(now//86400-4,json.dumps([dict(slot="HEAD",id=1,name="A")])))
            record_equipment(db,"eu","main",now-100,[dict(slot="HEAD",slotType="HEAD",id=1,name="A")])
            record_equipment(db,"eu","main",now-90,[dict(slot="NECK",slotType="NECK",id=1,name="A"),dict(slot="HEAD",slotType="HEAD",id=2,name="B")])
            record_stats(db,"eu","main",now-100,[dict(key="health",name="Health",value="100")])
            record_stats(db,"eu","main",now-90,[dict(key="health",name="Health",value="120")])
        gear,stats=compare(connect,realm,"Main")
        self.assertEqual(gear[0]["stamp"],now-90)
        self.assertEqual({c["kind"] for c in gear[0]["changes"]},{"known","new"})
        self.assertTrue(gear[1]["gap"])
        self.assertTrue(gear[-1]["legacy"])
        self.assertEqual(stats[0]["rows"][0]["previous"],"100")
        self.assertEqual(stats[0]["stamp"],now-90)
        self.assertEqual(compare(connect,realm,"Other"),([],[]))
        with patch.dict("os.environ",{"GUILDWATCH_HISTORY_DAYS":"invalid","GUILDWATCH_HISTORY_GEAR_ROWS":"999999999"}):
            self.assertEqual(limits()[:2],(90,100000))
