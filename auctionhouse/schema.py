"""Atomic additive AH migrations within the current Guildwatch PostgreSQL schema.

Independent versions avoid collisions with the core/recipe activity migration stream.
This creates storage only: no external calls or market job activation.
"""
from pathlib import Path


def migration_steps():
    root = Path(__file__).with_name("migrations")
    return ((1, (root / "0001_market.sql").read_text(encoding="utf-8")),)


def initialize(backend):
    with backend.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(31874012)")
        db.execute("CREATE TABLE IF NOT EXISTS ah_schema_versions (version integer PRIMARY KEY)")
        applied = {row[0] for row in db.execute("SELECT version FROM ah_schema_versions")}
        steps = migration_steps()
        versions = [version for version, _ in steps]
        if applied != set(versions[:len(applied)]):
            raise RuntimeError("Unknown or non-prefix AH migration history")
        for version, ddl in steps:
            if version not in applied:
                db.execute(ddl)
                db.execute("INSERT INTO ah_schema_versions(version) VALUES (%s)", (version,))
