import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.sqlite_migration_preflight import backup, inspect, canonical_row


class SQLiteMigrationPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / "source.db"
        self.dest = Path(self.temp.name) / "backup.db"

    def test_backup_includes_wal_and_preserves_binary_unicode(self):
        with sqlite3.connect(self.source) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute('CREATE TABLE "weird table"(id INTEGER PRIMARY KEY, label TEXT, payload BLOB)')
            db.execute('INSERT INTO "weird table" VALUES (?,?,?)', (1, "Grüße 世界", bytes((0, 255))))
            db.commit()
            expected = inspect(self.source)
            self.assertEqual(backup(self.source, self.dest), expected)
            self.assertEqual(inspect(self.dest), expected)
            with sqlite3.connect(self.dest) as dest:
                self.assertEqual(dest.execute('SELECT label,payload FROM "weird table"').fetchone(),
                                 ("Grüße 世界", bytes((0, 255))))
        self.assertEqual(inspect(self.source), expected)

    def test_no_overwrite_and_failed_backup_removes_output(self):
        with sqlite3.connect(self.source) as db:
            db.execute("CREATE TABLE t(id INTEGER)")
            db.execute("INSERT INTO t VALUES (1)")
        before = self.source.read_bytes()
        self.dest.write_bytes(b"untouched")
        with self.assertRaises(FileExistsError):
            backup(self.source, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"untouched")
        self.dest.unlink()
        with patch("scripts.sqlite_migration_preflight.inspect", side_effect=ValueError("injected")):
            with self.assertRaises(ValueError):
                backup(self.source, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.source.read_bytes(), before)

    def test_canonical_types_and_order_independent_duplicates(self):
        values = (None, 1, 1.0, "1", b"1")
        self.assertEqual(len({canonical_row([v]) for v in values}), len(values))
        for path, rows in ((self.source, [(1,), (2,), (1,)]), (self.dest, [(2,), (1,), (1,)])):
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE t(id INTEGER)")
                db.executemany("INSERT INTO t VALUES (?)", rows)
        self.assertEqual(inspect(self.source), inspect(self.dest))
        with sqlite3.connect(self.dest) as db:
            db.execute("DELETE FROM t WHERE rowid=(SELECT min(rowid) FROM t)")
        self.assertNotEqual(inspect(self.source), inspect(self.dest))

    def test_foreign_key_failure_does_not_create_backup(self):
        with sqlite3.connect(self.source) as db:
            db.executescript("CREATE TABLE p(id INTEGER PRIMARY KEY); "
                             "CREATE TABLE c(pid INTEGER REFERENCES p(id)); "
                             "INSERT INTO c VALUES(9);")
        with self.assertRaises(ValueError):
            backup(self.source, self.dest)
        self.assertFalse(self.dest.exists())
