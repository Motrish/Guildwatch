import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import recovery_status as web

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("scheduled_recovery", ROOT / "scripts/scheduled-postgres-recovery.py")
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.private = self.root / "private"
        self.public = self.root / "public"
        self.private.mkdir(mode=0o700)
        self.public.mkdir(mode=0o700)
        self.public.chmod(0o755)
        self.archive = self.private / "guildwatch-20261215T000000Z-ABCDEFGH.dump"
        self.archive.write_bytes(b"private archive fixture")
        self.now = 1800000000
        size, digest = host.backup.fingerprint(self.archive)
        self.success = dict(archive=self.archive.name, started=self.now-100,
                            finished=self.now-90, bytes=size, sha256=digest)
        host.backup.write_state(self.private, dict(schema=1, status="ok", attempt_started=self.now-100,
                                                 last_success=self.success))
        self.clock = patch.object(host.time, "time", return_value=self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.path = self.public / host.PUBLIC
        self.reader = patch.object(web, "PATH", str(self.path))
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def simulate(self, directory, helper, file, size):
        self.assertEqual(directory, self.private)
        self.assertEqual(file.read(), b"private archive fixture")
        self.assertEqual(size, self.success["bytes"])
        # Backup retention must not be held for the duration of a restore.
        with host.backup.lock(directory):
            self.assertTrue(file.readable())
        return 79

    def successful(self):
        with patch.object(host, "rehearse", side_effect=self.simulate):
            return host.run(self.private, Path("fixture"))

    def publish(self, active=True):
        with patch.object(host, "timer_active", return_value=active):
            return host.check(self.private, self.public)

    def test_success_and_sanitized_history(self):
        result = self.successful()
        self.assertEqual(result["tables"], 79)
        self.assertEqual(result["backup_at"], self.success["started"])
        self.assertEqual(result["status"], "ok")
        self.assertGreaterEqual(result["duration_ms"], 0)
        self.assertEqual((self.private / host.STATE).stat().st_mode & 0o777, 0o600)
        self.publish()
        data = web.read_recovery_status(self.now)
        self.assertEqual(data["health"], "ok")
        self.assertEqual(data["history"], [result])
        self.assertGreater(data["next_at"], self.now)
        self.assertEqual((data["next_at"]-host.OFFSET)%web.INTERVAL, 0)
        raw = self.path.read_text()
        self.assertNotIn(str(self.private), raw)
        self.assertNotIn(self.archive.name, raw)
        self.assertNotIn(self.success["sha256"], raw)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)

    def test_descriptor_survives_retention_unlink(self):
        with host.archive_snapshot(self.private) as (file, info, success):
            with host.backup.lock(self.private):
                self.archive.unlink()
            self.assertEqual(file.read(), b"private archive fixture")
            self.assertEqual(info.st_size, success["bytes"])

    def test_tampered_archive_never_enters_restore(self):
        self.archive.write_bytes(b"tampered")
        with patch.object(host, "rehearse") as restore:
            with self.assertRaisesRegex(host.RecoveryError, "archive_invalid"):
                host.run(self.private, Path("fixture"))
            restore.assert_not_called()
        with self.assertRaisesRegex(host.RecoveryError, "failed"):
            self.publish()
        data = web.read_recovery_status(self.now)
        self.assertEqual(data["health"], "failed")
        self.assertEqual(data["last"]["error"], "archive_invalid")
        self.assertEqual(data["last"]["tables"], 0)
        self.assertTrue(self.archive.is_file())

    def test_failed_restore_and_missing_backup(self):
        with patch.object(host, "rehearse", side_effect=host.RecoveryError("restore_timeout")):
            with self.assertRaisesRegex(host.RecoveryError, "restore_timeout"):
                host.run(self.private, Path("fixture"))
        (self.private / host.backup.STATE).unlink()
        with self.assertRaisesRegex(host.RecoveryError, "no_backup"):
            host.run(self.private, Path("fixture"))
        with self.assertRaisesRegex(host.RecoveryError, "failed"):
            self.publish()
        data = web.read_recovery_status(self.now)
        self.assertEqual([r["error"] for r in data["history"]], ["restore_timeout", "no_backup"])

    def test_monitor_inactive_stale_overdue_and_interrupted(self):
        self.successful()
        with self.assertRaisesRegex(host.RecoveryError, "timer_inactive"):
            self.publish(False)
        self.assertEqual(web.read_recovery_status(self.now)["health"], "timer_inactive")
        self.publish()
        self.assertEqual(web.read_recovery_status(self.now+web.MAX_AGE+1)["health"], "monitor_stale")
        data = host.read_state(self.private, self.now)
        self.assertEqual(web.health(data, self.now+web.MAX_RECOVERY_AGE+1, True), "stale")
        data["running"] = self.now
        host.write_json(self.private, host.STATE, data, 0o600)
        self.assertEqual(web.health(data, self.now+web.TIMEOUT+121, True), "overdue")
        self.successful()
        rows = host.read_state(self.private, self.now)["history"]
        self.assertEqual([r["status"] for r in rows], ["ok", "interrupted", "ok"])
        self.assertIsNone(rows[1]["duration_ms"])

    def test_history_window_and_cap(self):
        data = dict(schema=1, since=self.now-web.WINDOW-1, running=0, last=None, history=[])
        def row(at):
            return dict(started=at, finished=at, duration_ms=1, archive_bytes=1,
                        backup_at=at, tables=1, status="ok", error="")
        host.record(data, row(self.now-web.WINDOW-1), self.now)
        self.assertEqual(data["history"], [])
        for i in range(web.LIMIT+2):
            host.record(data, row(self.now-web.LIMIT-2+i), self.now)
        self.assertEqual(len(data["history"]), web.LIMIT)
        self.assertGreater(data["since"], self.now-web.WINDOW)
        self.assertTrue(web.valid_state(data, self.now))

    def test_invalid_export_and_permissions(self):
        self.successful()
        self.publish()
        data = json.loads(self.path.read_text())
        data["state"]["history"][0]["private_path"] = "/secret"
        self.path.write_text(json.dumps(data))
        self.assertEqual(web.read_recovery_status(self.now)["health"], "invalid")
        self.path.write_bytes(b"x"*(web.MAX_BYTES+1))
        self.assertEqual(web.read_recovery_status(self.now)["health"], "invalid")
        self.path.unlink()
        self.path.symlink_to(self.archive)
        self.assertEqual(web.read_recovery_status(self.now)["health"], "invalid")

    def test_lock_and_cleanup_only_exact_owned_container(self):
        with host.lock(self.private):
            with self.assertRaisesRegex(host.RecoveryError, "recovery_already_running"):
                host.run(self.private, Path("fixture"))
        name = "guildwatch-recovery-"+"a"*32
        host.write_json(self.private, host.MARKER, {"name": name}, 0o600)
        with patch.object(host, "cleanup_container") as cleanup:
            host.cleanup_pending(self.private)
            cleanup.assert_called_once_with(name)
        self.assertFalse((self.private / host.MARKER).exists())
        host.write_json(self.private, host.MARKER, {"name": "production"}, 0o600)
        with patch.object(host, "cleanup_container") as cleanup:
            with self.assertRaisesRegex(host.RecoveryError, "cleanup_failed"):
                host.cleanup_pending(self.private)
            cleanup.assert_not_called()
        with patch.object(host.subprocess, "run", return_value=Mock(returncode=0, stdout="other\n")) as command:
            with self.assertRaisesRegex(host.RecoveryError, "cleanup_failed"):
                host.cleanup_container(name)
            self.assertEqual(command.call_count, 1)
        self.assertTrue((self.private / host.MARKER).exists())

    def test_prepare_status_before_activation(self):
        self.successful()
        with patch.object(host, "timer_active", return_value=False):
            self.assertEqual(host.check(self.private, self.public, require_timer=False, preparing=True)["status"], "timer_inactive")
        self.assertEqual(web.read_recovery_status(self.now)["health"], "timer_inactive")

    def test_invalid_private_state_and_no_untrusted_export(self):
        (self.private / host.STATE).write_text('{"schema":1,"private_path":"secret"}')
        with self.assertRaisesRegex(host.RecoveryError, "invalid"):
            self.publish()
        self.assertEqual(web.read_recovery_status(self.now)["health"], "invalid")
        self.assertNotIn("secret", self.path.read_text())


    def test_interrupted_runner_is_not_reported_as_healthy_running(self):
        self.successful()
        data=host.read_state(self.private,self.now)
        data["running"]=self.now
        host.write_json(self.private,host.STATE,data,0o600)
        with host.lock(self.private):
            self.assertEqual(self.publish()["status"],"running")
        with self.assertRaisesRegex(host.RecoveryError,"failed"):
            self.publish()
        public=web.read_recovery_status(self.now)
        self.assertEqual(public["last"]["status"],"interrupted")
        self.assertEqual(public["health"],"failed")
        self.assertEqual(host.read_state(self.private,self.now)["running"],self.now)

    def test_cleanup_uses_verified_immutable_container_id(self):
        name="guildwatch-recovery-"+"a"*32
        cid="b"*64
        with patch.object(host.subprocess,"run",side_effect=[
            Mock(returncode=0,stdout=cid+" disposable\n"),
            Mock(returncode=0),
        ]) as command:
            host.cleanup_container(name)
            self.assertEqual(command.call_args.args[0],["docker","rm","-fv",cid])


    def test_stale_backup_cannot_produce_fresh_recovery_evidence(self):
        stale=dict(self.success, started=self.now-host.backup.MAX_AGE-1,
                   finished=self.now-10)
        host.backup.write_state(self.private,dict(schema=1,status="ok",
            attempt_started=stale["started"],last_success=stale))
        with patch.object(host,"rehearse") as restore:
            with self.assertRaisesRegex(host.RecoveryError,"archive_invalid"):
                host.run(self.private,Path("fixture"))
            restore.assert_not_called()
        self.assertEqual(host.read_state(self.private,self.now)["last"]["status"],"failed")

    def test_duplicate_cleanup_marker_cannot_remove_container(self):
        (self.private/host.MARKER).write_text(
            '{"name":"guildwatch-recovery-'+'a'*32+'","name":"guildwatch-recovery-'+'b'*32+'"}')
        with patch.object(host,"cleanup_container") as cleanup:
            with self.assertRaisesRegex(host.RecoveryError,"cleanup_failed"):
                host.cleanup_pending(self.private)
            cleanup.assert_not_called()
