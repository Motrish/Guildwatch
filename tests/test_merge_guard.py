import unittest
from scripts.merge_pr import (Blocked, REQUIRED, ACTIONS_APP, validate_protection,
                              validate_pr, select_run, validate_jobs, check_and_merge)

REPO = "Motrish/Guildwatch"
SHA = "a" * 40
BASE = "b" * 40

def protection():
    return {"required_status_checks": {"strict": True, "checks": [
                {"context": n, "app_id": ACTIONS_APP} for n in REQUIRED]},
            "enforce_admins": {"enabled": True}, "required_pull_request_reviews": {},
            "allow_force_pushes": {"enabled": False}, "allow_deletions": {"enabled": False}}

def pr():
    return {"number": 7, "state": "open", "draft": False, "merged": False, "mergeable": True,
            "base": {"ref": "main", "sha": BASE, "repo": {"full_name": REPO}},
            "head": {"sha": SHA, "repo": {"full_name": REPO}}}

def run():
    return {"id": 8, "run_number": 2, "run_attempt": 1, "event": "pull_request",
            "head_sha": SHA, "path": ".github/workflows/ci.yml",
            "head_repository": {"full_name": REPO},
            "pull_requests": [{"number": 7, "base": {"ref": "main"}}],
            "status": "completed", "conclusion": "success"}

def jobs():
    return {"total_count": len(REQUIRED), "jobs": [
        {"name": n, "status": "completed", "conclusion": "success"} for n in REQUIRED]}

class MergeGuardTests(unittest.TestCase):
    def test_protection(self):
        validate_protection(protection())
        for key in ("required_status_checks", "enforce_admins", "required_pull_request_reviews",
                    "allow_force_pushes", "allow_deletions"):
            rule = protection()
            del rule[key]
            with self.subTest(key=key), self.assertRaises(Blocked):
                validate_protection(rule)
        rule = protection()
        rule["required_status_checks"]["checks"][0]["app_id"] = -1
        with self.assertRaises(Blocked):
            validate_protection(rule)
        rule = protection()
        rule["required_status_checks"]["strict"] = False
        with self.assertRaises(Blocked):
            validate_protection(rule)

    def test_wrong_base_or_head(self):
        validate_pr(pr(), REPO, 7, SHA, BASE)
        for key, value in (("ref", "feature/stack"), ("sha", "c"*40)):
            p = pr()
            p["base"][key] = value
            with self.assertRaises(Blocked):
                validate_pr(p, REPO, 7, SHA, BASE)
        with self.assertRaises(Blocked):
            validate_pr(pr(), REPO, 7, "c"*40, BASE)

    def test_pending_failed_skipped_or_missing_jobs(self):
        validate_jobs(jobs())
        for result in ("failure", "cancelled", "skipped", "neutral", None):
            data = jobs()
            data["jobs"][0]["conclusion"] = result
            with self.assertRaises(Blocked):
                validate_jobs(data)
        data = jobs()
        data["jobs"].pop()
        with self.assertRaises(Blocked):
            validate_jobs(data)

    def test_latest_run_and_wrong_event(self):
        first = run()
        self.assertEqual(select_run({"workflow_runs": [first]}, 7, SHA, REPO), first)
        later = dict(first, run_number=3, status="in_progress", conclusion=None)
        with self.assertRaises(Blocked):
            select_run({"workflow_runs": [first, later]}, 7, SHA, REPO)
        with self.assertRaises(Blocked):
            select_run({"workflow_runs": [dict(first, event="push")]}, 7, SHA, REPO)

    def test_merge_and_dry_run(self):
        calls = []
        def request(path, *args):
            calls.append((path, args))
            if path.endswith("/protection"): return protection()
            if path.endswith("/branches/main"): return {"commit": {"sha": BASE}}
            if path.endswith("/pulls/7"): return pr()
            if "/compare/" in path: return {"behind_by": 0, "ahead_by": 1}
            if "/workflows/" in path: return {"workflow_runs": [run()]}
            if "/jobs?" in path: return jobs()
            if path.endswith("/merge"): return {"merged": True}
            self.fail(path)
        self.assertTrue(check_and_merge(REPO, 7, SHA, request=request)["ready"])
        self.assertFalse(any(p.endswith("/merge") for p, _ in calls))
        self.assertTrue(check_and_merge(REPO, 7, SHA, True, request)["merged"])
        self.assertIn("sha=" + SHA, calls[-1][1])

    def test_moved_base_blocks_merge(self):
        count = 0
        def request(path, *args):
            nonlocal count
            if path.endswith("/protection"): return protection()
            if path.endswith("/branches/main"):
                count += 1
                return {"commit": {"sha": BASE if count == 1 else "c"*40}}
            if path.endswith("/pulls/7"): return pr()
            if "/compare/" in path: return {"behind_by": 0, "ahead_by": 1}
            if "/workflows/" in path: return {"workflow_runs": [run()]}
            if "/jobs?" in path: return jobs()
            self.fail("Unexpected merge call")
        with self.assertRaises(Blocked):
            check_and_merge(REPO, 7, SHA, True, request)
