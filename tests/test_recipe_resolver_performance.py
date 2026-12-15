import sqlite3
import tempfile
import unittest
from contextlib import contextmanager, closing
from pathlib import Path
from recipe_assets import SCHEMA, RecipeResolver, load_resolver


class RecipeResolverPerformanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"catalog.db"
        self.statements = []
        with self.connect() as db:
            db.executescript(SCHEMA)
            db.execute("CREATE TABLE item_catalog(id INTEGER PRIMARY KEY,name TEXT,english TEXT,icon TEXT,quality INTEGER)")
            db.executemany("INSERT INTO item_catalog VALUES (?,?,?,?,?)",
                           ((i, "Item "+str(i), "English "+str(i), "icon", 2) for i in range(1,5001)))
            db.executemany("INSERT INTO recipe_game_catalog VALUES (?,?,?,?,?,?)",
                           [(1,10,42,"alchemy","Rezept","Recipe"),
                            (2,11,42,"alchemy","Anderes","Other"),
                            (3,12,10000,"alchemy","Fehlt","Missing")])

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.set_trace_callback(self.statements.append)
            with db:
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
