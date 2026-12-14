import json
import sqlite3
import unittest
from contextlib import closing
from scripts.calendar_migration import project

class CalendarMigrationTests(unittest.TestCase):
    def test_projection_and_rollback(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE snapshots(realm TEXT,guild TEXT,payload TEXT)")
            event=dict(id="web-test",participants=[dict(name="Fixture",status=6)],revision=2)
            payload=json.dumps(dict(events=[event]))
            db.execute("INSERT INTO snapshots VALUES ('r','g',?)",(payload,))
            db.commit()
            self.assertEqual(project(db),1)
            self.assertEqual(project(db),1)
            self.assertEqual(json.loads(db.execute("SELECT payload FROM calendar_projection_v1").fetchone()[0]),event)
            self.assertEqual(db.execute("SELECT payload FROM snapshots").fetchone()[0],payload)
            db.execute("UPDATE snapshots SET payload=?",(json.dumps(dict(events=[event,event])),))
            db.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                project(db)
            self.assertEqual(db.execute("SELECT count(*) FROM calendar_projection_v1").fetchone()[0],1)
