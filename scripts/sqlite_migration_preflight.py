"""Offline SQLite backup and canonical data inventory for migration preflight.

The source is opened read-only. This tool never connects to PostgreSQL or
performs cutover. The caller must stop application writers before final backup.
"""
import argparse
import base64
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from contextlib import closing


def canonical_row(values):
    """Distinguish NULL, integer, float, Unicode text and arbitrary bytes."""
    def value(v):
        if v is None:
            return ["null", None]
        if isinstance(v, int):
            return ["integer", str(v)]
        if isinstance(v, float):
            return ["real", v.hex()]
        if isinstance(v, str):
            return ["text", v]
        if isinstance(v, (bytes, bytearray, memoryview)):
            return ["blob", base64.b64encode(v).decode("ascii")]
        raise TypeError("Unsupported migration value")
    return json.dumps([value(v) for v in values], ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def row_digest(values):
    return hashlib.sha256(canonical_row(values)).digest()


def quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


def read_only(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Source must be a regular SQLite file")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=15)
    try:
        db.execute("PRAGMA query_only=ON")
        return db
    except BaseException:
        db.close()
        raise


def verify(db):
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("SQLite foreign key check failed")


def manifest(db):
    """Hash a multiset of typed rows, independent of row order or collation.

    The caller must own a consistent read transaction. No raw row values are
    returned. The digest list costs O(rows) memory per table.
    """
    tables = {}
    names = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND substr(name,1,7)<>'sqlite_' ORDER BY name"
    ).fetchall()
    for (name,) in names:
        query = "SELECT * FROM " + quote_identifier(name)
        cursor = db.execute(query)
        columns = [col[0] for col in cursor.description]
        digests = sorted(row_digest(row) for row in cursor)
        combined = hashlib.sha256()
        for digest in digests:
            combined.update(digest)
        tables[name] = {
            "columns": columns,
            "rows": len(digests),
            "sha256": combined.hexdigest(),
        }
    sequences = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence' AND type='table'").fetchone():
        sequences = dict(db.execute("SELECT name,seq FROM sqlite_sequence ORDER BY name"))
    return {"format": 1, "tables": tables, "sqlite_sequences": sequences}


def inspect(path):
    with closing(read_only(path)) as db:
        db.execute("BEGIN")
        verify(db)
        return manifest(db)


def backup(source, destination):
    """Create a new private SQLite backup, verify it, and return its manifest.

    Existing files are never overwritten. On failure remove only the newly
    reserved output. SQLite's backup API includes committed WAL contents.
    """
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if source == destination.resolve():
        raise ValueError("Source and destination must differ")
    with closing(read_only(source)) as src:
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(destination, timeout=15)) as dst:
                src.backup(dst)
                dst.commit()
            return inspect(destination)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--backup", type=Path, help="Create a new verified backup; never overwrite")
    args = parser.parse_args()
    result = backup(args.source, args.backup) if args.backup else inspect(args.source)
    print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True))


if __name__ == "__main__":
    main()
