"""Exercise offline migration and application restore with native PostgreSQL."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.sqlite_migration_preflight import backup

ROOT = Path(__file__).resolve().parents[1]
SEED = '''
import json, time
from hashlib import sha256
from app import connect

def digest(value):
    return sha256(value.encode()).hexdigest()
with connect() as db:
    db.execute("INSERT INTO users VALUES (42,'Müller','',1)")
    db.execute("INSERT INTO bnet_identity VALUES ('fixture-subject',42)")
    db.execute("INSERT INTO web_sessions VALUES (?,42,?,1,?)",
        (digest('fixture-session'), int(time.time())+600, digest('fixture-subject')))
    db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar) VALUES ('g','Forever','Gilde ü',42,1,'public',1)")
    db.execute("INSERT INTO portal_config VALUES ('site_guild','g')")
    db.execute("INSERT INTO portal_config VALUES ('site_logo',?)", (bytes([0,255,42]),))
    db.execute("INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g','100000000000000000',1)")
    event = {'id':'web-1','title':'Prüfraid','startTime':'2099-12-19T20:00:00','source':'web','participants':[]}
    db.execute("INSERT INTO snapshots VALUES ('Forever','Gilde ü',?,?)", (4100000000,json.dumps({'exportedAt':4100000000,'events':[event]},ensure_ascii=False)))
'''
RESTORE = '''
from app import app,connect
from discord_bot import configs
app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
client = app.test_client()
assert client.get('/health').json['status'] == 'ok'
assert configs()[0]['server_id'] == '100000000000000000'
with client.session_transaction() as session:
    session['sid'] = 'fixture-session'
assert client.get('/settings/account').status_code == 200
assert 'Prüfraid' in client.get('/guild/g/calendar.ics').get_data(as_text=True)
with connect() as db:
    assert db.execute('SELECT value FROM site_binary_config').fetchone()[0] == bytes([0,255,42])
    assert db.execute("INSERT INTO users(username,password) VALUES ('New','') RETURNING id").fetchone()[0] == 43
'''


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL service required")
class SQLiteToPostgresTests(unittest.TestCase):
    def test_backup_dry_run_atomic_failure_and_restore(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from scripts import sqlite_to_postgres as migration

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.db"
            offline = Path(tmp) / "offline.db"
            env = dict(os.environ, GUILDWATCH_DB_BACKEND="sqlite", GUILDWATCH_DB=str(source))
            subprocess.run([sys.executable, "-c", SEED], env=env, cwd=ROOT, timeout=30, check=True)
            start = time.monotonic()
            backup(source, offline)
            backup_ms = (time.monotonic()-start)*1000
            original = offline.read_bytes()
            dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
            schema = "gw_restore_" + uuid.uuid4().hex
            with psycopg.connect(dsn, autocommit=True) as admin:
                admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                try:
                    target = make_conninfo(dsn, options="-c search_path=" + schema)
                    # A foreign empty table must not be accepted, even if a
                    # matching source table happens to exist.
                    with psycopg.connect(target) as db:
                        db.execute("CREATE TABLE unrelated_fixture(id BIGINT)")
                    with self.assertRaisesRegex(ValueError, "unexpected or missing relations"):
                        migration.migrate(offline, target, apply=True)
                    with psycopg.connect(target) as db:
                        self.assertIsNone(db.execute("SELECT to_regclass('guilds')").fetchone()[0])
                        self.assertIsNotNone(db.execute("SELECT to_regclass('unrelated_fixture')").fetchone()[0])
                        db.execute("DROP TABLE unrelated_fixture")
                    before = migration.migrate(offline, target)
                    self.assertEqual(before["users"]["rows"], 1)
                    self.assertEqual(before["site_binary_config"]["rows"], 1)
                    original_transfer = migration.transfer_table

                    def fail_after_copy(src, db, table, columns):
                        result = original_transfer(src, db, table, columns)
                        if table == "site_binary_config":
                            raise RuntimeError("Injected after copying binary data")
                        return result

                    with patch.object(migration, "transfer_table", side_effect=fail_after_copy):
                        with self.assertRaisesRegex(RuntimeError, "Injected"):
                            migration.migrate(offline, target, apply=True)
                    with psycopg.connect(target) as db:
                        self.assertIsNone(db.execute("SELECT to_regclass('guilds')").fetchone()[0])
                    start = time.monotonic()
                    self.assertEqual(migration.migrate(offline, target, apply=True), before)
                    with self.assertRaisesRegex(ValueError, "Target is not empty"):
                        migration.migrate(offline, target, apply=True)
                    env.update(GUILDWATCH_DB_BACKEND="postgresql", GUILDWATCH_DATABASE_URL=target)
                    subprocess.run([sys.executable, "-c", RESTORE], env=env, cwd=ROOT, timeout=30, check=True)
                    recovery_ms = (time.monotonic()-start)*1000
                    self.assertEqual(offline.read_bytes(), original)
                    print(f"Isolated synthetic recovery: backup_ms={backup_ms:.1f}, import_and_start_ms={recovery_ms:.1f}, missing_rows=0")
                    # Rehearse the pre-new-writes rollback on a separate copy.
                    # RESTORE's new user was a test write in the disposable
                    # target; never imply that reversing real new writes is safe.
                    import shutil
                    restored = Path(tmp) / "restored-sqlite.db"
                    shutil.copyfile(offline, restored)
                    rollback_env = dict(env, GUILDWATCH_DB_BACKEND="sqlite", GUILDWATCH_DB=str(restored))
                    rollback_env.pop("GUILDWATCH_DATABASE_URL", None)
                    rollback_env.pop("GUILDWATCH_DATABASE_URL_FILE", None)
                    subprocess.run([sys.executable, "-c", """
