"""Versioned PostgreSQL schema and application bootstrap."""
from pathlib import Path
from database import apply_postgres_migrations

def migration_steps():
    root = Path(__file__).with_name("migrations") / "postgresql"
    migrations = []
    for version, filename in ((1, "0001_initial.sql"), (2, "0002_discord_guests.sql"), (3, "0003_worker_jobs.sql"), (4, "0004_access_links.sql"), (5, "0005_rank_permissions.sql"), (6, "0006_rank_policy_rollback.sql"), (7, "0007_raid_signup_notes.sql"), (8, "0008_recipe_activity.sql"), (9, "0009_remove_account_recovery.sql"), (10, "0010_raid_assignment_layout.sql"), (11, "0011_raid_assignment_tasks.sql")):
        # Trusted static DDL; no semicolons in literals.
        statements = tuple(s.strip() for s in (root / filename).read_text(encoding="utf-8").split(";") if s.strip())
        migrations.append((version, statements))
    return migrations


def initialize(backend):
    apply_postgres_migrations(backend, migration_steps())
    from auctionhouse.schema import initialize as initialize_auctionhouse
    initialize_auctionhouse(backend)


def bootstrap_portal(db):
    """Initialize runtime configuration after native schema migrations.

    Caller owns the transaction.
    Stable configuration survives repeated starts and concurrent initializers.
    """
    import secrets
    from database import raid_write_lock
    raid_write_lock(db)
    versions = {r[0] for r in db.execute("SELECT version FROM guildwatch_schema_versions")}
    if versions != {version for version, _ in migration_steps()}:
        raise RuntimeError("PostgreSQL portal schema not initialized")
    db.execute("INSERT INTO portal_config VALUES ('session_secret',%s) ON CONFLICT(name) DO NOTHING", (secrets.token_hex(32),))
    for realm, name in db.execute("SELECT realm,guild FROM snapshots").fetchall():
        db.execute("""INSERT INTO guilds(id,realm,name) VALUES (%s,%s,%s)
            ON CONFLICT DO NOTHING""", (secrets.token_urlsafe(15),realm,name))
    return db.execute("SELECT value FROM portal_config WHERE name='session_secret'").fetchone()[0]

