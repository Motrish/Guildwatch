"""Offline Phase 2 negative regressions; no database, live API or deployment.

All eligibility overrides are scoped mocks with an inert DB double. This suite
never authorizes or attempts a real AH activation, tracker release or migration.
"""
import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import quest_tracker as tracker
from auctionhouse import settings as ah
from scripts import live_qa as qa


class Phase2AHFailClosedTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(ah.DEFAULT, revision=3)
        self.context = dict(guild="fixture-guild", realm="Forever:EU:PvE:Alliance",
                            market=["eu", 2, 111, "alliance"], credentials="fixture-digest")
        self.sid = "fixture-session"
        self.secret = "fixture-signing-material"
        self.now = 1000
        self.token = ah._review_token(self.saved, self.context, self.sid, self.secret, self.now)
        self.form = dict(revision="3", enabled="1", provider="none", model="", ai_key="",
                         poll_minutes="30", ai_minutes="30", news_minutes="15",
                         ai_daily_limit="120", confirm_activation="auctionhouse",
                         preflight_token=self.token)

    def rejected(self, *, ready=True, saved=None, context=None, blocker=None,
                 form=None, worker=True, sid=None, now=None):
        db = Mock(spec=["execute"])
        with patch.object(ah, "RUNTIME_READY", ready), \
             patch.object(ah, "OPTIONAL_RUNTIME_READY", False), \
             patch.object(ah, "load", return_value=self.saved if saved is None else saved), \
             patch.object(ah, "activation_context",
                          return_value=(self.context if context is None else context, blocker)) as ctx:
            with self.assertRaises(ah.Conflict):
                ah.save(db, self.form if form is None else form,
                        sid=self.sid if sid is None else sid, secret=self.secret,
                        external_worker=worker, now=self.now if now is None else now)
            if not ready:
                ctx.assert_not_called()
        db.execute.assert_not_called()  # neither settings nor receipt written

    def test_valid_review_cannot_override_closed_deployment_gate(self):
        self.rejected(ready=False)

    def test_context_drift_between_preflight_and_save_never_writes(self):
        variants = [
            dict(self.context, guild="different-guild"),
            dict(self.context, credentials="rotated-digest"),
            dict(self.context, market=["eu", 2, 999, "alliance"]),
        ]
        for context in variants:
            with self.subTest(context=context):
                self.rejected(context=context)
        for blocker in ("site", "market", "module", "blizzard"):
            with self.subTest(blocker=blocker):
                self.rejected(blocker=blocker)

    def test_ineligible_worker_and_expired_or_future_review_never_write(self):
        self.rejected(worker=False)
        self.rejected(now=self.now + ah.PREFLIGHT_TTL + 1)
        self.rejected(now=self.now - 1)
        self.rejected(sid="different-session")

    def test_options_or_changed_revision_cannot_reuse_basis_review(self):
        for changes in (dict(news_enabled="1"),
                        dict(provider="openai", model="fixture-model", ai_key="fixture-key"),
                        dict(revision="2")):
            with self.subTest(changes=changes):
                self.rejected(form=dict(self.form, **changes))

    def test_existing_receipt_is_invalidated_by_target_or_revision_drift(self):
        value = dict(self.saved, enabled=True)
        old_receipt = ah.receipt(value, self.context)
        cases = [
            (dict(value, revision=4), self.context),
            (value, dict(self.context, guild="different-guild")),
            (value, dict(self.context, credentials="rotated-digest")),
            (value, dict(self.context, market=["eu", 2, 999, "alliance"])),
        ]
        for candidate, context in cases:
            with self.subTest(candidate=candidate, context=context):
                db = Mock(spec=["execute"])
                db.execute.return_value.fetchone.return_value = (old_receipt,)
                with patch.object(ah, "RUNTIME_READY", True), \
                     patch.object(ah, "OPTIONAL_RUNTIME_READY", False), \
                     patch.object(ah, "load", return_value=candidate), \
                     patch.object(ah, "activation_context", return_value=(context, None)):
                    self.assertIsNone(ah.active_config(db))
                db.execute.assert_called_once_with(
                    "SELECT value FROM portal_config WHERE name=%s", (ah.RECEIPT,))


