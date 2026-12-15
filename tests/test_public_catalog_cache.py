import os
import secrets
import unittest
from unittest.mock import Mock, patch
from public_catalog_cache import PublicItemCache, from_environment, redis_client


def item(name="Potion"):
    return {"id":42,"name":name,"icon":"inv_potion_01","quality":2}


class PublicCacheTests(unittest.TestCase):
    def setUp(self):
        self.data = {}
        self.client = Mock()
        self.client.get.side_effect = self.data.get
        self.client.set.side_effect = lambda key,value,ex: self.data.__setitem__(key,value)
        self.key = secrets.token_bytes(32)
        self.cache = PublicItemCache(self.client,namespace="fixture",signing_key=self.key)

    def test_disabled_default_does_not_open_network(self):
        with patch("public_catalog_cache.redis_client") as factory:
            cache = from_environment({})
            self.assertEqual(cache.lookup(42,"de","v1",item),item())
            factory.assert_not_called()

    def test_version_language_and_namespace_isolation(self):
        self.assertEqual(self.cache.lookup(42,"de","v1",lambda:item("Trank")),item("Trank"))
        self.assertEqual(self.cache.lookup(42,"de","v1",lambda:self.fail("cache missed")),item("Trank"))
        self.assertEqual(self.cache.lookup(42,"en","v1",item),item())
        self.assertEqual(self.cache.lookup(42,"de","v2",lambda:item("Neu")),item("Neu"))
        other=PublicItemCache(self.client,namespace="other",signing_key=self.key)
        self.assertEqual(other.lookup(42,"de","v1",lambda:item("Other")),item("Other"))
        self.assertEqual(len(self.data),4)
        self.assertEqual(self.client.set.call_args.kwargs["ex"],300)

    def test_poisoning_and_cross_key_replay(self):
        self.cache.lookup(42,"de","v1",lambda:item("Trank"))
        self.data[self.cache.key(42,"en","v1")]=self.data[self.cache.key(42,"de","v1")]
        self.assertEqual(self.cache.lookup(42,"en","v1",item),item())
        self.data[self.cache.key(42,"de","v2")]=b"malicious"
        self.assertEqual(self.cache.lookup(42,"de","v2",item),item())
        self.assertEqual(self.cache.metrics()["invalid"],2)

    def test_outage_and_missing_generation(self):
        self.client.get.side_effect=TimeoutError
        self.assertEqual(self.cache.lookup(42,"de","v1",item),item())
        self.client.set.assert_not_called()
        self.client.get.reset_mock()
        self.assertEqual(self.cache.lookup(42,"de",None,item),item())
        self.client.get.assert_not_called()

    def test_private_or_invalid_fields_never_cached_and_db_errors_propagate(self):
        with self.assertRaises(ValueError):
            self.cache.lookup(42,"de","v1",lambda:dict(item(),user_id=12))
        self.client.set.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.cache.lookup(42,"de","v1",Mock(side_effect=RuntimeError("database down")))
        self.assertIsNone(self.cache.lookup(42,"de","v1",lambda:None))
        self.client.set.assert_not_called()


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_CACHE_URL"),"isolated cache service required")
class NativePublicCacheTests(unittest.TestCase):
    def test_native_valkey_read_write_ttl_and_version(self):
        import uuid
        client=redis_client(os.environ["GUILDWATCH_TEST_CACHE_URL"])
        self.addCleanup(client.close)
        cache=PublicItemCache(client,namespace="test_"+uuid.uuid4().hex,
                              signing_key=secrets.token_bytes(32),ttl=60)
        keys=[cache.key(42,"de","v1"),cache.key(42,"de","v2")]
        self.addCleanup(lambda:client.delete(*keys))
        self.assertEqual(cache.lookup(42,"de","v1",item),item())
        self.assertEqual(cache.lookup(42,"de","v1",lambda:self.fail("cache missed")),item())
        self.assertTrue(0<client.ttl(keys[0])<=60)
        self.assertEqual(cache.lookup(42,"de","v2",lambda:item("Changed")),item("Changed"))
        self.assertEqual(cache.metrics()["hits"],1)


class ApplicationCatalogCacheTests(unittest.TestCase):
    setUp = PublicCacheTests.setUp

    def test_committed_generation_invalidates_and_rollback_preserves_cache(self):
        import tempfile
        from pathlib import Path
        from database import SQLiteBackend
        from public_catalog_cache import advance_item_generation, item_generation, lookup_item_metadata
        with tempfile.TemporaryDirectory() as directory:
            backend = SQLiteBackend(Path(directory) / "cache.db")
            with backend.connect() as db:
                db.execute("CREATE TABLE portal_config(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
                db.execute("CREATE TABLE item_catalog(id INTEGER PRIMARY KEY,name TEXT,english TEXT,icon TEXT,quality INTEGER)")
                db.execute("INSERT INTO item_catalog VALUES (42,'Trank','Potion','inv_potion_01',2)")
                advance_item_generation(db)
                first = item_generation(db)
            self.assertEqual(lookup_item_metadata(backend.connect, self.cache, 42, "de", first), item("Trank"))
            self.assertEqual(lookup_item_metadata(backend.connect, self.cache, 42, "en", first), item())
            with self.assertRaises(RuntimeError):
                with backend.connect() as db:
                    db.execute("UPDATE item_catalog SET name='Uncommitted'")
                    advance_item_generation(db)
                    raise RuntimeError("Injected rollback")
            with backend.connect() as db:
                self.assertEqual(item_generation(db), first)
                db.execute("UPDATE item_catalog SET name='Neu'")
                advance_item_generation(db)
                second = item_generation(db)
            self.assertNotEqual(first, second)
            self.assertEqual(lookup_item_metadata(backend.connect, self.cache, 42, "de", second), item("Neu"))
            self.client.get.side_effect = TimeoutError
            self.assertEqual(lookup_item_metadata(backend.connect, self.cache, 42, "de", second), item("Neu"))
