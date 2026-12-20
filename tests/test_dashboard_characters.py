import unittest
from dashboard_characters import profession_summary


class DashboardProfessionTest(unittest.TestCase):
    def test_tiers_groups_and_actual_maximum(self):
        rows = [
            dict(id=186, name="Mining", skill=75, maximum=75),
            dict(id=186, name="Mining", skill=263, maximum=300),
            dict(id=185, name="Cooking", skill=225, maximum=225),
            dict(id=356, name="Fishing", skill=2, maximum=None),
            dict(id=633, name="Lockpicking", skill=315, maximum=300),
            dict(id=999, name="Unrecognized", skill=10, maximum=0),
            dict(id=202, name="Engineering", skill=True, maximum=300),
            None,
        ]
        groups = profession_summary(rows, lambda pid, name: "Bergbau" if pid == 186 else name)
        mining = next(row for row in groups["primary"] if row["id"] == 186)
        self.assertEqual(mining, dict(id=186, name="Bergbau", skill=263, maximum=300, complete=False))
        self.assertEqual(len(groups["primary"]), 2)
        cooking = groups["secondary"][0]
        self.assertEqual(cooking["maximum"], 225)
        self.assertTrue(cooking["complete"])
        self.assertIsNone(groups["secondary"][1]["maximum"])
        self.assertIsNone(groups["other"][1]["maximum"])
        self.assertTrue(groups["other"][0]["complete"])
        self.assertIsNone(groups["primary"][1]["skill"])

    def test_unknown_and_malformed_cache(self):
        self.assertEqual(profession_summary([None, {}, {"name":""}], lambda pid, name:name),
                         {"primary": [], "secondary": [], "other": []})
