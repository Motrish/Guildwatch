import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from database import SQLiteBackend, PostgreSQLBackend, application_backend, apply_postgres_migrations


class SQLiteBackendTests(unittest.TestCase):
    def test_commit_rollback_close_and_foreign_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = SQLiteBackend(Path(tmp) / "db")
            with backend.connect() as db:
                db.execute("CREATE TABLE parent (id integer primary key)")
                db.execute("CREATE TABLE child (id integer references parent(id))")
                db.execute("INSERT INTO parent VALUES (1)")
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")
            with self.assertRaises(sqlite3.IntegrityError):
                with backend.connect() as db:
                    db.execute("INSERT INTO parent VALUES (2)")
                    db.execute("INSERT INTO child VALUES (99)")
            with backend.connect() as db:
                self.assertEqual(db.execute("SELECT id FROM parent").fetchall(), [(1,)])

    def test_application_fails_closed(self):
        for env in ({"GUILDWATCH_DB_BACKEND": "postgresql"},
                    {"GUILDWATCH_DB_BACKEND": "typo"},
                    {"GUILDWATCH_DATABASE_URL": "postgresql://example.invalid/db"}):
            with patch.dict(os.environ, env, clear=True), self.assertRaises(RuntimeError):
                application_backend("unused.sqlite")
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(application_backend("unused.sqlite"), SQLiteBackend)


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL service required")
class PostgreSQLBackendTests(unittest.TestCase):
    def test_transactions_pool_and_migrations(self):
        import psycopg
        from psycopg_pool import PoolTimeout
        with PostgreSQLBackend(os.environ["GUILDWATCH_TEST_POSTGRES_DSN"], max_size=1, timeout=2) as backend:
            migrations = [(1, ("CREATE TABLE gw_adapter_test (id integer PRIMARY KEY)",))]
            apply_postgres_migrations(backend, migrations)
            apply_postgres_migrations(backend, migrations)
            with backend.connect() as db:
                db.execute("INSERT INTO gw_adapter_test VALUES (%s)", (1,))
                with self.assertRaises(PoolTimeout):
                    with backend.connect():
                        pass
            with self.assertRaises(psycopg.IntegrityError):
                with backend.connect() as db:
                    db.execute("INSERT INTO gw_adapter_test VALUES (2)")
                    db.execute("INSERT INTO gw_adapter_test VALUES (1)")
            with backend.connect() as db:
                self.assertEqual(db.execute("SELECT id FROM gw_adapter_test").fetchall(), [(1,)])
            with self.assertRaises(psycopg.Error):
                apply_postgres_migrations(backend, migrations + [(2, ("CREATE TABLE gw_failed (id integer)", "SELECT invalid_column"))])
            with backend.connect() as db:
                self.assertIsNone(db.execute("SELECT to_regclass('gw_failed')").fetchone()[0])
                self.assertEqual(db.execute("SELECT version FROM guildwatch_schema_versions").fetchall(), [(1,)])


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL service required")
class PostgreSQLDashboardTests(unittest.TestCase):
    def test_dashboard_repository_on_postgres(self):
        import dashboard_layout
        with PostgreSQLBackend(os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]) as backend:
            with backend.connect() as db:
                db.execute("CREATE TEMP TABLE users (id bigint PRIMARY KEY) ON COMMIT DROP")
                db.execute("CREATE TEMP TABLE dashboard_calendar (user_id bigint PRIMARY KEY, mode text NOT NULL) ON COMMIT DROP")
                db.execute("CREATE TEMP TABLE dashboard_layout (user_id bigint PRIMARY KEY REFERENCES users(id), version integer NOT NULL, payload text NOT NULL) ON COMMIT DROP")
                db.execute("INSERT INTO users VALUES (1),(2)")
                db.execute("INSERT INTO dashboard_calendar VALUES (1,'off')")
                first = dashboard_layout.save(db, 1, {"hidden": ["calendar"]})
                self.assertEqual(dashboard_layout.load(db, 1), first)
                second = dashboard_layout.save(db, 1, {"hidden": ["gear"]})
                self.assertEqual(dashboard_layout.load(db, 1), second)
                self.assertEqual(dashboard_layout.load(db, 2), dashboard_layout.normalize({}))
                dashboard_layout.reset(db, 1)
                self.assertEqual(dashboard_layout.load(db, 1), dashboard_layout.normalize({}))
                self.assertEqual(db.execute("SELECT count(*) FROM dashboard_calendar").fetchone()[0], 0)
