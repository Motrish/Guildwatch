"""Compare a fresh SQLite application schema with isolated native PostgreSQL."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from database import PostgreSQLBackend
from postgres_schema import initialize

ROOT = Path(__file__).resolve().parents[1]

def sqlite_manifest(path):
    with sqlite3.connect(path) as db:
        tables = {}
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            cols = db.execute("SELECT name,type,pk FROM pragma_table_info(?) ORDER BY cid", (name,)).fetchall()
            keys = {}
            for row in db.execute("SELECT id,seq,\x22table\x22,\x22from\x22,\x22to\x22,on_delete FROM pragma_foreign_key_list(?) ORDER BY id,seq", (name,)):
                keys.setdefault(row[0], []).append(tuple(row[2:]))
            indexes = {}
            unique = set()
            for idx, is_unique, origin, partial in db.execute("SELECT name,\x22unique\x22,origin,partial FROM pragma_index_list(?)", (name,)):
                fields = tuple(r[0] for r in db.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (idx,)))
                if origin == "c":
                    indexes[idx] = (fields, bool(is_unique), bool(partial))
                if origin == "u":
                    unique.add(fields)
            tables[name] = (cols, set(tuple(v) for v in keys.values()), indexes, unique)
        return tables

@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL service required")
class NativeSchemaTests(unittest.TestCase):
    def test_schema_parity_and_constraints(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from psycopg import sql
        import uuid
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "gw_schema_" + uuid.uuid4().hex
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite"
            env = dict(os.environ, GUILDWATCH_DB=str(path), GUILDWATCH_DB_BACKEND="sqlite")
            env.pop("GUILDWATCH_DATABASE_URL", None)
            env.pop("GUILDSYNC_DATABASE_URL", None)
            subprocess.run([sys.executable, "-c", "import app"], cwd=ROOT, env=env, check=True, timeout=30)
            expected = sqlite_manifest(path)
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                isolated = make_conninfo(dsn, options="-c search_path=" + schema)
                with PostgreSQLBackend(isolated) as backend:
                    initialize(backend)
                    initialize(backend)
                    with backend.connect() as db:
                        tables = {r[0] for r in db.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema() AND table_type='BASE TABLE'")}
                        self.assertEqual(tables - {"guildwatch_schema_versions", "site_binary_config"}, set(expected))
                        for name, (cols, foreign, indexes, unique) in expected.items():
                            with self.subTest(table=name):
                                actual = db.execute("SELECT column_name,data_type FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=%s ORDER BY ordinal_position", (name,)).fetchall()
                                self.assertEqual(actual, [(n, "bigint" if t.upper()=="INTEGER" else "text") for n,t,_ in cols])
                                constraints = db.execute("""
                                    SELECT c.contype, ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY AS k(num,ord) JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.num ORDER BY k.ord),
                                    target.relname, ARRAY(SELECT a.attname::text FROM unnest(c.confkey) WITH ORDINALITY AS k(num,ord) JOIN pg_attribute a ON a.attrelid=c.confrelid AND a.attnum=k.num ORDER BY k.ord), c.confdeltype
                                    FROM pg_constraint c JOIN pg_class src ON src.oid=c.conrelid JOIN pg_namespace n ON n.oid=src.relnamespace
                                    LEFT JOIN pg_class target ON target.oid=c.confrelid
                                    WHERE n.nspname=current_schema() AND src.relname=%s AND c.contype IN ('p','u','f')
                                    """, (name,)).fetchall()
                                pk = tuple(n for n,_,p in sorted(cols,key=lambda c:c[2]) if p)
                                self.assertEqual([tuple(k) for typ,k,*_ in constraints if typ=="p"], [pk] if pk else [])
                                self.assertEqual({tuple(k) for typ,k,*_ in constraints if typ=="u"}, unique)
                                actions = {"a":"NO ACTION","r":"RESTRICT","c":"CASCADE","n":"SET NULL","d":"SET DEFAULT"}
                                self.assertEqual({tuple((target, a, b, actions[delete]) for a,b in zip(k,ref)) for typ,k,target,ref,delete in constraints if typ=="f"}, foreign)
                                native = {i:(tuple(fields),is_unique,partial) for i,fields,is_unique,partial in db.execute("""
                                    SELECT idx.relname, ARRAY(SELECT a.attname::text FROM unnest(ix.indkey) WITH ORDINALITY k(num,ord) JOIN pg_attribute a ON a.attrelid=src.oid AND a.attnum=k.num ORDER BY k.ord), ix.indisunique, ix.indpred IS NOT NULL
                                    FROM pg_index ix JOIN pg_class src ON src.oid=ix.indrelid JOIN pg_class idx ON idx.oid=ix.indexrelid JOIN pg_namespace n ON n.oid=src.relnamespace
                                    WHERE n.nspname=current_schema() AND src.relname=%s
                                    """, (name,))}
                                for index, definition in indexes.items():
                                    self.assertEqual(native.get(index), definition)
                        identities = set(db.execute("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema=current_schema() AND is_identity='YES'").fetchall())
                        self.assertEqual(identities, {("users","id"),("guild_keys","id"),("security_audit","id")})
                        uid = db.execute("INSERT INTO users(username,password) VALUES ('Fixture','') RETURNING id").fetchone()[0]
                        self.assertGreater(uid, 0)
                    with self.assertRaises(psycopg.errors.UniqueViolation):
                        with backend.connect() as db:
                            db.execute("INSERT INTO users(username,password) VALUES ('fixture','')")
                    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                        with backend.connect() as db:
                            db.execute("INSERT INTO user_languages(user_id) VALUES (-1)")
                    with backend.connect() as db:
                        db.execute("INSERT INTO user_languages(user_id) VALUES (%s)", (uid,))
                        db.execute("DELETE FROM users WHERE id=%s", (uid,))
                        self.assertEqual(db.execute("SELECT count(*) FROM user_languages").fetchone()[0], 0)
                        self.assertEqual(db.execute("SELECT version FROM guildwatch_schema_versions ORDER BY version").fetchall(), [(1,), (2,)])
            finally:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
