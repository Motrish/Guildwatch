"""Versioned PostgreSQL schema and application bootstrap."""
from pathlib import Path
from database import apply_postgres_migrations

def migration_steps():
    root = Path(__file__).with_name("migrations") / "postgresql"
    migrations = []
    for version, filename in ((1, "0001_initial.sql"), (2, "0002_discord_guests.sql"), (3, "0003_worker_jobs.sql")):
        # Trusted static DDL; no semicolons in literals.
        statements = tuple(s.strip() for s in (root / filename).read_text(encoding="utf-8").split(";") if s.strip())
        migrations.append((version, statements))
    return migrations


def initialize(backend):
    apply_postgres_migrations(backend, migration_steps())


def bootstrap_portal(db):
    """Initialize runtime configuration after native schema migrations.

    Caller owns the transaction. Never execute SQLite legacy migrations here.
    Stable configuration survives repeated starts and concurrent initializers.
    """
    import secrets
    from database import raid_write_lock
    raid_write_lock(db)
    versions = {r[0] for r in db.execute("SELECT version FROM guildwatch_schema_versions")}
    if versions != {version for version, _ in migration_steps()}:
        raise RuntimeError("PostgreSQL portal schema not initialized")
    db.execute("INSERT INTO portal_config VALUES ('session_secret',%s) ON CONFLICT(name) DO NOTHING", (secrets.token_hex(32),))
    # A fresh native database already uses the Battle.net identity model.
    db.execute("INSERT INTO portal_config VALUES ('bnet_auth_migrated','1') ON CONFLICT(name) DO NOTHING")
    for realm, name in db.execute("SELECT realm,guild FROM snapshots").fetchall():
        db.execute("""INSERT INTO guilds(id,realm,name) VALUES (%s,%s,%s)
            ON CONFLICT DO NOTHING""", (secrets.token_urlsafe(15),realm,name))
    return db.execute("SELECT value FROM portal_config WHERE name='session_secret'").fetchone()[0]
