import unittest
from scripts.audit_recipe_ids import public_matches, observed_matches


class RecipeIdAuditTests(unittest.TestCase):
    def test_public_exact_unique_tuple(self):
        entry = dict(recipe_id=123, spell_id=456, product_id=None,
                     profession="enchanting", profession_id=333, skill=300, item_id=789)
        row = dict(recipe=123, spell=456, product=None,
                   profession="enchanting", skill=300, taught_by=[789])
        self.assertEqual(public_matches([entry], [row])["confirmed"], [123])
        for rows in ([row, row], [dict(row, taught_by=[789, 999])],
                     [dict(row, spell=123)], [dict(row, product=456)],
                     [row, dict(row, recipe=124)]):
            self.assertEqual(public_matches([entry], rows)["mismatches"], [123])
        self.assertEqual(observed_matches([entry], {202: {123}}), [])
        self.assertEqual(observed_matches([entry], {333: {123, 456}}), [(333, 123)])
