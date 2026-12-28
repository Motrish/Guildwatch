import unittest
from unittest.mock import Mock, patch

from scripts.wcl_live_acceptance import main, probe
from warcraft_logs_contract import (
    ContractError, DETAIL_QUERY, FOREVER_ONYXIA_ZONE, GuildIdentity, METRIC_QUERY,
    PAGE_QUERY, get_page, get_report, live_hint, metric_shape, parse_fights, parse_report,
)

NOW = 1_800_000_000_000
CODE = "A" * 16
GUILD = GuildIdentity(123, "forever-pve", "eu")
ZONES = {FOREVER_ONYXIA_ZONE}


def fixture():
    return {
        "code": CODE, "visibility": "public", "zone": {"id": 3001, "name": "Onyxia"},
        "guild": {"id": 123, "server": {"slug": "forever-pve", "region": {"slug": "EU"}}},
        "startTime": NOW - 600000, "endTime": NOW - 1000,
        "fights": [
            {"id": 1, "encounterID": 88, "name": "Fixture", "difficulty": 1, "startTime": 0,
             "endTime": 100000, "inProgress": False, "kill": False, "bossPercentage": 12.5,
             "friendlyPlayers": [5], "friendlySpecs": ["Restoration"]},
            {"id": 2, "encounterID": 88, "name": "Fixture", "difficulty": 1, "startTime": 110000,
             "endTime": 220000, "inProgress": False, "kill": True, "bossPercentage": 0,
             "friendlyPlayers": [5], "friendlySpecs": []},
            {"id": 3, "encounterID": 88, "name": "Fixture", "difficulty": 1, "startTime": 500000,
             "endTime": 599000, "inProgress": True, "kill": False, "bossPercentage": 65,
             "friendlyPlayers": [5], "friendlySpecs": ["Restoration"]},
        ],
        "masterData": {"actors": [
            {"id": 5, "type": "Player", "name": "FixturePlayer", "server": "FixtureRealm", "gameID": 1234},
            {"id": 6, "type": "NPC", "name": "FixtureNPC", "server": None, "gameID": 1234},
        ]},
    }


def response(raw):
    return {"reportData": {"report": raw}}


def page_response(rows, page=1, more=False):
    return {"reportData": {"reports": {"data": rows, "current_page": page, "has_more_pages": more}}}


