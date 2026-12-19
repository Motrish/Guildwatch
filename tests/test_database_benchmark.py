import os
import unittest
from scripts.benchmark_database import run, summarize, isolated, revision_parity


class DatabaseBenchmarkTests(unittest.TestCase):
    def assert_result(self, result):
        self.assertTrue(result["all_operations_succeeded"], result)
        self.assertEqual(result["writes"]["lost"], 0)
        self.assertEqual(result["writes"]["extra"], 0)
        self.assertTrue(result["writes"]["row_parity"])
        self.assertEqual(result["writes"]["signup_actual"], 10)
        self.assertEqual(result["writes"]["cache_actual"], 5)
        observed = result["lock_observations"]
        self.assertGreaterEqual(observed["samples"], 1)
        self.assertLessEqual(observed["samples_with_waiters"], observed["samples"])
        self.assertGreaterEqual(observed["max_observed_wait_age_ms"], 0)
        if result["client_peak_rss_bytes"] is not None:
            self.assertGreater(result["client_peak_rss_bytes"], 0)
        for record in result["workloads"].values():
            self.assertEqual(record["count"], 5)
            self.assertGreaterEqual(record["p99_ms"], record["p95_ms"])

    def test_offsetting_revision_errors_cannot_pass(self):
        expected = {(1,2):2,(1,3):1}
        actual = {(1,2):1,(1,3):2}
        self.assertEqual(sum(expected.values()),sum(actual.values()))
        self.assertEqual(revision_parity(expected,actual),
                         {"missing":1,"extra":1,"mismatched_rows":2})
        self.assertEqual(revision_parity(expected,dict(expected))["mismatched_rows"],0)

    def test_percentiles(self):
        self.assertEqual(summarize(list(range(1,101)))["p99_ms"],99)
        self.assertIsNone(summarize([])["p95_ms"])

    def test_postgres_rejects_non_benchmark_database(self):
        try:
            import psycopg
        except ImportError:
            self.skipTest("PostgreSQL test dependency unavailable")
        with self.assertRaises(ValueError):
            with isolated("dbname=production"):
                self.fail("Opened non-benchmark database")

    @unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL DSN required")
    def test_native_postgres_workload(self):
        self.assert_result(run(members=4, operations=5, events=3,
                               dsn=os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]))

    @unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL DSN required")
    def test_native_lock_observer_detects_blocked_transaction(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from time import monotonic, sleep
        from scripts.benchmark_database import observe_locks
        with isolated(os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]) as (connect, _):
            with connect() as db:
                db.execute("CREATE TABLE lock_probe (id int PRIMARY KEY)")
                db.execute("INSERT INTO lock_probe VALUES (1)")
            stop, ready = Event(), Event()
            with ThreadPoolExecutor(max_workers=2) as pool:
                def blocked():
                    with connect() as db:
                        db.execute("SET LOCAL lock_timeout='10s'")
                        db.execute("SELECT id FROM lock_probe WHERE id=1 FOR UPDATE")
                with connect() as holder:
                    holder.execute("SELECT id FROM lock_probe WHERE id=1 FOR UPDATE")
                    observer = pool.submit(observe_locks, connect, stop, ready)
                    try:
                        self.assertTrue(ready.wait(5))
                        writer = pool.submit(blocked)
                        deadline = monotonic()+5
                        with connect() as probe:
                            probe.autocommit = True
                            while monotonic()<deadline:
                                waiting = probe.execute("""
                                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                                        WHERE datname=current_database()
                                          AND application_name=current_setting('application_name')
                                          AND wait_event_type='Lock')
                                """).fetchone()[0]
                                if waiting:
                                    break
                                sleep(.02)
                            self.assertTrue(waiting, "writer never blocked")
                            # Give the sampler multiple chances while the row remains locked.
                            sleep(.15)
                    finally:
                        stop.set()
                        observations = observer.result(timeout=10)
                writer.result(timeout=10)
                self.assertGreater(observations["samples_with_waiters"],0)
                self.assertGreater(observations["max_waiting_connections"],0)
                self.assertGreater(observations["max_observed_wait_age_ms"],0)
