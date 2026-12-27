"""Presentation-only market redesign regressions."""
import unittest
from auctionhouse import compact


class CompactMarketTests(unittest.TestCase):
    def test_trend_uses_observations_and_preserves_gaps(self):
        result = compact.trend([100, None, 130, 120, None, None, 150])
        self.assertEqual(result["percent"], 50)
        self.assertEqual(len(result["points"]), 4)
        self.assertEqual(len(result["segments"]), 1)
        self.assertEqual(result["points"][0][0], 4)
        self.assertEqual(result["points"][-1][0], 100)
        self.assertIsNone(compact.trend([None]*6+[100])["percent"])
        self.assertEqual(compact.trend([None]*7)["points"], [])
        self.assertEqual(compact.trend([100]*7)["percent"], 0)

    def test_filter_subsets_preserve_existing_categories(self):
        herb = dict(category="Materials", category_label="Herstellungsmaterialien", item_id=13468)
        other = dict(category="Materials", category_label="Herstellungsmaterialien", item_id=8925)
        self.assertTrue(compact.matches(herb, "herbs"))
        self.assertFalse(compact.matches(other, "herbs"))
        self.assertTrue(compact.matches(other, "Materials"))
        self.assertTrue(compact.matches(other, ""))
        self.assertFalse(compact.matches(other, "craftable"))
        self.assertTrue(compact.matches({**other, "recipes":[{}]}, "craftable"))
        self.assertEqual(compact.category_label(herb), "Kräuter")
        self.assertEqual(compact.category_label(other), other["category_label"])

    def test_missing_and_stale_margins_and_actual_listing_count(self):
        row = dict(category="Potions",category_label="Tränke",item_id=13444,
                   market=12500,minimum=10000,craft_cost=7000,units=80,listings=3,
                   tooltip={"quality":"Selten"})
        compact.decorate([row], {}, True)
        self.assertEqual(row["compact_margin"],5500)
        self.assertEqual(row["compact_margin_percent"],44.0)
        self.assertEqual(row["compact_listings"],3)
        self.assertEqual(row["compact_quality"],3)
        compact.decorate([row], {}, False)
        self.assertIsNone(row["compact_margin"])
        self.assertIsNone(row["compact_margin_percent"])
        row.update(craft_cost=None,listings=None,tooltip=None)
        compact.decorate([row], {}, True)
        self.assertIsNone(row["compact_margin"])
        self.assertIsNone(row["compact_listings"])
        self.assertEqual(row["compact_quality"],1)
        row.update(craft_cost=14000,listings=0)
        compact.decorate([row], {}, True)
        self.assertEqual(row["compact_margin"],-1500)
        self.assertEqual(row["compact_listings"],0)
