"""Pure regression tests for the allowlisted operator QA diagnostic feed."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
import qa_log_feed as feed


class QaLogFeedTests(unittest.TestCase):
    def setUp(self):
        self.now=2_000_000_000
        self.stamp=datetime.fromtimestamp(self.now,tz=timezone.utc).isoformat().replace("+00:00","Z")
        self.raw=(self.stamp+" ERROR: token=fixture-secret https://private.example/path\n"+
                  self.stamp+' "GET /private/fixture-secret HTTP/1.1" 503 0\n'+
                  self.stamp+" WARNING:guildwatch.worker:Job armory failed (PrivateSecret)\n"+
                  self.stamp+" opaque-secret-line\n").encode()
        self.snapshot={"version":1,"generated":self.now,"services":{
            name:feed.classify_output(self.raw,self.now) for name in feed.SERVICES}}

    def test_allowlist_and_bounds(self):
        self.assertTrue(feed.valid_snapshot(self.snapshot,self.now))
        events=self.snapshot["services"]["guildwatch"]["events"]
        self.assertEqual([x["event"] for x in events],["error","http-server-error","worker-job-failed"])
        encoded=json.dumps(self.snapshot)
        for value in ("fixture-secret","private.example","PrivateSecret","opaque-secret-line"):
            self.assertNotIn(value,encoded)
        data=feed.classify_output(self.raw*500,self.now)
        self.assertLessEqual(data["lines"],feed.MAX_LINES)
        self.assertLessEqual(len(data["events"]),feed.MAX_EVENTS)

    def test_file_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"snapshot.json"
            path.write_text(json.dumps(self.snapshot))
            self.assertEqual(feed.read_snapshot(path,self.now),self.snapshot)
            self.assertIsNone(feed.read_snapshot(path,self.now+feed.MAX_AGE+1))
            link=Path(directory)/"link"
            link.symlink_to(path)
            self.assertIsNone(feed.read_snapshot(link,self.now))
            self.snapshot["services"]["guildwatch"]["events"][0]["event"]="fixture-secret"
            path.write_text(json.dumps(self.snapshot))
            self.assertIsNone(feed.read_snapshot(path,self.now))
            path.write_bytes(b"x"*(feed.MAX_BYTES+1))
            self.assertIsNone(feed.read_snapshot(path,self.now))
            path.write_text("{bad")
            self.assertIsNone(feed.read_snapshot(path,self.now))

    def test_collector_rejects_non_test_container_before_log_reads(self):
        with patch("qa_log_feed.subprocess.run") as run:
            run.return_value.returncode=1
            self.assertIsNone(feed.collect())
            self.assertEqual(run.call_count,1)
            self.assertIn("guildwatch",run.call_args.args[0])
            self.assertNotIn("logs",run.call_args.args[0])