class Phase2TrackerEvidenceTests(unittest.TestCase):
    def test_duplicate_records_do_not_turn_missing_flags_into_negative_evidence(self):
        snapshot = dict(data=dict(records=[dict(id=94859), dict(id=94859)], total=2))
        result = tracker.legendary(snapshot)
        self.assertFalse(result["known"])
        self.assertEqual(result["done"], 1)
        self.assertEqual(result["steps"][1]["state"], "unknown")

    def test_boolean_and_string_ids_and_totals_are_not_authoritative(self):
        for records, total in (([dict(id=True)], 1), ([dict(id="94859")], 1),
                               ([dict(id=94859)], True), ([dict(id=94859)], "1")):
            with self.subTest(records=records, total=total):
                result = tracker.legendary(dict(data=dict(records=records, total=total)))
                self.assertFalse(result["known"])
                self.assertEqual(result["steps"][1]["state"], "unknown")
                self.assertEqual(result["done"], int(type(records[0]["id"]) is int))

    def test_completed_evidence_wins_over_stale_active_flag(self):
        snapshot = dict(data=dict(records=[dict(id=94859)], total=10))
        active = dict(data=dict(active_records=[dict(id=94859), dict(id=94862)]))
        result = tracker.legendary(snapshot, active)
        self.assertEqual([step["state"] for step in result["steps"][:3]],
                         ["done", "active", "unknown"])
        self.assertFalse(result["finished"])


class Phase2QAEvidenceTests(unittest.TestCase):
    def test_report_counts_nonpasses_separately_and_cannot_overwrite(self):
        report = qa.Report(argparse.Namespace(commit="a" * 40, role="admin", p0_staging=True))
        for status in ("PASS", "FAIL", "SKIP", "MANUAL"):
            report.add([85], "fixture check", status, "synthetic observation")
        with tempfile.TemporaryDirectory() as parent:
            path = Path(parent) / "evidence"
            report.write(path)
            before = {p.name: p.read_bytes() for p in path.iterdir()}
            saved = json.loads(before["report.json"])
            self.assertEqual(saved["summary"], dict(PASS=1, FAIL=1, SKIP=1, MANUAL=1))
            self.assertEqual(saved["operator_supplied_commit"], "a" * 40)
            self.assertIn(b"SKIP and MANUAL are not PASS", before["report.md"])
            report.add([85], "later fixture check", "PASS", "must not overwrite")
            with self.assertRaises(FileExistsError):
                report.write(path)
            self.assertEqual(before, {p.name: p.read_bytes() for p in path.iterdir()})

    def test_authenticated_profile_requires_interactive_terminal_before_http(self):
        with tempfile.TemporaryDirectory() as parent, \
             patch.object(qa.sys.stdin, "isatty", return_value=False), \
             patch.object(qa.getpass, "getpass") as prompt, \
             patch.object(qa, "run_http") as network:
            output = Path(parent) / "no-evidence"
            with self.assertRaisesRegex(SystemExit, "Interactive terminal required"):
                qa.main(["--url", "https://stage.invalid", "--role", "member",
                         "--output", str(output)])
            prompt.assert_not_called()
            network.assert_not_called()
            self.assertFalse(output.exists())

    def test_invalid_session_cookie_never_reaches_network_or_report(self):
        with tempfile.TemporaryDirectory() as parent, \
             patch.object(qa.sys.stdin, "isatty", return_value=True), \
             patch.object(qa.getpass, "getpass", return_value="invalid; injected=fixture"), \
             patch.object(qa, "run_http") as network:
            output = Path(parent) / "no-evidence"
            with self.assertRaisesRegex(SystemExit, "Invalid session cookie format"):
                qa.main(["--url", "https://stage.invalid", "--role", "member",
                         "--output", str(output)])
            network.assert_not_called()
            self.assertFalse(output.exists())

    def test_failure_is_nonzero_and_manual_cases_remain_unaccepted(self):
        def fake_read(args, base, report, cookie):
            report.add([85], "fixture PASS", "PASS", "synthetic observation")
            report.add([85], "fixture FAIL", "FAIL", "synthetic observation")
            report.add([85], "fixture SKIP", "SKIP", "synthetic observation")
            return Mock(), []

        with tempfile.TemporaryDirectory() as parent, \
             patch.object(qa, "run_http", side_effect=fake_read), \
             patch.object(qa, "browser_checks"), patch.object(qa, "local_checks"), \
             patch.object(qa, "service_checks"), contextlib.redirect_stdout(io.StringIO()):
            output = Path(parent) / "evidence"
            result = qa.main(["--url", "https://stage.invalid", "--output", str(output)])
            self.assertEqual(result, 1)
            saved = json.loads((output / "report.json").read_text())
            self.assertEqual(saved["summary"]["PASS"], 1)
            self.assertEqual(saved["summary"]["FAIL"], 1)
            self.assertEqual(saved["summary"]["SKIP"], 1)
            self.assertGreater(saved["summary"]["MANUAL"], 0)


if __name__ == "__main__":
    unittest.main()
