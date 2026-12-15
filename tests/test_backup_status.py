import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backup_status as web
from test_scheduled_backup import backup as host


class BackupStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        self.public = self.root / "public"
        self.public.mkdir(mode=0o755)
        self.path = self.public / host.PUBLIC_STATE
        self.addCleanup(patch.stopall)
        patch.object(web, "STATUS_PATH", str(self.path)).start()
        self.now = 1800000000
        self.archive = self.private / "guildwatch-20261215T000000Z-ABCDEFGH.dump"
        self.archive.write_bytes(b"private archive fixture")
        self.archive.chmod(0o600)
        size, digest = host.fingerprint(self.archive)
        self.state = dict(schema=1, status="ok", attempt_started=self.now-100,
                          last_success=dict(archive=self.archive.name, started=self.now-100,
                                            finished=self.now-90, bytes=size, sha256=digest))
        host.write_state(self.private, self.state)

    def publish(self):
        with patch.object(host.time, "time", return_value=self.now), patch.object(host, "next_regular", return_value=self.now+3600):
            return host.check_and_publish(self.private, self.public)

    def test_projection_and_staleness(self):
        self.publish()
        raw = self.path.read_text()
        self.assertNotIn(self.archive.name, raw)
        self.assertNotIn(self.state["last_success"]["sha256"], raw)
        self.assertNotIn(str(self.private), raw)
        self.assertNotIn("private archive fixture", raw)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)
        data = web.read_backup_status(self.now)
        self.assertEqual(data["integrity"], "verified")
        self.assertEqual(data["last_success_at"], self.now-90)
        self.assertEqual(data["next_scheduled_at"], self.now+3600)
        self.assertEqual(data["archive_bytes"], self.archive.stat().st_size)
        stale = web.read_backup_status(self.now+web.MAX_AGE+1)
        self.assertEqual(stale["error"], "monitor_stale")
        self.assertEqual(stale["integrity"], "unknown")
        self.assertEqual(stale["next_scheduled_at"], 0)

    def test_failure_retains_history_but_not_false_integrity(self):
        self.state["status"] = "failed"
        host.write_state(self.private, self.state)
        with self.assertRaisesRegex(host.BackupError, "last_attempt_failed"):
            self.publish()
        data = web.read_backup_status(self.now)
        self.assertEqual(data["error"], "last_attempt_failed")
        self.assertEqual(data["integrity"], "unknown")
        self.assertEqual(data["last_success_at"], self.now-90)
        self.state["status"] = "ok"
        host.write_state(self.private, self.state)
        self.archive.write_bytes(b"tampered")
        with self.assertRaisesRegex(host.BackupError, "archive_integrity_failed"):
            self.publish()
        self.assertEqual(web.read_backup_status(self.now)["integrity"], "failed")

    def test_missing_archive_and_unconfigured(self):
        self.assertEqual(web.read_backup_status(self.now)["error"], "not_configured")
        self.archive.unlink()
        with self.assertRaisesRegex(host.BackupError, "archive_missing"):
            self.publish()
        self.assertEqual(web.read_backup_status(self.now)["error"], "archive_missing")

    def test_reject_unsafe_mounts_and_inputs(self):
        for directory in (self.private, self.root):
            with self.assertRaises(host.BackupError):
                host.check_and_publish(self.private, directory)
        (self.public / "unrelated.dump").touch()
        with self.assertRaisesRegex(host.BackupError, "status_directory_not_dedicated"):
            self.publish()
        (self.public / "unrelated.dump").unlink()
        self.publish()
        raw = json.loads(self.path.read_text())
        for field, value in (("error", "<script>secret</script>"), ("attempt", []),
                             ("checked_at", 10**50), ("archive_bytes", -1), ("schema", True),
                             ("next_scheduled_at", self.now+web.INTERVAL+1), ("private", "secret")):
            invalid = dict(raw)
            invalid[field] = value
            self.path.write_text(json.dumps(invalid))
            self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status", field)
        self.path.write_bytes(b"x"*5000)
        self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status")
        self.path.unlink()
        self.path.symlink_to(self.archive)
        self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status")
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status")

    def test_next_regular_only_when_timer_active(self):
        with patch.object(host.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(host.next_regular(self.now), (self.now//host.INTERVAL+1)*host.INTERVAL)
            run.return_value.returncode = 3
            self.assertEqual(host.next_regular(self.now), 0)

    def test_size(self):
        self.assertEqual(web.format_archive_size(0), "–")
        self.assertEqual(web.format_archive_size(1024), "1.0 KiB")


    def test_history_projection_statistics_and_legacy(self):
        self.state["history_since"] = self.now-host.RETENTION
        self.state["history"] = [
            dict(started=self.now-host.RETENTION-1, finished=self.now-host.RETENTION,
                 duration_ms=1, bytes=100, status="ok", error=""),
            dict(started=self.now-300, finished=self.now-299,
                 duration_ms=1000, bytes=1024, status="ok", error=""),
            dict(started=self.now-200, finished=self.now-199,
                 duration_ms=2000, bytes=0, status="failed", error="dump"),
            dict(started=self.now-150, finished=0,
                 duration_ms=None, bytes=0, status="interrupted", error="interrupted"),
        ]
        host.write_state(self.private, self.state)
        self.publish()
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw["schema"], 2)
        self.assertEqual(len(raw["history"]), 3)
        self.assertTrue(all(set(r) == host.HISTORY_KEYS for r in raw["history"]))
        data = web.read_backup_status(self.now)
        summary = web.summarize_history(data, self.now)
        self.assertEqual((summary["total"], summary["successes"], summary["failures"]), (3, 1, 2))
        self.assertEqual(summary["rate"], "33.3%")
        self.assertEqual(summary["average_duration"], "1.0 s")
        self.assertEqual(summary["errors"]["dump"], 1)
        self.assertEqual(summary["errors"]["interrupted"], 1)
        self.assertEqual(summary["rows"][0]["duration_label"], "–")
        self.assertFalse(summary["partial"])
        # The reader also enforces a rolling window when the exporter stops.
        later = web.read_backup_status(self.now+web.HISTORY_WINDOW)
        self.assertEqual(later["history"], [])
        self.assertEqual(later["error"], "monitor_stale")
        raw.pop("history")
        raw.pop("history_since")
        raw["schema"] = 1
        self.path.write_text(json.dumps(raw))
        legacy = web.read_backup_status(self.now)
        self.assertEqual(legacy["integrity"], "verified")
        self.assertEqual(legacy["history"], [])
        self.assertEqual(legacy["history_since"], 0)

    def test_history_rejects_untrusted_fields_and_excess_records(self):
        self.publish()
        raw = json.loads(self.path.read_text())
        row = dict(started=self.now-60, finished=self.now-59, duration_ms=1000,
                   bytes=1024, status="ok", error="")
        raw["history_since"] = self.now-60
        raw["history"] = [row]
        self.path.write_text(json.dumps(raw))
        self.assertTrue(web.summarize_history(web.read_backup_status(self.now), self.now)["partial"])
        for invalid in (dict(row, error="token=secret"), dict(row, archive="/private"),
                        dict(row, bytes=True), dict(row, duration_ms=-1),
                        dict(row, finished=self.now+1), dict(row, status="interrupted")):
            raw["history"] = [invalid]
            self.path.write_text(json.dumps(raw))
            self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status")
        raw["history"] = [row]*(web.HISTORY_LIMIT+1)
        self.path.write_text(json.dumps(raw))
        self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status")
        self.path.write_bytes(b" "* (web.MAX_BYTES+1))
        self.assertEqual(web.read_backup_status(self.now)["error"], "invalid_status")
