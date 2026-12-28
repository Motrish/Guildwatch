import json
import tempfile
import unittest
from pathlib import Path
from raid_assignment_capabilities import CLASSES, confirmed_effects, load_catalog, resolve


class RaidAssignmentCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()
        self.path = Path(__file__).resolve().parents[1] / "raid_assignment_capabilities.json"

    def record(self, records, spell_id):
        return next(r for r in records if r.ability.spell_id == spell_id)

    def test_partial_catalog_all_nine_classes_and_raidwide_evidence(self):
        self.assertFalse(self.catalog.complete)
        self.assertEqual({a.class_token for a in self.catalog.abilities}, CLASSES)
        by_id = {a.spell_id: a for a in self.catalog.abilities}
        for spell_id, radius in ((8512, 30), (25289, 20), (19506, 45)):
            self.assertEqual((by_id[spell_id].scope, by_id[spell_id].radius), ("raid", radius))
        self.assertEqual(by_id[8512].element, "air")
        self.assertIsNone(by_id[8512].stack_group)

    def test_class_does_not_imply_learned_spell(self):
        records = resolve(self.catalog, class_token="SHAMAN", level=60)
        self.assertEqual(self.record(records, 8044).state, "unknown")
        self.assertEqual(self.record(records, 2139).state, "not_applicable")
        self.assertEqual(confirmed_effects(records), frozenset())

    def test_explicit_spell_evidence_and_effects(self):
        records = resolve(self.catalog, class_token="PALADIN", level=60, learned_spell_ids=(4987,))
        self.assertEqual(confirmed_effects(records),
                         {"dispel_magic", "dispel_poison", "dispel_disease"})
        self.assertEqual(self.record(records, 527).state, "not_applicable")

    def test_conditions_not_inferred_from_role(self):
        records = resolve(self.catalog, class_token="WARRIOR", level=60, learned_spell_ids=(6552,))
        self.assertEqual(self.record(records, 6552).reason, "condition_unverified")
        records = resolve(self.catalog, class_token="WARRIOR", level=60,
                          learned_spell_ids=(6552,), confirmed_conditions=("berserker_stance",))
        self.assertEqual(confirmed_effects(records), {"interrupt"})
        records = resolve(self.catalog, class_token="SHAMAN", level=60,
                          learned_spell_ids=(8512,), confirmed_conditions=("air_totem_tool",))
        self.assertEqual(confirmed_effects(records), {"melee_extra_attack"})

    def test_level_unknown_and_lower_level(self):
        records = resolve(self.catalog, class_token="MAGE", learned_spell_ids=(2139,))
        self.assertEqual(self.record(records, 2139).reason, "level_missing")
        records = resolve(self.catalog, class_token="MAGE", level=23, learned_spell_ids=(2139,))
        self.assertEqual(self.record(records, 2139).state, "not_applicable")
        self.assertEqual(confirmed_effects(resolve(self.catalog, class_token=None)), frozenset())

    def test_unknown_rank_not_negative_or_confirmed(self):
        records = resolve(self.catalog, class_token="ROGUE", level=60, learned_spell_ids=(1767,))
        self.assertEqual(self.record(records, 1766).state, "unknown")
        self.assertFalse(confirmed_effects(records))

    def altered(self, mutate):
        data = json.loads(self.path.read_text())
        mutate(data)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "catalog.json"
            path.write_text(json.dumps(data))
            return load_catalog(path)

    def test_invalid_source_and_duplicate_id_fail_closed(self):
        for url in ("https://www.wowhead.com/classic/de/spell=1766/tritt",
                    "https://www.wowhead.com/forever-ptr/de/spell=1766/tritt",
                    "https://www.wowhead.com/forever/de/spell=999/tritt",
                    "https://example.com/forever/de/spell=1766/tritt"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "ability_source"):
                self.altered(lambda d: d["abilities"][0].update(source=url))
        with self.assertRaisesRegex(ValueError, "spell_id"):
            self.altered(lambda d: d["abilities"].append(d["abilities"][0]))

    def test_digest_stable_on_order_and_sensitive_to_content(self):
        self.assertEqual(self.catalog.digest,
                         self.altered(lambda d: d["abilities"].reverse()).digest)
        self.assertNotEqual(self.catalog.digest,
                            self.altered(lambda d: d["abilities"][0].update(cooldown=11)).digest)

    def test_invalid_types(self):
        with self.assertRaisesRegex(ValueError, "learned_ids"):
            resolve(self.catalog, class_token="MAGE", level=60, learned_spell_ids=(True,))
        with self.assertRaisesRegex(ValueError, "class_token"):
            resolve(self.catalog, class_token="mage", level=60)
        with self.assertRaisesRegex(ValueError, "ability_measurement"):
            self.altered(lambda d: d["abilities"][0].update(cooldown=True))


if __name__ == "__main__":
    unittest.main()
