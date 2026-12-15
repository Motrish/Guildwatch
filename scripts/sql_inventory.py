"""Static checklist of SQLite-specific constructs and DB callsites."""
import re
from pathlib import Path

PATTERNS = {
    "driver": r"sqlite3|row_factory",
    "locking": r"BEGIN IMMEDIATE|BEGIN EXCLUSIVE",
    "upsert": r"INSERT OR (?:IGNORE|REPLACE)",
    "collation": r"COLLATE NOCASE",
    "metadata": r"PRAGMA|sqlite_master|sqlite_schema",
    "identity": r"lastrowid|AUTOINCREMENT|\browid\b",
    "json": r"json_each|json_extract|json_valid|json_tree",
    "limit": r"LIMIT -1",
    "ddl": r"CREATE TABLE|ALTER TABLE|CREATE (?:UNIQUE )?INDEX",
    "sql_calls": r"\.execute(?:many|script)?\s*\(",
}

def inventory(root):
    for path in sorted(list(root.glob("*.py")) + list((root / "scripts").rglob("*.py"))):
        if path.name == "sql_inventory.py":
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            tags = [name for name, pattern in PATTERNS.items() if re.search(pattern, line, re.I)]
            if tags:
                yield str(path.relative_to(root)), line_no, ",".join(tags)

if __name__ == "__main__":
    for record in inventory(Path(__file__).resolve().parents[1]):
        print(*record, sep="\t")