from app import app,connect
app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
client=app.test_client()
with client.session_transaction() as session:
    session['sid']='fixture-session'
assert client.get('/settings/account').status_code==200
assert 'Prüfraid' in client.get('/guild/g/calendar.ics').get_data(as_text=True)
with connect() as db:
    assert db.execute("SELECT value FROM portal_config WHERE name='site_logo'").fetchone()[0]==bytes([0,255,42])
    assert db.execute('SELECT count(*) FROM users').fetchone()[0]==1
"""], env=rollback_env, cwd=ROOT, timeout=30, check=True)
                finally:
                    admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_PG_BIN"), "local PostgreSQL binaries required")
class ArchiveRehearsalTests(unittest.TestCase):
    def test_isolated_rehearsal(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "offline.db"
            env = {k: v for k, v in os.environ.items() if not k.startswith(("PG", "GUILDWATCH_", "GUILDSYNC_"))}
            env.update(GUILDWATCH_DB_BACKEND="sqlite", GUILDWATCH_DB=str(source))
            # Include nested foreign keys, Unicode and historical payloads.
            seed = SEED + """
with connect() as db:
    db.executemany("INSERT INTO bnet_characters VALUES (42,'eu',?,?,?,1)",
                   ((i, f'realm-{i}', f'Übung{i}') for i in range(5000)))
    db.executemany("INSERT INTO bnet_character_classes VALUES (42,'eu',?,'MAGE')",
                   ((i,) for i in range(5000)))
    db.executemany("INSERT INTO armory_history VALUES ('eu',?,?,?)",
                   ((f'realm-{i}', day, json.dumps({'level':60, 'note':'ü'*64},ensure_ascii=False))
                    for i in range(5000) for day in range(8)))
"""
            subprocess.run([sys.executable, "-c", seed], cwd=ROOT, env=env, check=True, timeout=60)
            original = source.read_bytes()
            # Ambient app credentials must be ignored, libpq overrides rejected.
            env.update(GUILDWATCH_DATABASE_URL="postgresql://invalid.invalid/production")
            command = [sys.executable, "-m", "scripts.rehearse_restore", str(source),
                       "--pg-bin", os.environ["GUILDWATCH_TEST_PG_BIN"]]
            blocked = subprocess.run(command, cwd=ROOT, env=dict(env, PGHOSTADDR="192.0.2.1"),
                                     capture_output=True, timeout=10)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertNotIn(b"192.0.2.1", blocked.stderr)
            result = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(source.read_bytes(), original)
            report = json.loads(result.stdout)
            self.assertTrue(report["parity"])
            self.assertTrue(report["post_import_write_recovered"])
            self.assertGreaterEqual(report["rows"], 50010)
            self.assertGreater(report["sequences"], 0)
            self.assertGreater(report["archive_bytes"], 0)
            self.assertGreater(report["restore_to_login_ms"], report["pg_restore_ms"])
            self.assertEqual(report["login_page"]["warm"]["count"], 100)
            self.assertEqual(report["events_api"]["warm"]["count"], 100)
            self.assertGreaterEqual(report["controlled_lock_observed_ms"], 0)
            for metric in ("backend_final_rss_kib", "app_peak_rss_kib", "app_cpu_ms", "backend_cpu_ms"):
                self.assertGreater(report["request_resources"][metric], 0)
            self.assertIsNone(report["production_rpo_seconds"])
            self.assertIsNone(report["production_rto_seconds"])
            for secret in ("Müller", "fixture-session", "invalid.invalid", "Übung", str(source)):
                self.assertNotIn(secret, json.dumps(report, ensure_ascii=False))
            print("Synthetic PostgreSQL archive rehearsal:", json.dumps(report, sort_keys=True))
