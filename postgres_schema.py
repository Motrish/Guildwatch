"""Frozen native PostgreSQL schema; no automatic application activation."""
from pathlib import Path
from database import apply_postgres_migrations

def initialize(backend):
    path = Path(__file__).with_name("migrations") / "postgresql" / "0001_initial.sql"
    # Migration 1 contains static DDL only, no semicolons in literals.
    statements = tuple(s.strip() for s in path.read_text(encoding="utf-8").split(";") if s.strip())
    apply_postgres_migrations(backend, [(1, statements)])
