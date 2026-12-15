"""Create and tear down an isolated native test schema."""
import os
import uuid
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from database import PostgreSQLBackend
from postgres_schema import initialize


@contextmanager
def isolated_backend(*, migrate=True, **options):
    dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
    schema = "gw_fixture_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            with PostgreSQLBackend(make_conninfo(dsn, options="-c search_path=" + schema), **options) as backend:
                if migrate:
                    initialize(backend)
                yield backend
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
