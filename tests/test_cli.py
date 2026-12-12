"""CLI must never start the webserver for unrecognized arguments."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

class CliTests(unittest.TestCase):
    def test_unknown_command_and_missing_recovery_username_fail_fast(self):
        with tempfile.TemporaryDirectory() as tmp:
            env=dict(os.environ,GUILDSYNC_DB=str(Path(tmp)/"cli.db"))
            for args in (["unknown-command"],["bnet-recovery"]):
                with self.subTest(args=args):
                    result=subprocess.run([sys.executable,"app.py",*args],cwd=Path(__file__).resolve().parents[1],env=env,capture_output=True,text=True,timeout=10)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn("Usage: python app.py",result.stderr)
                    self.assertNotIn("Serving Flask app",result.stdout)
