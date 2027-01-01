import json
import time
import unittest
from unittest.mock import patch
import test_portal as fixture
from app import connect,app
from character_history import compare,gear_changes,stat_changes,record_stats,limits,slot_label,SLOT_LABELS
from armory_v2 import record_equipment

class HistoryTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        with connect() as db:db.execute("DELETE FROM armory_stat_samples")
    def test_exact_time_and_legacy_gap(self):
        now=int(time.time())
        realm="Forever:EU:PvE:Alliance"
        with connect() as db:
            db.execute("INSERT INTO armory_history VALUES ('eu','main',%s,%s)",(now//86400-4,json.dumps([dict(slot="HEAD",id=1,name="A")])))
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

    def test_slot_labels_are_localized_without_changing_identity(self):
        from flask import g
        from armory_v2 import LEFT, RIGHT, WEAPON
        self.assertEqual(set(SLOT_LABELS), set(LEFT + RIGHT + WEAPON))
        for key,(de,en) in SLOT_LABELS.items():
            for value in (key,de,en):
                self.assertEqual(slot_label(value,"de"),de)
                self.assertEqual(slot_label(value,"en"),en)
        self.assertEqual(slot_label("LEGACY_UNKNOWN","de"),"LEGACY_UNKNOWN")
        observations = [(100,[dict(id=1,slotType="MAIN_HAND",slot="Waffenhand",name="A")],False),
                        (200,[dict(id=2,slotType="MAIN_HAND",slot="Main Hand",name="B")],False)]
        for language,label in (("de","Waffenhand"),("en","Main Hand")):
            with app.test_request_context():
                g.wow_language=language
                g.ui_language="de"
                changes=gear_changes(observations)
                change=changes[0]["changes"][0]
                self.assertEqual((change["slot"],change["slot_label"],change["kind"]),("MAIN_HAND",label,"new"))
                self.assertEqual((change["before"]["id"],change["after"]["id"]),(1,2))
                html=app.jinja_env.get_template("character_history.html").render(gear_history=changes,stats_history=[])
                self.assertIn("<strong>"+label+"</strong>",html)
                self.assertNotIn("<strong>MAIN_HAND</strong>",html)
