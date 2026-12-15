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
        for record in result["workloads"].values():
            self.assertEqual(record["count"], 5)
            self.assertGreaterEqual(record["p99_ms"], record["p95_ms"])

    def test_sqlite_modes(self):
        for engine in ("sqlite-delete","sqlite-wal"):
            with self.subTest(engine=engine):
                self.assert_result(run(engine, members=4, operations=5, events=3))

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
            with isolated("postgres","dbname=production"):
                self.fail("Opened non-benchmark database")

    @unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL DSN required")
    def test_native_postgres_workload(self):
        self.assert_result(run("postgres", members=4, operations=5, events=3,
                               dsn=os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]))
