import importlib.util
import json
import os
from pathlib import Path
import tempfile
import subprocess
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "scheduled-postgres-backup.py"
spec = importlib.util.spec_from_file_location("scheduled_backup", SCRIPT)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class ScheduledBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.directory = self.root / "backups"
        self.directory.mkdir(mode=0o700)
        self.checkout = self.root / "checkout"
        (self.checkout / "scripts").mkdir(parents=True)
        self.helper = self.checkout / "scripts" / "backup-postgres.sh"
        self.helper.write_text(
            'set -eu\numask 077\n'
            'archive="$1/guildwatch-$(date -u +%Y%m%dT%H%M%SZ)-ABCDEFGH.dump"\n'
            'printf "fixture archive" > "$archive"\n'
            'printf "%s\\n" "$archive"\n'
        )

    def old_file(self, name, age=backup.RETENTION + 10):
        path = self.directory / name
        path.write_bytes(b"old fixture")
        path.chmod(0o600)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def run_backup(self):
        return backup.backup(backup.private_directory(self.directory), self.checkout)

    def test_retention_and_success_monitor(self):
        expired = self.old_file("guildwatch-20200101T000000Z-OLD12345.dump")
        recent = self.old_file("guildwatch-20200101T000000Z-NEW12345.dump", backup.RETENTION - 60)
        unrelated = self.old_file("unrelated.dump")
        partial = self.old_file(".guildwatch-ABCDEFGH")
        target = self.old_file("target.txt")
        symlink = self.directory / "guildwatch-20200101T000000Z-LINK1234.dump"
        symlink.symlink_to(target)
        hardlink = self.directory / "guildwatch-20200101T000000Z-HARD1234.dump"
        os.link(target, hardlink)
        result = self.run_backup()
        self.assertEqual(result["expired_removed"], 1)
        self.assertFalse(expired.exists())
        for path in (recent, unrelated, partial, target, symlink, hardlink):
            self.assertTrue(path.exists())
        self.assertEqual(backup.monitor(self.directory)["status"], "ok")
        state = backup.read_state(self.directory)
        self.assertEqual((self.directory / backup.STATE).stat().st_mode & 0o777, 0o600)
        self.assertEqual(state["last_success"]["bytes"], len(b"fixture archive"))
        self.assertNotIn(str(self.directory), json.dumps(state))

    def test_failed_dump_preserves_old_backups_and_last_success(self):
        self.run_backup()
        before = backup.read_state(self.directory)["last_success"]
        expired = self.old_file("guildwatch-20200101T000000Z-OLD12345.dump")
        self.helper.write_text('echo "private fixture error" >&2\nexit 1\n')
        with self.assertRaisesRegex(backup.BackupError, "dump_failed"):
            self.run_backup()
        self.assertTrue(expired.exists())
        self.assertEqual(backup.read_state(self.directory)["last_success"], before)
        self.assertTrue((self.directory / before["archive"]).exists())
        with self.assertRaisesRegex(backup.BackupError, "last_attempt_failed"):
            backup.monitor(self.directory)

    def test_missing_stale_and_modified_archives(self):
        with self.assertRaisesRegex(backup.BackupError, "no_successful_backup"):
            backup.monitor(self.directory)
        self.run_backup()
        state = backup.read_state(self.directory)
        with patch.object(backup.time, "time", return_value=state["last_success"]["started"] + backup.MAX_AGE + 1):
            with self.assertRaisesRegex(backup.BackupError, "backup_stale"):
                backup.monitor(self.directory)
        archive = self.directory / state["last_success"]["archive"]
        archive.write_bytes(b"altered archive")
        with self.assertRaisesRegex(backup.BackupError, "archive_integrity_failed"):
            backup.monitor(self.directory)
        archive.unlink()
        with self.assertRaises(FileNotFoundError):
            backup.monitor(self.directory)

    def test_concurrent_attempt_and_invalid_state_fail_closed(self):
        with backup.lock(self.directory):
            with self.assertRaisesRegex(backup.BackupError, "backup_already_running"):
                self.run_backup()
        path = self.directory / backup.STATE
        path.write_text("invalid json")
        path.chmod(0o600)
        old = self.old_file("guildwatch-20200101T000000Z-OLD12345.dump")
        with self.assertRaisesRegex(backup.BackupError, "invalid_state"):
            self.run_backup()
        self.assertTrue(old.exists())

    def test_unsafe_directory_and_archive_rejected(self):
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(backup.BackupError, "directory_not_private"):
            backup.private_directory(self.directory)
        self.directory.chmod(0o700)
        alias = self.root / "alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaisesRegex(backup.BackupError, "directory_must_not_be_symlink"):
            backup.private_directory(alias)
        target = self.old_file("external.dump")
        symlink = self.directory / "guildwatch-20200101T000000Z-LINK1234.dump"
        symlink.symlink_to(target)
        self.helper.write_text('printf "%s\\n" "$1/guildwatch-20200101T000000Z-LINK1234.dump"\n')
        with self.assertRaisesRegex(backup.BackupError, "verify_archive_failed"):
            self.run_backup()
        self.assertTrue(target.exists())

    def test_overdue_running_attempt(self):
        self.run_backup()
        data = backup.read_state(self.directory)
        data["status"] = "running"
        data["attempt_started"] = int(time.time()) - backup.TIMEOUT - 1
        backup.write_state(self.directory, data)
        with self.assertRaisesRegex(backup.BackupError, "backup_attempt_overdue"):
            backup.monitor(self.directory)

    def test_retention_error_preserves_verified_backup_and_alerts(self):
        with patch.object(backup, "prune", side_effect=OSError("private path")):
            with self.assertRaisesRegex(backup.BackupError, "retention_failed"):
                self.run_backup()
        data = backup.read_state(self.directory)
        self.assertEqual(data["status"], "failed")
        self.assertTrue((self.directory / data["last_success"]["archive"]).is_file())
        with self.assertRaisesRegex(backup.BackupError, "last_attempt_failed"):
            backup.monitor(self.directory)


    def test_history_success_failure_and_retention_failure(self):
        self.run_backup()
        initial = backup.read_state(self.directory)
        first = initial["history"][0]
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["bytes"], len(b"fixture archive"))
        self.assertGreaterEqual(first["duration_ms"], 0)
        self.assertEqual(initial["history_since"], first["started"])
        self.helper.write_text('echo "secret fixture" >&2\nexit 1\n')
        with self.assertRaisesRegex(backup.BackupError, "dump_failed"):
            self.run_backup()
        state = backup.read_state(self.directory)
        self.assertEqual(state["history"][0], first)
        self.assertEqual(state["history"][1]["error"], "dump")
        self.assertEqual(state["history"][1]["bytes"], 0)
        self.assertEqual(state["last_success"], initial["last_success"])
        self.assertNotIn("secret fixture", json.dumps(state["history"]))
        # Use a different archive name even when runs share a timestamp.
        self.helper.write_text(
            'set -eu\numask 077\n'
            'archive="$1/guildwatch-$(date -u +%Y%m%dT%H%M%SZ)-IJKLMNOP.dump"\n'
            'printf "another archive" > "$archive"\n'
            'printf "%s\\n" "$archive"\n'
        )
        with patch.object(backup, "prune", side_effect=OSError("private path")):
            with self.assertRaisesRegex(backup.BackupError, "retention_failed"):
                self.run_backup()
        row = backup.read_state(self.directory)["history"][-1]
        self.assertEqual(row["error"], "retention")
        self.assertEqual(row["bytes"], len(b"another archive"))

    def test_legacy_and_interrupted_history(self):
        self.run_backup()
        old = backup.read_state(self.directory)
        old.pop("history")
        old.pop("history_since")
        backup.write_state(self.directory, old)
        self.helper.write_text("exit 1\n")
        with self.assertRaisesRegex(backup.BackupError, "dump_failed"):
            self.run_backup()
        state = backup.read_state(self.directory)
        self.assertEqual(len(state["history"]), 1)  # No invented legacy success.
        state["status"] = "running"
        state["attempt_started"] += 1
        backup.write_state(self.directory, state)
        with patch.object(backup.time, "time", return_value=state["attempt_started"]+1):
            with self.assertRaisesRegex(backup.BackupError, "dump_failed"):
                self.run_backup()
        rows = backup.read_state(self.directory)["history"]
        self.assertEqual([r["status"] for r in rows], ["failed", "interrupted", "failed"])
        self.assertIsNone(rows[1]["duration_ms"])
        self.assertEqual(rows[1]["finished"], 0)

    def test_history_window_and_cap(self):
        now = int(time.time())
        data = {"history_since": now-backup.RETENTION-100, "history": []}
        backup.record_attempt(data, now-backup.RETENTION-1, now-backup.RETENTION, 1000, 10, "ok", "", now)
        self.assertEqual(data["history"], [])
        backup.record_attempt(data, now-backup.RETENTION, now-backup.RETENTION+1, 1000, 10, "ok", "", now)
        self.assertEqual(len(data["history"]), 1)
        for i in range(backup.HISTORY_LIMIT+2):
            stamp = now-backup.HISTORY_LIMIT-3+i
            backup.record_attempt(data, stamp, stamp, 1, 10, "ok", "", now)
        self.assertEqual(len(data["history"]), backup.HISTORY_LIMIT)
        self.assertGreater(data["history_since"], now-backup.RETENTION)

    def test_invalid_history_blocks_backup_without_pruning(self):
        self.run_backup()
        data = backup.read_state(self.directory)
        data["history"][0]["private_path"] = "/secret"
        backup.write_state(self.directory, data)
        expired = self.old_file("guildwatch-20200101T000000Z-OLD12345.dump")
        with self.assertRaisesRegex(backup.BackupError, "invalid_state"):
            self.run_backup()
        self.assertTrue(expired.exists())


    def test_interrupted_attempt_detected_without_waiting_for_timeout(self):
        self.run_backup()
        state=backup.read_state(self.directory)
        state["status"]="running"
        state["attempt_started"]=int(time.time())
        backup.write_state(self.directory,state)
        with backup.lock(self.directory):
            self.assertEqual(backup.monitor(self.directory)["attempt_status"],"running")
        with self.assertRaisesRegex(backup.BackupError,"last_attempt_failed"):
            backup.monitor(self.directory)

    def test_private_metadata_and_lock_reject_hardlinks(self):
        self.run_backup()
        state=self.directory/backup.STATE
        alias=self.root/"state-link"
        os.link(state,alias)
        with self.assertRaisesRegex(backup.BackupError,"file_not_private"):
            backup.read_state(self.directory)
        alias.unlink()
        os.link(self.directory/backup.LOCK,self.root/"lock-link")
        with self.assertRaisesRegex(backup.BackupError,"lock_not_private"):
            self.run_backup()

    def test_writable_ancestor_and_helper_rejected(self):
        parent=self.root/"unsafe"
        parent.mkdir(mode=0o700)
        directory=parent/"private"
        directory.mkdir(mode=0o700)
        parent.chmod(0o777)
        with self.assertRaisesRegex(backup.BackupError,"directory_not_private"):
            backup.private_directory(directory)
        self.helper.chmod(0o666)
        with self.assertRaisesRegex(backup.BackupError,"untrusted_backup_helper"):
            self.run_backup()


    def test_manual_backup_refuses_public_destination_before_docker(self):
        self.directory.chmod(0o755)
        result=subprocess.run(["bash",str(ROOT/"scripts/backup-postgres.sh"),str(self.directory)],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b"Backup directory must be private",result.stderr)
        self.assertEqual(list(self.directory.iterdir()),[])

    def test_duplicate_private_metadata_rejected(self):
        self.run_backup()
        path=self.directory/backup.STATE
        raw=path.read_text().rstrip()
        path.write_text(raw[:-1]+',"status":"ok"}')
        with self.assertRaisesRegex(backup.BackupError,"invalid_state"):
            backup.read_state(self.directory)