class WarcraftLogsContractTest(unittest.TestCase):
    def setUp(self):
        self.raw = fixture()
        self.client = Mock()

    def detail(self):
        self.client.query.return_value = response(self.raw)
        return get_report(self.client, CODE, GUILD, ZONES)

    def test_exact_identity_and_quota_public_queries(self):
        report, fights, actors = self.detail()
        self.assertEqual(report.url, "https://forever.warcraftlogs.com/reports/" + CODE)
        self.assertEqual([f.outcome for f in fights], ["in_progress", "kill", "wipe"])
        self.assertEqual(fights[-1].start_ms, self.raw["startTime"])
        self.assertEqual(actors[0].report_code, CODE)
        self.assertEqual(len(actors), 1)
        self.assertEqual(fights[1].participants, ((5, None),))
        self.client.query.assert_called_once_with(DETAIL_QUERY, {"code": CODE})
        for query in (DETAIL_QUERY, PAGE_QUERY, METRIC_QUERY):
            self.assertIn("rateLimitData", query)
        self.assertIn("allowUnlisted: false", DETAIL_QUERY)
        self.assertIn("allowUnlisted: false", METRIC_QUERY)

    def test_private_wrong_guild_realm_region_zone_and_code_rejected(self):
        for change in (
            {"visibility": "private"}, {"visibility": "unlisted"}, {"visibility": None},
            {"guild": None}, {"guild": {"id": 321, "server": self.raw["guild"]["server"]}},
            {"guild": {"id": 123, "server": {"slug": "another", "region": {"slug": "eu"}}}},
            {"guild": {"id": 123, "server": {"slug": "forever-pve", "region": {"slug": "us"}}}},
            {"zone": {"id": 1, "name": "Other"}}, {"code": "B" * 16},
        ):
            with self.subTest(change=change):
                with self.assertRaises(ContractError):
                    parse_report(dict(self.raw, **change), GUILD, ZONES, CODE)
        with self.assertRaises(ContractError):
            get_report(self.client, "../private", GUILD, ZONES)
        self.client.query.assert_not_called()

    def test_live_recent_stale_inactive_and_no_false_wipe(self):
        report, fights, _ = self.detail()
        hint = live_hint(report, fights, now_ms=NOW, observed_ms=NOW)
        self.assertEqual(hint["state"], "live")
        self.assertEqual(hint["poll_seconds"], 300)
        self.assertEqual([a["outcome"] for a in hint["attempts"]], ["kill", "wipe"])
        self.assertEqual(hint["attempts"][-1]["wipe_health_percent"], 12.5)
        self.assertEqual(live_hint(report, fights[1:], now_ms=NOW, observed_ms=NOW)["state"], "recent")
        self.assertEqual(live_hint(report, fights, now_ms=NOW + 601000, observed_ms=NOW)["state"], "stale")
        inactive = live_hint(report, fights, now_ms=NOW + 1801000, observed_ms=NOW)
        self.assertEqual(inactive["state"], "inactive")
        self.assertIsNone(inactive["report_url"])
        self.assertEqual(inactive["attempts"], [])
        self.assertEqual(inactive["poll_seconds"], 900)

    def test_null_kill_progress_health_are_not_fabricated(self):
        self.raw["fights"][0]["bossPercentage"] = None
        self.raw["fights"][1]["kill"] = None
        self.raw["fights"][2]["inProgress"] = None
        report, fights, _ = self.detail()
        hint = live_hint(report, fights, now_ms=NOW, observed_ms=NOW)
        self.assertEqual(hint["state"], "recent")
        self.assertEqual([a["outcome"] for a in hint["attempts"]], ["wipe"])
        self.assertIsNone(hint["attempts"][0]["wipe_health_percent"])

    def test_invalid_fight_payload_and_duplicate_ids(self):
        report = parse_report(self.raw, GUILD, ZONES)
        raw = self.raw["fights"]
        self.assertEqual(len(parse_fights(raw + [raw[0]], report)), 3)
        for change in ({"kill": 1}, {"bossPercentage": 101}, {"bossPercentage": float("nan")},
                       {"bossPercentage": 10**400}, {"endTime": -1}, {"friendlyPlayers": [5, 5]}):
            with self.subTest(change=change):
                with self.assertRaises(ContractError):
                    parse_fights([dict(raw[0], **change)], report)
        with self.assertRaisesRegex(ContractError, "fight_conflict"):
            parse_fights(raw + [dict(raw[0], kill=True)], report)

    def test_pagination_filters_scope_and_bounds(self):
        self.client.query.return_value = page_response([self.raw, self.raw, dict(self.raw, visibility="private"),
                                                       dict(self.raw, zone={"id": 1})], more=True)
        page, more, skipped = get_page(self.client, GUILD, 3001, 1, NOW - 600000, NOW)
        self.assertEqual([r.code for r in page], [CODE])
        self.assertTrue(more)
        self.assertEqual(skipped, 2)
        self.assertEqual(self.client.query.call_args.args[1]["guild"], 123)
        for payload in (page_response([], page=2), page_response([], more=1), page_response([self.raw]*11)):
            self.client.query.return_value = payload
            with self.assertRaises(ContractError):
                get_page(self.client, GUILD, 3001, 1, 0, NOW)

    def test_metric_probe_requires_final_kill_and_rechecks_public_scope(self):
        report, fights, _ = self.detail()
        self.client.reset_mock()
        with self.assertRaises(ContractError):
            metric_shape(self.client, report, fights[0])
        self.client.query.assert_not_called()
        self.client.query.return_value = response(dict(self.raw, damage={"secretish": "not output"}, healing=None,
                                                      rankings=[]))
        self.assertEqual(metric_shape(self.client, report, fights[1]),
                         {"damage": "object", "healing": "unavailable", "rankings": "empty"})
        self.client.query.return_value = response(dict(self.raw, visibility="private"))
        with self.assertRaises(ContractError):
            metric_shape(self.client, report, fights[1])

    def test_operator_probe_bounded_and_sanitized(self):
        self.client.verify_forever.return_value = True
        self.client.query.side_effect = [response(self.raw), page_response([self.raw]),
                                         response(dict(self.raw, damage={}, healing=[], rankings=None))]
        result = probe(self.client, CODE, GUILD, include_metrics=True, clock=lambda: NOW / 1000)
        self.assertEqual(self.client.query.call_count, 3)
        self.assertFalse(result["activation_authorized"])
        self.assertEqual(result["public_probe"], "pass")
        self.assertEqual(result["sample_status"], "complete")
        self.assertEqual(result["sample_missing"], [])
        self.assertEqual(result["report_contract"]["completed_attempts_with_resolved_actors"], 2)
        self.assertEqual(result["guild_page"]["status"], "sample_found")
        self.assertTrue(result["live_hint"]["real_live_report_observed"])
        for sensitive in (CODE, "FixturePlayer", "FixtureRealm"):
            self.assertNotIn(sensitive, str(result))

    def _probe_without_metrics(self):
        self.client.verify_forever.return_value = True
        self.client.query.side_effect = [response(self.raw), page_response([self.raw])]
        result = probe(self.client, CODE, GUILD, clock=lambda: NOW / 1000)
        self.assertEqual(self.client.query.call_count, 2)
        return result

    def test_operator_sample_requires_known_completed_attempt(self):
        for fight in self.raw["fights"]:
            fight["inProgress"] = True
        result = self._probe_without_metrics()
        self.assertEqual(result["sample_status"], "incomplete")
        self.assertEqual(result["report_contract"]["status"], "incomplete")
        self.assertIn("no_completed_boss_attempt", result["sample_missing"])
        self.assertTrue(result["live_hint"]["real_live_report_observed"])

    def test_operator_sample_rejects_unknown_outcomes(self):
        for fight in self.raw["fights"]:
            fight["kill"] = None
        result = self._probe_without_metrics()
        self.assertEqual(result["sample_status"], "incomplete")
        self.assertIn("no_completed_boss_attempt", result["sample_missing"])

    def test_operator_sample_requires_actor_reference_on_completed_attempt(self):
        for fight in self.raw["fights"]:
            if not fight["inProgress"]:
                fight["friendlyPlayers"] = []
        result = self._probe_without_metrics()
        self.assertEqual(result["report_contract"]["referenced_actor_ids"], 1)
        self.assertEqual(result["report_contract"]["completed_attempts_with_resolved_actors"], 0)
        self.assertEqual(result["sample_status"], "incomplete")
        self.assertIn("no_completed_attempt_with_resolved_actor", result["sample_missing"])

    def test_operator_sample_rejects_unresolved_actor_even_with_other_valid_attempt(self):
        self.raw["fights"][0]["friendlyPlayers"] = [999]
        result = self._probe_without_metrics()
        self.assertEqual(result["report_contract"]["completed_attempts_with_resolved_actors"], 1)
        self.assertEqual(result["sample_status"], "incomplete")
        self.assertIn("unresolved_actor_ids", result["sample_missing"])
        self.assertNotIn("999", str(result))

    def test_operator_sample_reports_missing_page_and_sanitized_failure_time(self):
        self.client.verify_forever.return_value = True
        self.client.query.side_effect = [response(self.raw), page_response([], more=True)]
        result = probe(self.client, CODE, GUILD, clock=lambda: NOW / 1000)
        self.assertEqual(result["sample_missing"], ["sample_not_on_first_page"])
        self.assertEqual(result["sample_status"], "incomplete")
        self.client.query.side_effect = ContractError("fixture_error")
        evidence = {}
        with self.assertRaises(ContractError):
            probe(self.client, CODE, GUILD, clock=lambda: NOW / 1000, evidence=evidence)
        self.assertEqual(evidence["sample_status"], "incomplete")
        self.assertEqual(evidence["observed_utc"], result["observed_utc"])
        self.assertFalse(evidence["activation_authorized"])
        self.assertNotIn(CODE, str(evidence))

    def test_failed_identity_stops_before_page_or_metrics(self):
        self.client.verify_forever.return_value = True
        self.client.query.return_value = response(dict(self.raw, visibility="private"))
        evidence = {}
        with self.assertRaises(ContractError):
            probe(self.client, CODE, GUILD, include_metrics=True, evidence=evidence)
        self.assertEqual(self.client.query.call_count, 1)
        self.assertNotIn("guild_page", evidence)

    def test_dry_run_no_credentials_or_runtime_import(self):
        with patch("builtins.input", side_effect=AssertionError), patch("getpass.getpass", side_effect=AssertionError):
            self.assertEqual(main([]), 0)

if __name__ == "__main__":
    unittest.main()
