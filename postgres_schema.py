"""Frozen native PostgreSQL schema; no automatic application activation."""
from pathlib import Path
from database import apply_postgres_migrations

def initialize(backend):
    root = Path(__file__).with_name("migrations") / "postgresql"
    migrations = []
    for version, filename in ((1, "0001_initial.sql"), (2, "0002_discord_guests.sql")):
        # Trusted static DDL; no semicolons in literals.
        statements = tuple(s.strip() for s in (root / filename).read_text(encoding="utf-8").split(";") if s.strip())
        migrations.append((version, statements))
    apply_postgres_migrations(backend, migrations)
