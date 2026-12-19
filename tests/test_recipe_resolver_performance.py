import unittest
from contextlib import contextmanager
from unittest.mock import patch
from recipe_assets import RecipeResolver, load_resolver
from pg_fixture import isolated_backend


class RecipeResolverPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.backend = self.enterContext(isolated_backend())
        self.statements = []
        with self.backend.connect() as db, db.cursor() as cursor:
            cursor.executemany("INSERT INTO item_catalog VALUES (%s,%s,%s,%s,%s)",
                               ((i, "Item "+str(i), "English "+str(i), "icon", 2) for i in range(1,5001)))
            cursor.executemany("INSERT INTO recipe_game_catalog VALUES (%s,%s,%s,%s,%s,%s)",
                               [(1,10,42,"alchemy","Rezept","Recipe"),
                                (2,11,42,"alchemy","Anderes","Other"),
                                (3,12,10000,"alchemy","Fehlt","Missing")])

    @contextmanager
    def connect(self):
        with self.backend.connect() as db:
            execute = db.execute
            def record(query, *args, **kwargs):
                self.statements.append(query)
                return execute(query, *args, **kwargs)
            with patch.object(db, "execute", record):
                yield db

    def test_only_referenced_item_rows_are_loaded(self):
        with self.connect() as db:
            catalog = db.execute("SELECT * FROM recipe_game_catalog").fetchall()
            items = {i:dict(name=n,english=e,icon=ic,quality=q) for i,n,e,ic,q in
                     db.execute("SELECT id,name,english,icon,quality FROM item_catalog")}
        self.assertEqual(len(items), 5000)
        for language in ("de", "en"):
            full = RecipeResolver(catalog, items, language)
            self.statements.clear()
            filtered = load_resolver(self.connect, language)
            self.assertEqual(set(filtered.items), {42})
            self.assertEqual(sum(s.lstrip().upper().startswith("SELECT") for s in self.statements), 2)
            profession = {"id":171, "name":"Alchemie"}
            for recipe, name in [(1,"Rezept"),(2,"Anderes"),(3,"Fehlt"),(0,"unbekannt")]:
                self.assertEqual(filtered.resolve(profession,name,recipe),
                                 full.resolve(profession,name,recipe))

    def test_catalog_update_is_visible_on_next_read(self):
        self.assertEqual(load_resolver(self.connect,"de").items[42]["name"],"Item 42")
        with self.connect() as db:
            db.execute("UPDATE item_catalog SET name='Updated' WHERE id=42")
        self.assertEqual(load_resolver(self.connect,"de").items[42]["name"],"Updated")

    def test_concurrent_catalog_refresh_cannot_mix_recipe_and_product_snapshots(self):
        refreshed = False

        @contextmanager
        def interleaved_connect():
            nonlocal refreshed
            with self.backend.connect() as db:
                execute = db.execute
                def interleave(query, *args, **kwargs):
                    nonlocal refreshed
                    result = execute(query, *args, **kwargs)
                    if query.startswith("SELECT recipe_id,spell_id,item_id") and not refreshed:
                        with self.backend.connect() as writer:
                            writer.execute("UPDATE recipe_game_catalog SET item_id=43 WHERE item_id=42")
                        refreshed = True
                    return result
                with patch.object(db, "execute", interleave):
                    yield db

        previous = load_resolver(interleaved_connect, "de")
        self.assertTrue(refreshed)
        self.assertEqual(set(previous.items), {42})
        current = load_resolver(self.backend.connect, "de")
        self.assertEqual(set(current.items), {43})

    def test_resolver_before_after_measurement(self):
        """Report comparable SQL/materialization timings, not HTTP or wire latency."""
        import json
        import math
        import statistics
        from time import perf_counter

        recipe_query = "SELECT recipe_id,spell_id,item_id,profession,name,english FROM recipe_game_catalog"
        full_query = "SELECT id,name,english,icon,quality FROM item_catalog"
        limited_query = full_query + " WHERE id IN (SELECT item_id FROM recipe_game_catalog)"

        def sample(item_query):
            self.statements.clear()
            started = perf_counter()
            with self.connect() as db:
                catalog = db.execute(recipe_query).fetchall()
                items = db.execute(item_query).fetchall()
                resolver = RecipeResolver(
                    catalog, {i: dict(name=n, english=e, icon=ic, quality=q)
                              for i,n,e,ic,q in items}, "de")
            elapsed_ms = (perf_counter() - started) * 1000
            payload_bytes = len(json.dumps([catalog, items], ensure_ascii=False,
                                           separators=(",", ":")).encode("utf-8"))
            queries = sum(q.lstrip().upper().startswith("SELECT") for q in self.statements)
            return elapsed_ms, payload_bytes, queries, resolver

        queries = {"before": full_query, "after": limited_query}
        samples = {name: [] for name in queries}
        # Warm each query; alternate execution order to reduce warm-cache bias.
        for query in queries.values():
            sample(query)
        for index in range(20):
            for name in (("before", "after") if index % 2 == 0 else ("after", "before")):
                elapsed, size, count, resolver = sample(queries[name])
                self.assertEqual(count, 2)
                self.assertEqual(len(resolver.items), 5000 if name == "before" else 1)
                samples[name].append((elapsed, size, count))
        self.assertLess(samples["after"][0][1], samples["before"][0][1])
        summary = {}
        for name, rows in samples.items():
            durations = sorted(row[0] for row in rows)
            summary[name] = {
                "p50_ms": round(statistics.median(durations), 3),
                "p95_ms": round(durations[math.ceil(0.95 * len(durations)) - 1], 3),
                "materialized_json_bytes": rows[0][1],
                "selects": rows[0][2],
            }
        print("recipe_resolver_benchmark " + json.dumps(summary, sort_keys=True), flush=True)
