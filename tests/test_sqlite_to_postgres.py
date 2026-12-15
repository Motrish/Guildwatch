"""Exercise offline migration and application restore with native PostgreSQL."""
import os
import subprocess
import sys
import tempfile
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
            backup(source, offline)
            original = offline.read_bytes()
            dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
            schema = "gw_restore_" + uuid.uuid4().hex
            with psycopg.connect(dsn, autocommit=True) as admin:
                admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                try:
                    target = make_conninfo(dsn, options="-c search_path=" + schema)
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
                    self.assertEqual(migration.migrate(offline, target, apply=True), before)
                    with self.assertRaisesRegex(ValueError, "Target is not empty"):
                        migration.migrate(offline, target, apply=True)
                    env.update(GUILDWATCH_DB_BACKEND="postgresql", GUILDWATCH_DATABASE_URL=target)
                    subprocess.run([sys.executable, "-c", RESTORE], env=env, cwd=ROOT, timeout=30, check=True)
                    self.assertEqual(offline.read_bytes(), original)
                finally:
                    admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
