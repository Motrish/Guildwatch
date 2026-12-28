from pathlib import Path
import unittest

from warcraft_logs_poll_policy import plan_refresh


NOW = 1_800_000_000


def decide(**changes):
    kwargs = dict(now_s=NOW, state="live", last_attempt_s=NOW-300,
                  consecutive_failures=0, retry_not_before_s=None,
                  quota_not_before_s=None, lease_until_s=None,
                  module_enabled=True, contract_verified=True,
                  scope_current=True, quota_approved=True)
    kwargs.update(changes)
    return plan_refresh(**kwargs)


class WarcraftLogsPollPolicyTest(unittest.TestCase):
    def test_live_and_recent_due_at_five_minutes(self):
        for state in ("live", "recent"):
            with self.subTest(state=state):
                self.assertFalse(decide(state=state, last_attempt_s=NOW-299).eligible)
                result = decide(state=state)
                self.assertTrue(result.eligible)
                self.assertEqual((result.next_at_s, result.interval_s), (NOW, 300))

    def test_inactive_stale_unknown_due_at_fifteen_minutes(self):
        for state in ("inactive", "stale", "unknown"):
            with self.subTest(state=state):
                pending = decide(state=state)
                self.assertEqual((pending.eligible, pending.next_at_s, pending.interval_s),
                                 (False, NOW+600, 900))
                self.assertTrue(decide(state=state, last_attempt_s=NOW-900).eligible)

    def test_module_contract_and_scope_fail_closed(self):
        for field in ("module_enabled", "contract_verified", "scope_current"):
            for value in (False, None, 1, "true"):
                with self.subTest(field=field, value=value):
                    result = decide(**{field: value})
                    self.assertFalse(result.eligible)
                    self.assertIsNone(result.next_at_s)

    def test_quota_reset_is_not_approval(self):
        for value in (False, None, 1, "true"):
            result = decide(quota_approved=value, quota_not_before_s=NOW-1)
            self.assertEqual((result.eligible, result.next_at_s, result.reason),
                             (False, None, "quota_unapproved"))
        self.assertFalse(decide(quota_not_before_s=NOW+1).eligible)
        self.assertTrue(decide(quota_not_before_s=NOW).eligible)

    def test_all_not_before_gates_and_lease_are_respected(self):
        values = dict(retry_not_before_s=NOW+10, quota_not_before_s=NOW+20,
                      lease_until_s=NOW+30)
        self.assertEqual(decide(**values).next_at_s, NOW+30)
        self.assertFalse(decide(**values).eligible)
        self.assertFalse(decide(lease_until_s=NOW+1).eligible)
        self.assertTrue(decide(lease_until_s=NOW).eligible)
        self.assertFalse(decide(retry_not_before_s=NOW+1).eligible)

    def test_backoff_uses_last_attempt_and_is_bounded(self):
        for failures, delay in ((1, 600), (2, 1200), (3, 2400), (4, 3600), (9999, 3600)):
            with self.subTest(failures=failures):
                result = decide(consecutive_failures=failures)
                self.assertEqual(result.next_at_s, NOW-300+delay)
                self.assertFalse(result.eligible)
                self.assertTrue(decide(consecutive_failures=failures, last_attempt_s=NOW-delay).eligible)
        self.assertEqual(decide(state="inactive", consecutive_failures=1).next_at_s, NOW+1500)
        self.assertTrue(decide(consecutive_failures=0).eligible)

    def test_initial_attempt_requires_all_current_approvals(self):
        self.assertTrue(decide(last_attempt_s=None).eligible)
        self.assertFalse(decide(last_attempt_s=None, scope_current=False).eligible)
        self.assertFalse(decide(last_attempt_s=None, quota_approved=False).eligible)
        self.assertFalse(decide(last_attempt_s=None, retry_not_before_s=NOW+1).eligible)
        self.assertFalse(decide(last_attempt_s=None, consecutive_failures=1).eligible)

    def test_malformed_or_future_clock_state_is_never_due(self):
        malformed = (
            {"now_s": True}, {"now_s": -1}, {"now_s": float("nan")},
            {"state": []}, {"state": "unrecognized"},
            {"consecutive_failures": True}, {"consecutive_failures": -1},
            {"last_attempt_s": NOW+1}, {"last_attempt_s": 1.5},
            {"retry_not_before_s": float("inf")}, {"quota_not_before_s": "tomorrow"},
            {"lease_until_s": -1}, {"lease_until_s": 1 << 53},
            {"now_s": (1 << 53)-1, "last_attempt_s": (1 << 53)-1},
        )
        for changes in malformed:
            with self.subTest(changes=changes):
                result = decide(**changes)
                self.assertEqual((result.eligible, result.next_at_s, result.reason),
                                 (False, None, "invalid_state"))

    def test_same_persisted_inputs_produce_same_advisory_decision(self):
        inputs = dict(consecutive_failures=4, retry_not_before_s=NOW+4000,
                      quota_not_before_s=NOW+2000, lease_until_s=NOW+1000)
        self.assertEqual(decide(**inputs), decide(**dict(inputs)))
        self.assertEqual(decide(**inputs).next_at_s, NOW+4000)

    def test_no_runtime_registration(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("app.py", "worker_service.py", "worker_jobs.py", "portal.py",
                     "warcraft_logs.py", "dashboard_layout.py", "templates/portal.html",
                     "Dockerfile", "compose.yaml"):
            path = root / name
            self.assertTrue(path.is_file(), name)
            self.assertNotIn("warcraft_logs_poll_policy", path.read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
