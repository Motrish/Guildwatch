"""Account proof must be complete and unambiguous before reconciliation."""
import unittest

from battlenet import clean_account


class AccountIdentityTests(unittest.TestCase):
    def test_complete_empty_account(self):
        self.assertEqual(clean_account({"wow_accounts": []}), [])
        self.assertEqual(clean_account({"wow_accounts": [{"characters": []}]}), [])

    def test_duplicates_with_optional_class_metadata(self):
        plain = dict(id=42, name="Test Mage")
        known = dict(plain, playable_class={"id": 8})
        expected = [dict(id=42, name="Test Mage", slug="test-mage", classToken="MAGE")]
        for pair in ((known, plain), (plain, known), (known, known)):
            with self.subTest(pair=pair):
                self.assertEqual(clean_account({"wow_accounts": [
                    {"characters": [pair[0]]}, {"characters": [pair[1]]}
                ]}), expected)

    def test_conflicting_duplicates_are_not_account_proof(self):
        first = dict(id=42, name="Test Mage", playable_class={"id": 8})
        for conflict in (dict(first, name="Other Mage"),
                         dict(first, playable_class={"id": 4})):
            for pair in ((first, conflict), (conflict, first)):
                with self.subTest(pair=pair), self.assertRaises(ValueError):
                    clean_account({"wow_accounts": [
                        {"characters": [pair[0]]}, {"characters": [pair[1]]}
                    ]})

    def test_account_count_cannot_be_silently_truncated(self):
        empty = {"characters": []}
        character = {"characters": [{"id": 42, "name": "Test Mage"}]}
        self.assertEqual(len(clean_account({"wow_accounts": [empty] * 99 + [character]})), 1)
        with self.assertRaises(ValueError):
            clean_account({"wow_accounts": [empty] * 100 + [character]})

    def test_character_count_cannot_be_silently_truncated(self):
        repeated = {"id": 42, "name": "Test Mage"}
        self.assertEqual(len(clean_account({"wow_accounts": [
            {"characters": [repeated] * 1000}
        ]})), 1)
        with self.assertRaises(ValueError):
            clean_account({"wow_accounts": [{"characters": [repeated] * 1001}]})

    def test_unique_character_limit(self):
        people = [{"id": n + 1, "name": "Hero" + chr(97 + n // 26) + chr(97 + n % 26)}
                  for n in range(201)]
        self.assertEqual(len(clean_account({"wow_accounts": [{"characters": people[:200]}]})), 200)
        with self.assertRaises(ValueError):
            clean_account({"wow_accounts": [{"characters": people}]})

    def test_malformed_nested_shapes(self):
        for response in ({}, {"wow_accounts": {}}, {"wow_accounts": [None]},
                         {"wow_accounts": [{"characters": {}}]},
                         {"wow_accounts": [{"characters": [{"id": 1, "name": "A", "slug": "bad"}]}]}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                clean_account(response)
