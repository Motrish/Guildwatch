import unittest
from scripts.benchmark_sqlite import run, summarize

class SQLiteBenchmarkTests(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(summarize(list(range(1,101)))["p95_ms"],95)
    def test_synthetic_smoke(self):
        for wal in (False,True):
            result=run(4,3,5,wal)
            self.assertEqual(result["journal"],"WAL" if wal else "DELETE")
            self.assertEqual(result["workloads"]["bot-write"]["count"],5)
            self.assertGreater(result["database_bytes"],0)
