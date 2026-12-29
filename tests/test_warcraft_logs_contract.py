import io
import json
import sys
import types
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import Mock, patch

from scripts.wcl_live_acceptance import main, probe
from warcraft_logs_contract import (
    ContractError, DETAIL_QUERY, FOREVER_ONYXIA_ZONE, FOREVER_BARROW_DEEPS_ZONE,
    FOREVER_ACCEPTANCE_ZONES, GuildIdentity, METRIC_QUERY, PUBLIC_PROBE_QUERY,
    PAGE_QUERY, get_page, get_report, live_hint, metric_shape, parse_fights, parse_report,
    verify_public_sample,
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
        for query in (PUBLIC_PROBE_QUERY, DETAIL_QUERY, PAGE_QUERY, METRIC_QUERY):
            self.assertIn("rateLimitData", query)
        self.assertIn("allowUnlisted: false", PUBLIC_PROBE_QUERY)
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
        self.client.query.side_effect = [response(self.raw), response(self.raw), page_response([self.raw]),
                                         response(dict(self.raw, damage={}, healing=[], rankings=None))]
        result = probe(self.client, CODE, GUILD, include_metrics=True, clock=lambda: NOW / 1000)
        self.assertEqual(self.client.query.call_count, 4)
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
        self.client.query.side_effect = [response(self.raw), response(self.raw), page_response([self.raw])]
        result = probe(self.client, CODE, GUILD, clock=lambda: NOW / 1000)
        self.assertEqual(self.client.query.call_count, 3)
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
        self.client.query.side_effect = [response(self.raw), response(self.raw), page_response([], more=True)]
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
        self.client.query.side_effect = [response(self.raw), response(dict(self.raw, visibility="private"))]
        evidence = {}
        with self.assertRaises(ContractError):
            probe(self.client, CODE, GUILD, include_metrics=True, evidence=evidence)
        self.assertEqual(self.client.query.call_count, 2)
        self.assertNotIn("guild_page", evidence)


    def test_allowed_barrow_deeps_sample_uses_exact_zone_and_scope(self):
        # Fictional fixture with the authenticated realm/zone *shape*, no real actor data.
        self.raw["zone"] = {"id": FOREVER_BARROW_DEEPS_ZONE, "name": "Barrow Deeps"}
        self.raw["guild"]["server"]["slug"] = "normal"
        identity = GuildIdentity(123, "normal", "eu")
        self.client.query.side_effect = [
            response(self.raw), response(self.raw), page_response([self.raw]),
            response(dict(self.raw, damage={}, healing=[], rankings=None)),
        ]
        result = probe(self.client, CODE, identity, expected_zone=FOREVER_BARROW_DEEPS_ZONE,
                       include_metrics=True, clock=lambda: NOW / 1000)
        self.assertEqual(FOREVER_ACCEPTANCE_ZONES, {3001, 3003})
        self.assertEqual(result["expected_zone_id"], 3003)
        self.assertEqual(result["report_contract"]["zone_id"], 3003)
        self.assertEqual(result["sample_status"], "complete")
        self.assertFalse(result["activation_authorized"])
        calls = self.client.query.call_args_list
        self.assertEqual([call.args[0] for call in calls],
                         [PUBLIC_PROBE_QUERY, DETAIL_QUERY, PAGE_QUERY, METRIC_QUERY])
        self.assertEqual(calls[2].args[1]["zone"], 3003)
        self.assertEqual(calls[2].args[1]["guild"], 123)

    def test_unknown_zone_rejected_before_network_and_exact_zone_changes_rejected(self):
        for zone in (3002, True, 3003.0, "3003"):
            with self.subTest(zone=zone), self.assertRaisesRegex(ContractError, "zone_not_verified"):
                verify_public_sample(self.client, CODE, zone)
        self.client.query.assert_not_called()
        self.client.query.return_value = response(self.raw)
        with self.assertRaises(ContractError) as error:
            verify_public_sample(self.client, CODE, FOREVER_BARROW_DEEPS_ZONE)
        self.assertEqual(error.exception.field_path, "reportData.report.zone.id")
        self.client.reset_mock()
        self.client.query.side_effect = [response(self.raw),
            response(dict(self.raw, zone={"id": 3003, "name": "Barrow Deeps"}))]
        with self.assertRaisesRegex(ContractError, "zone_not_verified"):
            probe(self.client, CODE, GUILD, clock=lambda: NOW / 1000)
        self.assertEqual(self.client.query.call_count, 2)
        with self.assertRaisesRegex(ContractError, "zone_not_verified"):
            parse_report(dict(self.raw, zone={"id": 3002, "name": "Fixture"}), GUILD, {3002})

    def test_private_or_wrong_code_probe_stops_before_details(self):
        for change in ({"visibility": "private"}, {"visibility": "unlisted"}, {"code": "B" * 16}):
            with self.subTest(change=change):
                self.client.reset_mock()
                self.client.query.return_value = response(dict(self.raw, **change))
                with self.assertRaises(ContractError):
                    probe(self.client, CODE, GUILD, clock=lambda: NOW / 1000)
                self.client.query.assert_called_once_with(PUBLIC_PROBE_QUERY, {"code": CODE})

    def test_field_path_for_null_guild_server_region_and_actor_or_fight(self):
        guild = self.raw["guild"]
        cases = (
            ({"guild": None}, "guild_required", "reportData.report.guild"),
            ({"guild": "UNTRUSTED"}, "object", "reportData.report.guild"),
            ({"guild": dict(guild, server=None)}, "object", "reportData.report.guild.server"),
            ({"guild": dict(guild, server={"slug": "normal", "region": None})},
             "object", "reportData.report.guild.server.region"),
            ({"guild": dict(guild, id=321)}, "guild_mismatch", "reportData.report.guild.id"),
            ({"guild": dict(guild, server={"slug": "wrong", "region": {"slug": "EU"}})},
             "guild_mismatch", "reportData.report.guild.server.slug"),
            ({"guild": dict(guild, server={"slug": "forever-pve", "region": {"slug": "US"}})},
             "guild_mismatch", "reportData.report.guild.server.region.slug"),
            ({"masterData": None}, "object", "reportData.report.masterData"),
            ({"masterData": {"actors": ["UNTRUSTED"]}}, "object", "reportData.report.masterData.actors[]"),
            ({"fights": [None]}, "object", "reportData.report.fights[]"),
            ({"fights": [dict(self.raw["fights"][0], bossPercentage="UNTRUSTED")]},
             "number", "reportData.report.fights[].bossPercentage"),
        )
        for change, code, path in cases:
            with self.subTest(path=path, code=code):
                self.client.query.return_value = response(dict(self.raw, **change))
                with self.assertRaises(ContractError) as error:
                    get_report(self.client, CODE, GUILD, ZONES)
                self.assertEqual(str(error.exception), code)
                self.assertEqual(error.exception.field_path, path)
                self.assertNotIn("UNTRUSTED", str(error.exception))

    def test_cli_field_diagnostic_and_missing_runtime_dependency_are_sanitized(self):
        module = types.ModuleType("warcraft_logs")
        module.WarcraftLogsError = type("WarcraftLogsError", (Exception,), {})
        module.validate_credentials = Mock()
        module.Client = Mock(return_value=self.client)
        raw = dict(self.raw, zone={"id": 3003, "name": "Barrow Deeps"})
        self.client.query.side_effect = [response(raw), response(dict(raw, guild=None))]
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(sys.modules, {"warcraft_logs": module}), \
                patch("sys.stdin.isatty", return_value=True), patch("sys.stderr.isatty", return_value=True), \
                patch("builtins.input", side_effect=["LIVE-TEST", CODE, "123", "normal", "EU"]), \
                patch("getpass.getpass", side_effect=["fictional-client", "fictional-secret"]), \
                redirect_stdout(out):
            self.assertEqual(main(["--execute", "--zone", "3003"]), 2)
        result = json.loads(out.getvalue())
        self.assertEqual(result["error_code"], "guild_required")
        self.assertEqual(result["error_field"], "reportData.report.guild")
        self.assertEqual(result["error_stage"], "report_contract")
        self.assertEqual(result["public_probe"], "pass")
        self.assertFalse(result["activation_authorized"])
        for sensitive in (CODE, "fictional-client", "fictional-secret"):
            self.assertNotIn(sensitive, out.getvalue())
        # Missing import before credentials; no traceback or module-derived data.
        with patch.dict(sys.modules, {"warcraft_logs": None}), \
                redirect_stderr(err), patch("sys.stdin.isatty", return_value=True), \
                patch("sys.stderr.isatty", return_value=True), patch("builtins.input", return_value="LIVE-TEST"), \
                patch("getpass.getpass", side_effect=AssertionError):
            self.assertEqual(main(["--execute"]), 2)
        self.assertIn("runtime dependency missing", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_cli_malformed_zone_rejected_before_credentials(self):
        with patch("builtins.input", side_effect=AssertionError), patch("getpass.getpass", side_effect=AssertionError), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(["--execute", "--zone", "3002"])
        self.assertEqual(error.exception.code, 2)

    def test_metric_scope_rechecks_exact_zone_and_rejects_unverified_zone(self):
        from dataclasses import replace
        report, fights, _ = self.detail()
        selected = next(f for f in fights if f.outcome == "kill")
        self.client.reset_mock()
        with self.assertRaisesRegex(ContractError, "zone_not_verified"):
            metric_shape(self.client, replace(report, zone_id=3002), selected)
        self.client.query.assert_not_called()
        self.client.query.return_value = response(dict(self.raw, zone={"id": 3003, "name": "Barrow Deeps"}))
        with self.assertRaises(ContractError) as error:
            metric_shape(self.client, report, selected)
        self.assertEqual(error.exception.field_path, "reportData.report.zone.id")

    def test_dry_run_no_credentials_or_runtime_import(self):
        with patch("builtins.input", side_effect=AssertionError), patch("getpass.getpass", side_effect=AssertionError):
            self.assertEqual(main([]), 0)

if __name__ == "__main__":
    unittest.main()
