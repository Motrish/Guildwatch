import os
import select
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path

from database import PostgreSQLBackend
from worker_jobs import claim, renew, finish, status, health


class LeaseContract:
    def test_only_one_worker_and_recovery(self):
        barrier = Barrier(2)
        def reserve():
            barrier.wait(timeout=5)
            with self.backend.connect() as db:
                return claim(db, "armory", ttl=30, now=100)
        with ThreadPoolExecutor(max_workers=2) as pool:
            tokens = [f.result(timeout=15) for f in (pool.submit(reserve), pool.submit(reserve))]
        self.assertEqual(sum(bool(t) for t in tokens), 1)
        old = next(t for t in tokens if t)
        with self.backend.connect() as db:
            self.assertIsNone(claim(db, "armory", now=129))
            self.assertTrue(renew(db, "armory", old, ttl=30, now=120))
            self.assertIsNone(claim(db, "armory", now=149))
            new = claim(db, "armory", ttl=30, now=150)
            self.assertTrue(new)
            self.assertNotEqual(new, old)
            self.assertFalse(renew(db, "armory", old, now=151))
            self.assertFalse(finish(db, "armory", old, True, now=151))
            self.assertTrue(finish(db, "armory", new, True, interval=20, now=152))
            self.assertIsNone(claim(db, "armory", now=171))
            self.assertTrue(claim(db, "armory", now=172))
            self.assertNotIn("token", status(db)[0])
            self.assertEqual(status(db)[0]["last_success"], 152)

    def test_crashed_process_leaves_a_recoverable_lease(self):
        env = dict(os.environ)
        env.update(GUILDWATCH_DATABASE_URL=self.dsn)
        command = """
from pathlib import Path
from database import application_backend
from env_compat import setting
from worker_jobs import claim
from threading import Event
backend = application_backend()
with backend.connect() as db:
    token = claim(db, 'armory', ttl=30, now=100)
print(token, flush=True)
Event().wait()
"""
        with subprocess.Popen([sys.executable, "-c", command], env=env, text=True, stdout=subprocess.PIPE) as worker:
            try:
                self.assertTrue(select.select([worker.stdout], [], [], 10)[0], "Worker did not reserve the job")
                abandoned = worker.stdout.readline().strip()
                self.assertGreater(len(abandoned), 16)
            finally:
                worker.kill()
                worker.wait(timeout=10)
        with self.backend.connect() as db:
            self.assertIsNone(claim(db, "armory", now=129))
            restarted = claim(db, "armory", now=130)
            self.assertTrue(restarted)
            self.assertFalse(finish(db, "armory", abandoned, True, now=131))
            self.assertTrue(finish(db, "armory", restarted, True, now=131))

    def test_worker_staleness_and_heartbeat(self):
        with self.backend.connect() as db:
            def armory(stamp):
                return next(job for job in health(db, stamp) if job["name"] == "armory")
            self.assertEqual(armory(100)["state"], "pending")
            token = claim(db, "armory", ttl=30, now=100)
            self.assertEqual(armory(105)["state"], "running")
            self.assertEqual(armory(221)["state"], "stale")
            self.assertTrue(finish(db, "armory", token, True, now=120))
            self.assertEqual(armory(130), {"name":"armory", "state":"ok", "last_success":120})

    def test_backoff_survives_new_connection(self):
        with self.backend.connect() as db:
            token = claim(db, "recipes", now=100)
            self.assertTrue(finish(db, "recipes", token, False, now=101))
        with self.backend.connect() as db:
            self.assertIsNone(claim(db, "recipes", now=120))
            token = claim(db, "recipes", now=121)
            self.assertTrue(token)
            self.assertTrue(finish(db, "recipes", token, False, now=122))
        with self.backend.connect() as db:
            self.assertIsNone(claim(db, "recipes", now=161))
            self.assertTrue(claim(db, "recipes", now=162))
            self.assertEqual(status(db)[0]["failures"], 2)

    def test_ah_quota_deferral_preserves_lease_history_and_retries(self):
        with self.backend.connect() as db:
            token = claim(db, "ah-visuals", now=100)
            self.assertTrue(finish(db, "ah-visuals", token, True, interval=20, now=101))
            token = claim(db, "ah-visuals", now=121)
            self.assertTrue(finish(db, "ah-visuals", token, False, now=122))
            token = claim(db, "ah-visuals", now=142)
            self.assertTrue(finish(db, "ah-visuals", token, False, now=143, deferred=True))
            row = status(db)[0]
            self.assertEqual((row["last_success"],row["failures"],row["next_run"]),(101,1,203))
            self.assertIsNone(claim(db, "ah-visuals", now=202))
            new = claim(db, "ah-visuals", now=203)
            self.assertTrue(new)
            self.assertFalse(finish(db, "ah-visuals", token, False, now=204, deferred=True))
            self.assertTrue(finish(db, "ah-visuals", new, True, now=204))
            self.assertEqual(status(db)[0]["failures"],0)
            with self.assertRaises(ValueError):
                finish(db, "armory", "fixture", False, now=205, deferred=True)


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL DSN required")
class PostgreSQLLeaseTests(LeaseContract, unittest.TestCase):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "worker_test_"+uuid.uuid4().hex
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(lambda: admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))))
        self.dsn = make_conninfo(dsn, options="-c search_path="+schema)
        self.backend = PostgreSQLBackend(self.dsn)
        self.addCleanup(self.backend.close)
        from postgres_schema import initialize
        initialize(self.backend)


class EmbeddedSchedulerGuardTests(unittest.TestCase):
    def test_external_mode_starts_no_gunicorn_background_threads(self):
        import runpy
        from unittest.mock import Mock, patch
        config = runpy.run_path(str(Path(__file__).resolve().parents[1]/"gunicorn.conf.py"))
        with patch.dict(os.environ, {"GUILDWATCH_WORKER_MODE":"external"}):
            thread = Mock(side_effect=AssertionError("Embedded thread started"))
            config["post_worker_init"].__globals__["Thread"] = thread
            config["post_worker_init"](Mock())
            thread.assert_not_called()
