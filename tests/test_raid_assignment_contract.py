"""Isolated contract regressions; no activation, DB fixtures or provider calls."""
import unittest
from dataclasses import replace
from raid_assignment_contract import (
    Candidate, InvalidAssignment, Placement, RaidLimit, source_signature,
    validate_layout,
)


class RaidAssignmentContractTests(unittest.TestCase):
    def setUp(self):
        self.guest = "guest-" + "a" * 64
        self.roster = (
            Candidate(1, "a", "T", "warrior_protection", 6),
            Candidate(2, "b", "H", "priest_holy", 6),
            Candidate(3, "c", "T", "warrior_protection", 6),
            Candidate(4, "d", "H", "priest_holy", 9),
            Candidate(5, "e", "M", "rogue_combat", 5),
            Candidate(self.guest, "f", "R", "mage_fire", 6),
            Candidate(6, "g", "R", "mage_frost", 8),
        )
        self.raids = (RaidLimit(1, 3, (("T", 1), ("H", 1)), 1),
                      RaidLimit(2, 3, (("T", 1), ("H", 1)), 3))
        self.plan = (Placement(1, 1, 1), Placement(2, 1, 2),
                     Placement(3, 2, 1), Placement(4, 2, 2),
                     Placement(5, 0, 0), Placement(self.guest, 2, 3))

    def validate(self, plan=None, raids=None, roster=None, **kw):
        kw.setdefault("authorized_leads", (1, 3))
        return validate_layout(self.raids if raids is None else raids,
                               self.roster if roster is None else roster,
                               self.plan if plan is None else plan, **kw)

    def rejected(self, code, **kw):
        with self.assertRaisesRegex(InvalidAssignment, "^" + code + "$"):
            self.validate(**kw)

    def test_two_raids_share_slot_numbers_not_members(self):
        result = self.validate()
        self.assertEqual(len(result), 6)
        self.assertEqual(result[-1], Placement(5, 0, 0))
        self.assertEqual(result, self.validate(tuple(reversed(self.plan)),
                                               raids=tuple(reversed(self.raids)),
                                               roster=tuple(reversed(self.roster))))
        self.rejected("duplicate_member", plan=self.plan + (Placement(1, 2, 3),))

    def test_single_raid_default_and_empty_draft(self):
        single = (RaidLimit(1, 40),)
        self.assertEqual(self.validate(plan=(), raids=single), ())
        self.assertEqual(self.validate(plan=(Placement(1, 1, 40),), raids=single),
                         (Placement(1, 1, 40),))
        self.rejected("raid_capacity", raids=single)

    def test_leads_are_distinct_required_and_authorized(self):
        self.rejected("duplicate_lead", raids=(self.raids[0], replace(self.raids[1], lead=1)))
        self.rejected("lead_required", raids=(self.raids[0], replace(self.raids[1], lead=None)))
        self.rejected("lead_not_authorized", authorized_leads=(1,))
        self.rejected("lead_not_placed", plan=self.plan[1:])
        self.rejected("lead_not_placed", plan=(Placement(3, 1, 1), self.plan[1],
                                               Placement(1, 2, 1), *self.plan[3:]))
        self.rejected("lead_not_attending",
                      roster=(replace(self.roster[0], status=5), *self.roster[1:]),
                      admitted_reserves=(1,))

    def test_bad_positions_and_bounds(self):
        self.rejected("duplicate_slot", plan=self.plan[:-1] + (Placement(self.guest, 2, 1),))
        self.rejected("raid_capacity", plan=self.plan[:-1] + (Placement(self.guest, 2, 4),))
        for raid, slot in ((1, 0), (0, 1), (3, 1), (1, 41), (True, 1)):
            with self.subTest(raid=raid, slot=slot), self.assertRaises(InvalidAssignment):
                Placement(1, raid, slot)

    def test_event_wide_character_identity_and_unknown_signups(self):
        alias = replace(self.roster[5], character="a")
        self.rejected("duplicate_character", roster=self.roster[:5] + (alias, self.roster[6]))
        self.rejected("unknown_member", plan=self.plan + (Placement(999, 0, 0),))
        self.rejected("duplicate_candidate", roster=self.roster + (self.roster[0],))
        self.rejected("ineligible", plan=self.plan + (Placement(6, 0, 0),))

    def test_reserve_requires_explicit_promotion(self):
        moved = self.plan[:4] + (Placement(5, 1, 3), self.plan[5])
        self.rejected("reserve_not_admitted", plan=moved)
        self.assertIn(Placement(5, 1, 3), self.validate(moved, admitted_reserves=(5,)))
        self.rejected("reserve_admission", admitted_reserves=(2,))

    def test_role_limits_and_combined_dps(self):
        self.rejected("role_limit", roster=self.roster[:5] +
                      (replace(self.roster[5], role="T"), self.roster[6]))
        limits = (replace(self.raids[0], limits=(("D", 1),)), self.raids[1])
        roster = (self.roster[0], replace(self.roster[1], role="R"),
                  *self.roster[2:])
        moved = self.plan[:4] + (Placement(5, 1, 3), self.plan[5])
        self.rejected("role_limit", raids=limits, roster=roster,
                      plan=moved, admitted_reserves=(5,))

    def test_locked_positions_cannot_move_or_disappear(self):
        self.assertEqual(len(self.validate(locked=(self.plan[1],))), 6)
        self.rejected("locked_placement", locked=(self.plan[1],),
                      plan=self.plan[:1] + self.plan[2:])
        self.rejected("locked_placement", locked=(Placement(2, 1, 3),))
        self.rejected("lock", locked=(self.plan[1], self.plan[1]))

    def test_input_validation_rejects_bool_and_type_confusion(self):
        for key in (True, 0, -1, "1", "guest-" + "g" * 64):
            with self.subTest(key=key), self.assertRaises(InvalidAssignment):
                Candidate(key, "key", "H", "", 6)
        for limits in ((("T", True),), (("T", 1), ("T", 2)), (("X", 1),)):
            with self.subTest(limits=limits), self.assertRaises(InvalidAssignment):
                RaidLimit(1, 3, limits)
        with self.assertRaises(InvalidAssignment):
            RaidLimit(1, 41)
        with self.assertRaises(InvalidAssignment):
            RaidLimit(1, 40, lead=self.guest)

    def test_freshness_signature_binds_all_inputs_and_is_canonical(self):
        args = dict(guild_id="g1", event_id="e1", revision=7, raids=self.raids,
                    signup_source="a"*64, profile_source="b"*64,
                    capability_source="c"*64)
        digest = source_signature(**args)
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, source_signature(**dict(args, raids=(
            replace(self.raids[1], limits=tuple(reversed(self.raids[1].limits))),
            self.raids[0]))))
        for key, changed in (("guild_id", "g2"), ("event_id", "e2"), ("revision", 8),
                             ("signup_source", "d"*64), ("profile_source", "d"*64),
                             ("capability_source", "d"*64),
                             ("raids", (replace(self.raids[0], capacity=4), self.raids[1]))):
            with self.subTest(key=key):
                self.assertNotEqual(digest, source_signature(**dict(args, **{key: changed})))
        with self.assertRaisesRegex(InvalidAssignment, "^source$"):
            source_signature(**dict(args, capability_source="unverified"))

    def test_full_two_times_forty_and_shared_reserve(self):
        raids = (RaidLimit(1, 40, lead=1), RaidLimit(2, 40, lead=41))
        roster = tuple(Candidate(i, str(i), "D", "", 6 if i <= 80 else 5)
                       for i in range(1, 82))
        plan = tuple(Placement(i, 1 + (i-1)//40, 1 + (i-1)%40)
                     for i in range(1, 81)) + (Placement(81, 0, 0),)
        self.assertEqual(len(self.validate(plan, raids, roster,
                                           authorized_leads=(1, 41))), 81)


if __name__ == "__main__":
    unittest.main()
