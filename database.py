"""Explicit database backends. PostgreSQL application boot is gated until #171."""
import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager
from env_compat import setting


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class SQLiteBackend:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, factory=ClosingConnection)
        try:
            db.execute("PRAGMA foreign_keys=ON")
        except BaseException:
            db.close()
            raise
        return db


def require_sqlite_application():
    backend = setting("GUILDWATCH_DB_BACKEND", "sqlite")
    if backend != "sqlite":
        raise RuntimeError("Application database backend not supported yet; PostgreSQL requires schema and SQL porting (#171)")
    if setting("GUILDWATCH_DATABASE_URL"):
        raise RuntimeError("Database URL configured but application PostgreSQL support is not enabled")


class PostgreSQLBackend:
    """Experimental native SQL adapter for migration tooling and isolated tests.

    Pool is created explicitly after process fork, never at module import.
    Callers use native psycopg SQL and %s parameters, not SQLite syntax.
    """
    def __init__(self, dsn, *, max_size=4, timeout=5):
        if not dsn or not 1 <= max_size <= 16 or not 0 < timeout <= 30:
            raise ValueError("Invalid database pool configuration")
        from psycopg_pool import ConnectionPool
        self._pid = os.getpid()
        self._pool = ConnectionPool(
            conninfo=dsn, min_size=0, max_size=max_size, timeout=timeout,
            kwargs={"connect_timeout": max(1, int(timeout)), "autocommit": False},
            open=False,
        )
        self._pool.open()

    @contextmanager
    def connect(self):
        if os.getpid() != self._pid:
            raise RuntimeError("Database pool cannot be reused after fork")
        with self._pool.connection() as db:
            yield db

    def close(self):
        if os.getpid() != self._pid:
            raise RuntimeError("Database pool cannot be closed after fork")
        self._pool.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def apply_postgres_migrations(backend, migrations):
    """Apply ordered, explicitly versioned native SQL migrations atomically.

    No application DDL is registered in phase 1. Only trusted static SQL.
    One transaction and advisory lock serialize concurrent initializers.
    """
    versions = [version for version, _ in migrations]
    if versions != sorted(set(versions)) or any(type(v) is not int or v < 1 for v in versions):
        raise ValueError("Migrations must have unique ascending positive versions")
    with backend.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(173021701)")
        db.execute("CREATE TABLE IF NOT EXISTS guildwatch_schema_versions (version integer PRIMARY KEY)")
        applied = {r[0] for r in db.execute("SELECT version FROM guildwatch_schema_versions")}
        if not applied.issubset(versions) or applied != set(versions[:len(applied)]):
            raise RuntimeError("Unknown or non-prefix migration history")
        for version, statements in migrations:
            if version in applied:
                continue
            for statement in statements:
                db.execute(statement)
            db.execute("INSERT INTO guildwatch_schema_versions(version) VALUES (%s)", (version,))


def execute_portable(db, sql, params=()):
    """Only for reviewed static statements with no literal question marks or percent signs.

    This is not a general SQL translator. Native dialect-specific SQL stays explicit.
    """
    if isinstance(db, sqlite3.Connection):
        return db.execute(sql, params)
    from psycopg import Connection
    if not isinstance(db, Connection):
        raise TypeError("Unsupported database connection")
    if "%" in sql or sql.count("?") != len(params):
        raise ValueError("Invalid portable SQL parameter markers")
    return db.execute(sql.replace("?", "%s"), params)

class NamedRow(tuple):
    """Preserve positional iteration and named access used by sqlite3.Row callers."""
    def __new__(cls, values, names):
        row = super().__new__(cls, values)
        row._names = names
        return row

    def keys(self):
        return list(self._names)

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self._names.index(key)
            except ValueError:
                raise IndexError(key) from None
        return super().__getitem__(key)


def named_rows(db):
    if isinstance(db, sqlite3.Connection):
        db.row_factory = sqlite3.Row
    else:
        def factory(cursor):
            names = tuple(c.name for c in cursor.description) if cursor.description else ()
            return lambda values: NamedRow(values, names)
        db.row_factory = factory


def raid_write_lock(db):
    """Conservative shared transaction lock for ported raid/identity writers.
    Do not hold across network I/O. SQLite callers retain BEGIN IMMEDIATE.
    """
    if not isinstance(db, sqlite3.Connection):
        db.execute("SELECT pg_advisory_xact_lock(173021702)")


def begin_raid_write(db):
    if isinstance(db, sqlite3.Connection):
        db.execute("BEGIN IMMEDIATE")
    else:
        raid_write_lock(db)


def snapshot_payload(db, realm, guild):
    if isinstance(db, sqlite3.Connection):
        return db.execute("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE", (realm, guild)).fetchone()
    return db.execute("""SELECT payload FROM snapshots WHERE
        translate(realm,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')
        AND translate(guild,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')""", (realm, guild)).fetchone()


def update_snapshot(db, exported, payload, realm, guild):
    if isinstance(db, sqlite3.Connection):
        return db.execute("UPDATE snapshots SET exported=?,payload=? WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE", (exported,payload,realm,guild))
    return db.execute("""UPDATE snapshots SET exported=%s,payload=%s WHERE
        translate(realm,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')
        AND translate(guild,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')""", (exported,payload,realm,guild))


def execute_many(db, sql, rows):
    if isinstance(db, sqlite3.Connection):
        return db.executemany(sql, rows)
    # Execute reviewed static statements within the caller's transaction.
    for params in rows:
        execute_portable(db, sql, params)


def consume_bnet_flow(db, binding, state, now):
    """Consume only a matching, unexpired flow; never release it twice."""
    from hmac import compare_digest
    raid_write_lock(db)
    flow = execute_portable(db, "SELECT state,payload,expires FROM bnet_auth_flow WHERE binding=?", (binding,)).fetchone()
    if not flow or flow[2] <= now or not compare_digest(flow[0], state):
        return None
    if execute_portable(db, "DELETE FROM bnet_auth_flow WHERE binding=? AND state=? AND expires>?", (binding,state,now)).rowcount != 1:
        return None
    return flow


def integrity_errors():
    """Catch integrity violations only, not connectivity or SQL errors."""
    try:
        from psycopg import IntegrityError
    except ImportError:
        return (sqlite3.IntegrityError,)
    return (sqlite3.IntegrityError, IntegrityError)


def database_errors():
    try:
        from psycopg import Error
    except ImportError:
        return (sqlite3.Error,)
    return (sqlite3.Error, Error)


def table_exists(db, name):
    if isinstance(db, sqlite3.Connection):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None
    return db.execute("SELECT to_regclass(%s) IS NOT NULL", (name,)).fetchone()[0]


def json_array_select(db):
    """Expand a bound JSON array of strings without interpolating values."""
    if isinstance(db, sqlite3.Connection):
        return "SELECT value FROM json_each(?)"
    return "SELECT value FROM jsonb_array_elements_text(CAST(? AS jsonb)) AS elements(value)"
