import tempfile
import unittest
from pathlib import Path
from release_version import VERSION, read_version
from scripts.check_release import require_ci, REQUIRED

class ReleaseVersionTests(unittest.TestCase):
    def test_version(self):
        self.assertRegex(VERSION, r"^\d+\.\d+\.\d+")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "VERSION"
            p.write_text("invalid")
            with self.assertRaises(ValueError):
                read_version(p)

    def test_gate(self):
        sha = "a" * 40
        run = dict(id=1, head_sha=sha, head_branch="main", event="push", status="completed", conclusion="success")
        jobs = [dict(name=n,status="completed",conclusion="success") for n in REQUIRED]
        require_ci([run], sha, lambda _: jobs)
        for invalid in ([], [dict(run,conclusion="failure")], [dict(run,event="pull_request")], [run,dict(run,id=2,status="in_progress")]):
            with self.assertRaises(ValueError):
                require_ci(invalid, sha, lambda _: jobs)
        with self.assertRaises(ValueError):
            require_ci([run], sha, lambda _: jobs[:-1])
