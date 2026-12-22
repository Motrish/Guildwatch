"""PostgreSQL connection pools, schema upgrades and transaction helpers."""
import os
import psycopg
from psycopg_pool import PoolTimeout
from pathlib import Path
from contextlib import contextmanager
from env_compat import setting


def application_dsn():
    dsn = setting("GUILDWATCH_DATABASE_URL")
    dsn_file = setting("GUILDWATCH_DATABASE_URL_FILE")
    if bool(dsn) == bool(dsn_file):
        raise RuntimeError("Set exactly one PostgreSQL URL or URL file")
    if dsn_file:
        try:
            dsn = Path(dsn_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            raise RuntimeError("Cannot read PostgreSQL connection secret") from None
    if not dsn or not dsn.strip():
        raise RuntimeError("PostgreSQL connection secret is empty")
    return dsn


def application_backend():
    dsn = application_dsn()
    try:
        return PostgreSQLBackend(dsn, max_size=int(setting("GUILDWATCH_DB_POOL_SIZE", "4")))
    except (ValueError, psycopg.Error):
        raise RuntimeError("Invalid PostgreSQL connection or pool configuration") from None


class PostgreSQLBackend:
    """Native SQL adapter with one pool per process.

    Pool is created explicitly after process fork, never at module import.
    Each connection is returned to the pool with its default row factory.
    """
    def __init__(self, dsn, *, max_size=4, timeout=5):
        if not dsn or not 1 <= max_size <= 16 or not 0 < timeout <= 30:
            raise ValueError("Invalid database pool configuration")
        from psycopg_pool import ConnectionPool
        from psycopg.rows import tuple_row
        self._pid = os.getpid()
        self._tuple_row = tuple_row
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
            try:
                yield db
            finally:
                db.row_factory = self._tuple_row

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

    Only trusted static SQL is accepted. One transaction and advisory lock serialize concurrent initializers.
    """
    with backend.connect() as db:
        migrate_postgres_connection(db, migrations)


def migrate_postgres_connection(db, migrations):
    """Apply native DDL inside a transaction owned by the caller."""
    versions = [version for version, _ in migrations]
    if versions != sorted(set(versions)) or any(type(v) is not int or v < 1 for v in versions):
        raise ValueError("Migrations must have unique ascending positive versions")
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


class NamedRow(tuple):
    """Preserve positional iteration and named access to query results."""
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
    def factory(cursor):
        names = tuple(c.name for c in cursor.description) if cursor.description else ()
        return lambda values: NamedRow(values, names)
    db.row_factory = factory


def raid_write_lock(db):
    """Conservative shared transaction lock for ported raid/identity writers.
    Do not hold across network I/O.
    """
    db.execute("SELECT pg_advisory_xact_lock(173021702)")


def begin_raid_write(db):
    raid_write_lock(db)


def begin_consistent_read(db):
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")


def snapshot_record(db, realm, guild):
    return db.execute("""SELECT payload,exported FROM snapshots WHERE
        translate(realm,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')
        AND translate(guild,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')""", (realm, guild)).fetchone()


def snapshot_payload(db, realm, guild):
    return snapshot_record(db, realm, guild)


def update_snapshot(db, exported, payload, realm, guild):
    return db.execute("""UPDATE snapshots SET exported=%s,payload=%s WHERE
        translate(realm,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')
        AND translate(guild,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')""", (exported,payload,realm,guild))


def execute_many(db, sql, rows):
    with db.cursor() as cursor:
        cursor.executemany(sql, rows)


def consume_bnet_flow(db, binding, state, now):
    """Consume only a matching, unexpired flow; never release it twice."""
    from hmac import compare_digest
    raid_write_lock(db)
    flow = db.execute("SELECT state,payload,expires FROM bnet_auth_flow WHERE binding=%s", (binding,)).fetchone()
    if not flow or flow[2] <= now or not compare_digest(flow[0], state):
        return None
    if db.execute("DELETE FROM bnet_auth_flow WHERE binding=%s AND state=%s AND expires>%s", (binding,state,now)).rowcount != 1:
        return None
    return flow


def integrity_errors():
    return (psycopg.IntegrityError,)


def database_errors():
    return (psycopg.Error,)


def table_exists(db, name):
    return db.execute("SELECT to_regclass(%s) IS NOT NULL", (name,)).fetchone()[0]


def json_array_select(db):
    """Expand a bound JSON array of strings without interpolating values."""
    return "SELECT value FROM jsonb_array_elements_text(CAST(%s AS jsonb)) AS elements(value)"

def database_unavailable_errors():
    return (psycopg.OperationalError, PoolTimeout)
