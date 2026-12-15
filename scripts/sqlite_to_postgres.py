"""Import a verified SQLite backup into an empty PostgreSQL schema."""
import argparse
import hashlib
import json
import re
from contextlib import closing
from graphlib import TopologicalSorter
from pathlib import Path

import psycopg
from psycopg import sql

from database import migrate_postgres_connection, raid_write_lock
from postgres_schema import migration_steps
from scripts.sqlite_migration_preflight import quote_identifier, read_only, row_digest, verify

VERSION_TABLE = "guildwatch_schema_versions"
BINARY_TABLE = "site_binary_config"
PG_ONLY_TABLES = {BINARY_TABLE, VERSION_TABLE}
OPTIONAL_SQLITE_TABLES = {"worker_jobs"}


def checksum(digests):
    combined = hashlib.sha256()
    for digest in sorted(digests):
        combined.update(digest)
    return {"rows": len(digests), "sha256": combined.hexdigest()}


def sqlite_rows(db, table, columns):
    if table == BINARY_TABLE:
        return db.execute("SELECT name,value FROM portal_config WHERE name='site_logo'")
    fields = ",".join(map(quote_identifier, columns))
    statement = "SELECT " + fields + " FROM " + quote_identifier(table)
    if table == "portal_config":
        statement += " WHERE name<>'site_logo'"
    return db.execute(statement)


def transfer_table(source, target, table, columns):
    relation = sql.Identifier(table)
    fields = sql.SQL(", ").join(map(sql.Identifier, columns))
    command = sql.SQL("COPY {} ({}) FROM STDIN").format(relation, fields)
    digests = []
    with target.cursor() as cursor, cursor.copy(command) as copy:
        for row in sqlite_rows(source, table, columns):
            digests.append(row_digest(row))
            copy.write_row(row)
    expected = checksum(digests)
    with target.cursor(name="guildwatch_migration_verify") as cursor:
        cursor.execute(sql.SQL("SELECT {} FROM {}").format(fields, relation))
        actual = checksum([row_digest(row) for row in cursor])
    if expected != actual:
        raise ValueError(f"Data parity failed for {table}")
    return actual


def copy_database(source, target):
    """Copy within one locked transaction. The caller commits or rolls back."""
    source.execute("BEGIN")
    verify(source)
    steps = migration_steps()
    migrate_postgres_connection(target, steps)
    raid_write_lock(target)
    # Derive the allowlist only from trusted, versioned DDL, not the contents
    # of either input database. Never import into extra application tables.
    expected_tables = {VERSION_TABLE}
    for _, statements in steps:
        for statement in statements:
            match = re.match(r"CREATE TABLE (?:IF NOT EXISTS )?([a-z_][a-z0-9_]*)\s*\(", statement, re.I)
            if match:
                expected_tables.add(match.group(1).lower())
    columns = {}
    identities = []
    for table, field, identity in target.execute("""
        SELECT table_name,column_name,is_identity FROM information_schema.columns
        WHERE table_schema=current_schema() AND table_name<>%s
        ORDER BY table_name,ordinal_position
    """, (VERSION_TABLE,)):
        columns.setdefault(table, []).append(field)
        if identity == "YES":
            identities.append((table, field))
    if set(columns) != expected_tables - {VERSION_TABLE}:
        raise ValueError("Target schema contains unexpected or missing relations")
    src_tables = {name for name, in source.execute("""
        SELECT name FROM sqlite_schema WHERE type='table' AND substr(name,1,7)<>'sqlite_'
    """)}
    # Reject data whose table lacks a reviewed mapping. Empty legacy tables
    # have no rows to transfer and the SQLite backup preserves their schema.
    for name in src_tables - columns.keys():
        if source.execute("SELECT 1 FROM " + quote_identifier(name) + " LIMIT 1").fetchone():
            raise ValueError(f"Unmapped SQLite table data: {name}")
    missing_optional = OPTIONAL_SQLITE_TABLES - src_tables
    for name in columns.keys() - PG_ONLY_TABLES - missing_optional:
        if name not in src_tables:
            raise ValueError(f"SQLite table missing: {name}. Upgrade the isolated source copy first.")
        actual = {field for _, field, *_ in source.execute("PRAGMA table_info(" + quote_identifier(name) + ")")}
        if actual != set(columns[name]):
            raise ValueError(f"SQLite columns differ for {name}. Upgrade the isolated source copy first.")
    relations = sql.SQL(", ").join(map(sql.Identifier, columns))
    target.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(relations))
    for table in columns:
        if target.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))).fetchone():
            raise ValueError(f"Target is not empty: {table}")
    graph = TopologicalSorter({table: set() for table in columns})
    for child, parent in target.execute("""
        SELECT c.relname,p.relname FROM pg_constraint k
        JOIN pg_class c ON c.oid=k.conrelid JOIN pg_class p ON p.oid=k.confrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE k.contype='f' AND n.nspname=current_schema()
    """):
        if child != parent:
            graph.add(child, parent)
    manifests = {
        table: checksum([]) if table in missing_optional else transfer_table(source, target, table, columns[table])
        for table in graph.static_order()
    }
    target.execute("SET CONSTRAINTS ALL IMMEDIATE")
    old_sequences = {}
    if source.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence'").fetchone():
        old_sequences = dict(source.execute("SELECT name,seq FROM sqlite_sequence"))
    for table, field in identities:
        relation, column = sql.Identifier(table), sql.Identifier(field)
        last, = target.execute(sql.SQL("SELECT COALESCE(max({}),0) FROM {}").format(column, relation)).fetchone()
        next_id = max(0, last, old_sequences.get(table, 0)) + 1
        target.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN {} RESTART WITH {}").format(relation, column, sql.Literal(next_id)))
    return manifests


def migrate(source, dsn, *, apply=False):
    with closing(read_only(source)) as src, psycopg.connect(dsn, connect_timeout=5) as target:
        result = copy_database(src, target)
        if not apply:
            target.rollback()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Verified, offline SQLite backup")
    parser.add_argument("--dsn-file", type=Path, required=True, help="Private PostgreSQL connection file")
    parser.add_argument("--apply", action="store_true", help="Commit to the dedicated empty target")
    args = parser.parse_args()
    try:
        dsn = args.dsn_file.read_text(encoding="utf-8").strip()
        if not dsn:
            parser.error("PostgreSQL connection file is empty")
        result = migrate(args.source, dsn, apply=args.apply)
    except (OSError, UnicodeError, psycopg.Error) as exc:
        parser.exit(1, f"Migration failed ({type(exc).__name__})\n")
    except ValueError as exc:
        parser.exit(1, f"Migration failed: {exc}\n")
    print(json.dumps({"committed": args.apply, "tables": result}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
