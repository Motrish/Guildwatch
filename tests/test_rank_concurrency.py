"""Exercise production rank writes using independent database transactions."""
import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from uuid import uuid4

from database import SQLiteBackend, PostgreSQLBackend
import guild_rank_names
import rank_permissions as policy


def seed(db):
    db.execute("CREATE TABLE guilds (id TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE bnet_rosters (guild_id TEXT, enabled INTEGER, fetched BIGINT, payload TEXT)")
    for ddl in (guild_rank_names.SCHEMA, policy.SCHEMA):
        for statement in ddl.split(";"):
            if statement.strip():
                db.execute(statement)
    db.execute("INSERT INTO guilds VALUES ('a')")
    db.execute("INSERT INTO bnet_rosters VALUES (?,?,?,?)",("a",1,int(time.time()),json.dumps([{"rank":0},{"rank":5}])))


def values(level):
    return {(r,k):level for r in (0,5) for k in policy.KEYS}


class RankConcurrencyMixin:
    def race(self, expected):
        barrier=Barrier(2)
        def writer(level):
            barrier.wait(timeout=10)
            try:
                with self.transaction() as db:
                    policy.save(db,"a",expected,values(level))
                return level,"committed"
            except RuntimeError as exc:
                if str(exc)!="stale policy":raise
                return level,"stale"
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(writer,level) for level in (1,2)]
            results=[job.result(timeout=30) for job in jobs]
        self.assertCountEqual([status for _,status in results],["committed","stale"])
        winner=next(level for level,status in results if status=="committed")
        with self.transaction() as db:
            self.assertEqual(policy.revision(db,"a"),expected+1)
            self.assertEqual(policy.matrix(db,"a"),values(winner))

    def test_concurrent_activation(self):
        self.race(0)

    def test_concurrent_update(self):
        with self.transaction() as db:
            policy.save(db,"a",0,values(0))
        self.race(1)

    def test_failed_write_rolls_back_revision_and_cells(self):
        with self.transaction() as db:
            policy.save(db,"a",0,values(1))
        with self.assertRaisesRegex(RuntimeError,"abort transaction"):
            with self.transaction() as db:
                policy.save(db,"a",1,values(2))
                raise RuntimeError("abort transaction")
        with self.transaction() as db:
            self.assertEqual(policy.revision(db,"a"),1)
            self.assertEqual(policy.matrix(db,"a"),values(1))


class SQLiteRankConcurrencyTests(RankConcurrencyMixin,unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.backend=SQLiteBackend(Path(tmp.name)/"rank.db")
        with self.transaction() as db:
            seed(db)

    @contextmanager
    def transaction(self):
        with self.backend.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db


class NativeParameters:
    """Test-only bridge: production rank SQL, native psycopg transactions."""
    def __init__(self,db):
        self.db=db

    def execute(self,sql,args=()):
        return self.db.execute(sql.replace("?","%s"),args)

    def executemany(self,sql,args):
        with self.db.cursor() as cursor:
            cursor.executemany(sql.replace("?","%s"),args)


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"),"isolated PostgreSQL service required")
class PostgreSQLRankConcurrencyTests(RankConcurrencyMixin,unittest.TestCase):
    def setUp(self):
        from psycopg import sql
        self.schema="rank_test_"+uuid4().hex
        self.backend=PostgreSQLBackend(os.environ["GUILDWATCH_TEST_POSTGRES_DSN"],max_size=4,timeout=10)
        self.addCleanup(self.backend.close)
        with self.backend.connect() as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        with self.transaction() as db:
            seed(db)

    def drop_schema(self):
        from psycopg import sql
        with self.backend.connect() as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    @contextmanager
    def transaction(self):
        from psycopg import sql
        with self.backend.connect() as db:
            db.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema)))
            db.execute("SET LOCAL lock_timeout='10s'")
            yield NativeParameters(db)
