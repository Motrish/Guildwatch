import unittest
import quest_tracker as qt
import dashboard_layout

def sample(ids, total=None):
    return dict(stamp=123,data=dict(records=[dict(id=i) for i in ids],total=len(ids) if total is None else total))

class QuestTrackerTests(unittest.TestCase):
    def test_unknown_is_not_open(self):
        t=qt.legendary()
        self.assertIsNone(t["percent"])
        self.assertTrue(all(s["state"]=="unknown" for s in t["steps"]))
        self.assertEqual(qt.legendary(sample([]))["percent"],0)

    def test_partial_data_positive_evidence(self):
        t=qt.legendary(sample([94859],total=100))
        self.assertFalse(t["known"])
        self.assertEqual(t["done"],1)
        self.assertEqual(t["steps"][1]["state"],"unknown")

    def test_parallel_legendary_no_terminal_inference(self):
        t=qt.legendary(sample([94915,94859]))
        self.assertEqual(t["done"],2)
        self.assertFalse(t["finished"])
        self.assertTrue(t["provisional"])

    def test_faction_terminal_and_alternatives(self):
        a=qt.attunement("Forever:EU:PvE:Alliance",sample([6502,99435,6403]))
        self.assertTrue(a["finished"])
        self.assertEqual(a["done"],2)
        self.assertFalse(qt.attunement("Forever:EU:PvE:Horde",sample([6502]))["finished"])
        self.assertTrue(qt.attunement("Forever:EU:PvE:Horde",sample([6602]))["finished"])
        self.assertEqual(qt.attunement("Forever",sample([]))["total"],0)

    def test_active(self):
        t=qt.legendary(sample([]),dict(data=dict(active_records=[dict(id=94915)])))
        self.assertEqual(t["steps"][-1]["state"],"active")

    def test_forever_horde_intro_is_tracked_but_does_not_finish_attunement(self):
        horde="Forever:EU:PvE:Horde"
        active=dict(data=dict(active_records=[dict(id=98325)]))
        tracker=qt.attunement(horde,active=active)
        self.assertEqual((tracker["steps"][0]["id"],tracker["steps"][0]["state"]),(98325,"active"))
        tracker=qt.attunement(horde,sample([98325]))
        self.assertEqual((tracker["done"],tracker["total"],tracker["finished"]),(1,15,False))
        self.assertEqual(tracker["steps"][1]["id"],4903)
        self.assertEqual(qt.attunement("Forever:EU:PvE:Alliance",sample([98325]))["done"],0)

    def test_selection_bounds_and_layout(self):
        self.assertEqual(qt.selected_names(["Hero","HERO",None]),["hero"])
        self.assertEqual(len(qt.selected_names([str(i) for i in range(100)])),20)
        payload=dashboard_layout.normalize(dict(legendary_selection=dict(guild="g1",names=["Hero"])))
        self.assertEqual(payload["legendary_selection"],dict(guild="g1",names=["hero"]))
        self.assertIn("legendary",payload["order"])

    def test_verified_legendary_catalog_and_media(self):
        expected={94859,94862,94874,95073,95013,95249,94915}
        t=qt.legendary(sample(list(expected)))
        self.assertEqual({s["id"] for s in t["steps"]},expected)
        self.assertEqual(t["done"],7)
        self.assertEqual(t["percent"],100)
        self.assertFalse(t["finished"])
        self.assertEqual(len(t["vessels"]),6)
        self.assertEqual(len({v[1] for v in t["vessels"]}),6)
        self.assertEqual(t["leaf_requirement"],(266436,"Undying Leaf",25))
        self.assertEqual(qt.legendary(sample([95256,95356,95035,266153]))["done"],0)
        self.assertEqual(qt.TALDRAMIR_MEDIA[94874],("spell",1279507))

    def test_malformed_snapshot_is_unknown(self):
        for malformed in ({"data": None}, {"data": []}, ["bad"]):
            t=qt.legendary(malformed, {"data": None})
            self.assertFalse(t["known"])
            self.assertIsNone(t["percent"])
            self.assertTrue(all(s["state"]=="unknown" for s in t["steps"]))

    def test_tailoring_reference_does_not_count_as_personal_progress(self):
        t=qt.legendary(sample([95361]))
        self.assertEqual(t["crafter_references"]["Tailoring"], ((95361,"Letter of Recommendation: Tailoring"),))
        self.assertEqual(t["done"],0)
        self.assertFalse(t["finished"])

    def test_horde_skull_labels_match_forever_ids(self):
        t=qt.attunement("Forever:EU:PvE:Horde",sample([6582]))
        skulls={step["id"]:step for step in t["steps"] if 6582<=step["id"]<=6585}
        self.assertEqual({i:s["name"].rsplit(", ",1)[-1] for i,s in skulls.items()},
                         {6582:"Scryer",6583:"Somnus",6584:"Chronalis",6585:"Axtroz"})
        self.assertEqual(skulls[6582]["state"],"done")
        self.assertEqual(skulls[6583]["state"],"open")
