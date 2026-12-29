"""Native PostgreSQL tests for inactive immutable profile persistence."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import unittest
import uuid

from database import PostgreSQLBackend
from postgres_schema import initialize
from raid_assignment_contract import InvalidAssignment
from raid_assignment_profiles import append_profile, latest_profile, load_profile
from raid_assignment_tasks import Profile, Requirement


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"),
                     "isolated PostgreSQL service required")
class NativeProfileTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "gw_schema_" + uuid.uuid4().hex
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(lambda: admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(
            sql.Identifier(schema))))
        self.backend = PostgreSQLBackend(make_conninfo(dsn, options="-c search_path=" + schema))
        self.addCleanup(self.backend.close)
        initialize(self.backend)
        with self.backend.connect() as db:
            db.execute("INSERT INTO guilds(id,realm,name) VALUES ('g','r','Guild'),('other','r','Other')")
        self.profile = Profile("g", "standard", 1, (Requirement("heal", "heal", "tank", 2),
                                                   Requirement("kick", "kick", "enemy", 1, 1)))

    def test_roundtrip_scope_and_immutable_history(self):
        with self.backend.connect() as db:
            self.assertIsNone(latest_profile(db, "g", "standard"))
            self.assertEqual(append_profile(db, self.profile, expected_digest=None),
                             self.profile.digest)
            old = load_profile(db, "g", "standard", 1)
            self.assertEqual(old.digest, self.profile.digest)
            self.assertIsNone(load_profile(db, "other", "standard", 1))
            self.assertIsNone(latest_profile(db, "other", "standard"))
            nxt = replace(self.profile, revision=2, requirements=())
            append_profile(db, nxt, expected_digest=old.digest)
            self.assertEqual(latest_profile(db, "g", "standard"), nxt)
            self.assertEqual(load_profile(db, "g", "standard", 1).digest, old.digest)
            with self.assertRaisesRegex(InvalidAssignment, "^stale_profile$"):
                append_profile(db, replace(nxt, revision=3), expected_digest=old.digest)
            with self.assertRaisesRegex(InvalidAssignment, "^stale_profile$"):
                append_profile(db, nxt, expected_digest=nxt.digest)
            self.assertIsNone(load_profile(db, "g", "standard", 3))

    def test_digest_integrity_and_outer_rollback(self):
        with self.assertRaisesRegex(RuntimeError, "^fixture rollback$"):
            with self.backend.connect() as db:
                append_profile(db, self.profile, expected_digest=None)
                raise RuntimeError("fixture rollback")
        with self.backend.connect() as db:
            self.assertIsNone(latest_profile(db, "g", "standard"))
            append_profile(db, self.profile, expected_digest=None)
            db.execute("""UPDATE raid_assignment_profile_requirements SET primary_count=3
                WHERE guild_id='g' AND profile_key='standard' AND requirement_key='heal'""")
            for read in (lambda: latest_profile(db, "g", "standard"),
                         lambda: load_profile(db, "g", "standard", 1)):
                with self.assertRaisesRegex(InvalidAssignment, "^profile_digest_mismatch$"):
                    read()
            with self.assertRaisesRegex(InvalidAssignment, "^profile_digest_mismatch$"):
                append_profile(db, replace(self.profile, revision=2),
                               expected_digest=self.profile.digest)

    def test_concurrent_revision_writers_only_one_succeeds(self):
        from threading import Barrier
        with self.backend.connect() as db:
            append_profile(db, self.profile, expected_digest=None)
        barrier = Barrier(2)

        def writer(target):
            candidate = replace(self.profile, revision=2,
                                requirements=(Requirement("kick", "kick", target, 1),))
            with self.backend.connect() as db:
                barrier.wait(timeout=10)
                try:
                    append_profile(db, candidate, expected_digest=self.profile.digest)
                except InvalidAssignment as exc:
                    self.assertEqual(str(exc), "stale_profile")
                    return None
                return candidate.digest

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(writer, ("enemy", "boss")))
        wins = [value for value in outcomes if value is not None]
        self.assertEqual(len(wins), 1)
        with self.backend.connect() as db:
            self.assertEqual(latest_profile(db, "g", "standard").digest, wins[0])
            self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_profiles").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM raid_assignment_profile_requirements").fetchone()[0], 3)
