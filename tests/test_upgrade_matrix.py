"""Isolated startup/legacy fixture/backup checks; never touches a deployed DB."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class UpgradeMatrixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "fixture.db"

    def boot(self, path):
        env = dict(os.environ, GUILDSYNC_DB=str(path), GUILDWATCH_TRUSTED_HOSTS="localhost")
        result = subprocess.run(
            [sys.executable, "-c", "from app import app; from release_version import VERSION; response=app.test_client().get('/health'); assert response.status_code == 200 and response.json == {'status':'ok','version':VERSION}"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_empty_database_restart_preserves_session_secret(self):
        self.boot(self.db)
        with closing(sqlite3.connect(self.db)) as db:
            secret = db.execute("SELECT value FROM portal_config WHERE name='session_secret'").fetchone()[0]
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.boot(self.db)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT value FROM portal_config WHERE name='session_secret'").fetchone()[0], secret)

    def test_legacy_fixture_migration_and_recovery_copy(self):
        self.boot(self.db)
        payload = json.dumps({"schemaVersion": 1, "realm": "Forever", "guild": "Fixture", "exportedAt": 1, "events": []})
        backup = self.root / "pre-upgrade.db"
        # Construct an explicit synthetic legacy state; not a historical release binary.
        with closing(sqlite3.connect(self.db)) as db:
            with db:
                db.execute("DELETE FROM portal_config WHERE name='bnet_auth_migrated'")
                db.execute("INSERT INTO users VALUES (1,'legacy','fixture-legacy-hash',1)")
                db.execute("INSERT INTO users VALUES (2,'helper','fixture-legacy-hash',0)")
                db.execute("INSERT INTO guilds(id,realm,name,owner,approved) VALUES ('g','Forever','Fixture',1,1)")
                db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
                db.execute("INSERT INTO guild_roles VALUES ('g',2,'raid_leader')")
                db.execute("INSERT INTO snapshots VALUES ('Forever','Fixture',1,?)",(payload,))
                db.execute("INSERT INTO character_claims VALUES ('g','legacy',1,'Legacy')")
                db.execute("CREATE TABLE passkeys (id INTEGER PRIMARY KEY)")
                db.execute("INSERT INTO passkeys VALUES (1)")
                db.execute("ALTER TABLE event_signups DROP COLUMN spec")
                db.execute("INSERT INTO event_signups VALUES ('g','web-fixture',1,'legacy','Legacy','T',6)")
            with closing(sqlite3.connect(backup)) as dst:
                db.backup(dst)
                self.assertEqual(dst.execute("PRAGMA quick_check").fetchone()[0], "ok")

        for _ in range(2):
            self.boot(self.db)
            with closing(sqlite3.connect(self.db)) as db:
                self.assertEqual(db.execute("SELECT id,admin,password FROM users ORDER BY id").fetchall(), [(1,1,""),(2,0,"")])
                self.assertEqual(db.execute("SELECT owner,approved FROM guilds WHERE id='g'").fetchone(), (1,1))
                self.assertEqual(db.execute("SELECT role FROM guild_roles WHERE user_id=2").fetchone()[0], "raid_leader")
                self.assertEqual(db.execute("SELECT payload FROM snapshots").fetchone()[0], payload)
                self.assertEqual(db.execute("SELECT count(*) FROM character_claims").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT name FROM archived_character_links").fetchone()[0], "Legacy")
                self.assertEqual(db.execute("SELECT status,spec FROM event_signups").fetchone(), (6,""))
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='passkeys'").fetchone())
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        restored = self.root / "restored.db"
        with closing(sqlite3.connect(backup)) as src, closing(sqlite3.connect(restored)) as dst:
            src.backup(dst)
            self.assertEqual(dst.execute("SELECT password FROM users WHERE id=1").fetchone()[0], "fixture-legacy-hash")
            self.assertIsNotNone(dst.execute("SELECT 1 FROM passkeys").fetchone())
            self.assertNotIn("spec", [r[1] for r in dst.execute("PRAGMA table_info(event_signups)")])
            self.assertEqual(dst.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        # A restore is a separate file, not a destructive overwrite of a running app.
        self.boot(restored)
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(db.execute("SELECT payload FROM snapshots").fetchone()[0], payload)
