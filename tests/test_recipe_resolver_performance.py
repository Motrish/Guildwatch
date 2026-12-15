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
