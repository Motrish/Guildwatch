from dataclasses import replace
import unittest

from test_warcraft_logs_contract import fixture, CODE, GUILD, NOW, ZONES
from warcraft_logs_contract import ContractError, GuildIdentity, parse_fights, parse_report
from warcraft_logs_views import CalendarEvent, calendar_candidates, character_history, progression


class WarcraftLogsViewsTest(unittest.TestCase):
    def setUp(self):
        raw = fixture()
        self.report = parse_report(raw, GUILD, ZONES)
        self.fights = parse_fights(raw["fights"], self.report)
        self.reports = [(self.report, self.fights)]
        self.mappings = {(CODE, 5): "verified-character"}

    def test_progress_only_final_confirmed_kills_and_no_inferred_totals(self):
        data = progression(GUILD, self.reports * 2)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["first_observed_kill_ms"], self.fights[1].end_ms)
        self.assertIsNone(data[0]["boss_total"])
        self.assertNotIn("kill_count", data[0])
        self.assertEqual(progression(GUILD, [(self.report, (self.fights[0], self.fights[2]))]), [])

    def test_progress_difficulty_context_and_cross_guild_rejected(self):
        other_fight = replace(self.fights[1], fight_id=99, difficulty=2)
        groups = progression(GUILD, [(self.report, (*self.fights, other_fight))])
        self.assertEqual([g["difficulty"] for g in groups], [1, 2])
        with self.assertRaisesRegex(ContractError, "guild_mismatch"):
            progression(GuildIdentity(999, "forever-pve", "eu"), self.reports)

    def test_calendar_candidates_only_visible_same_guild_zone_time_and_confirmed_overlap(self):
        event = CalendarEvent("event1", GUILD, 3001, NOW - 700000, NOW + 100000,
                              frozenset({"verified-character"}), True, False)
        events = [event, replace(event, event_id="event2"), replace(event, event_id="hidden", visible=False),
                  replace(event, event_id="deleted", deleted=True), replace(event, event_id="wrong-zone", zone_id=7),
                  replace(event, event_id="wrong-time", start_ms=NOW+1000, end_ms=NOW+2000),
                  replace(event, event_id="wrong-character", confirmed_character_keys=frozenset({"other"})),
                  replace(event, event_id="wrong-guild", guild=GuildIdentity(999, "forever-pve", "eu"))]
        self.assertEqual(calendar_candidates(self.report, self.fights, self.mappings, events),
                         [{"event_id": "event1", "participant_overlap": 1},
                          {"event_id": "event2", "participant_overlap": 1}])
        self.assertEqual(calendar_candidates(self.report, self.fights, {}, events), [])

    def test_history_report_local_mapping_and_unknown_metrics(self):
        data = character_history(GUILD, self.reports * 2, self.mappings, "verified-character")
        self.assertEqual([d["outcome"] for d in data], ["kill", "wipe"])
        self.assertEqual(data[1]["spec"], "Restoration")
        self.assertTrue(all(d["parse_percent"] is None and d["dps"] is None and d["hps"] is None for d in data))
        self.assertEqual(character_history(GUILD, self.reports, {("B"*16, 5): "verified-character"},
                                           "verified-character"), [])
        self.assertEqual(character_history(GUILD, self.reports, self.mappings, "FixturePlayer"), [])
        ambiguous = replace(self.fights[1], participants=((5, "Restoration"), (6, "Elemental")))
        rows = character_history(GUILD, [(self.report, (ambiguous,))],
                                 {**self.mappings, (CODE, 6): "verified-character"}, "verified-character")
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
