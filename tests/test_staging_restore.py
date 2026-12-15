"""The staging wrapper must never open a configured database or emit its contents."""
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "staging-restore.sh"


class StagingRestoreTests(unittest.TestCase):
    def test_invalid_source_stops_before_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "database file.db"
            source.write_bytes(b"fixture")
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(str(source) + suffix)
                sidecar.touch()
                result = subprocess.run(["bash", SCRIPT, "--backup", source], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"closed SQLite backup", result.stderr)
                sidecar.unlink()

    def test_remote_docker_is_refused_before_build_or_data_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock = Path(tmp) / "docker"
            mock.write_text('#!/bin/sh\n[ "$1" = context ] || exit 4\necho ssh://example.invalid\n')
            mock.chmod(0o700)
            result = subprocess.run(["bash", SCRIPT, "--backup", SCRIPT], capture_output=True,
                                    env=dict(os.environ, PATH=tmp + os.pathsep + os.defpath))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"local Docker socket", result.stderr)

    def test_stdin_temporary_copy_and_cleanup_on_failure(self):
        try:
            from scripts.staging_restore import run
        except ModuleNotFoundError as exc:
            if exc.name == "psycopg":
                self.skipTest("PostgreSQL dependencies required")
            raise
        paths = []

        def injected(source, binaries):
            paths.append(source)
            self.assertEqual(source.read_bytes(), b"private fixture")
            raise ValueError("injected")

        with patch("scripts.staging_restore.rehearse", side_effect=injected):
            with self.assertRaisesRegex(ValueError, "injected"):
                run("backup", "a" * 40, io.BytesIO(b"private fixture"))
        self.assertFalse(paths[0].exists())
