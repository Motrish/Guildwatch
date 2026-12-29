"""Inactive profile persistence for the future raid assignment service.

Callers must authorize the guild and hold a caller-owned transaction.
Read paths return no personal data. This module registers no routes or jobs.
"""
from database import raid_write_lock
from raid_assignment_contract import _digest, _require
from raid_assignment_tasks import Profile, Requirement


def _decode(guild, key, rows):
    if not rows:
        return None
    revision, digest = rows[0][0], rows[0][1]
    requirements = tuple(Requirement(row[2], row[3], row[4], row[5], row[6])
                         for row in rows if row[2] is not None)
    profile = Profile(guild, key, revision, requirements)
    _require(profile.digest == digest, "profile_digest_mismatch")
    return profile


def load_profile(db, guild, key, revision):
    """Load an exact immutable revision and rederive its digest in one snapshot."""
    Profile(guild, key, revision, ())
    rows = db.execute("""SELECT p.revision,p.digest,r.requirement_key,r.kind,
                                r.target_key,r.primary_count,r.backup_count
        FROM raid_assignment_profiles p
        LEFT JOIN raid_assignment_profile_requirements r
          ON (r.guild_id,r.profile_key,r.revision)=(p.guild_id,p.profile_key,p.revision)
        WHERE p.guild_id=%s AND p.profile_key=%s AND p.revision=%s
        ORDER BY r.requirement_key""", (guild, key, revision)).fetchall()
    return _decode(guild, key, rows)


def latest_profile(db, guild, key):
    """Return the latest persisted revision, with no cross-guild fallback."""
    Profile(guild, key, 1, ())
    rows = db.execute("""WITH latest AS (
        SELECT guild_id,profile_key,revision,digest FROM raid_assignment_profiles
        WHERE guild_id=%s AND profile_key=%s ORDER BY revision DESC LIMIT 1
        )
        SELECT p.revision,p.digest,r.requirement_key,r.kind,
               r.target_key,r.primary_count,r.backup_count
        FROM latest p LEFT JOIN raid_assignment_profile_requirements r
          ON (r.guild_id,r.profile_key,r.revision)=(p.guild_id,p.profile_key,p.revision)
        ORDER BY r.requirement_key""", (guild, key)).fetchall()
    return _decode(guild, key, rows)


def append_profile(db, profile, *, expected_digest):
    """Insert a new immutable revision, never update an existing one.

    Future authorized writers must use the existing READ COMMITTED transaction
    and write lock and revalidate actor rights before calling. The expected
    digest is None only for a new key. The savepoint prevents partial profile
    inserts if a later requirement insert fails; no commit is performed here.
    """
    _require(type(profile) is Profile, "profile")
    _require(expected_digest is None or _digest(expected_digest), "profile_source")
    # Require a caller-owned transaction rather than silently committing on an
    # autocommit connection. The production backend already disables autocommit.
    _require(not db.autocommit, "profile_transaction")
    raid_write_lock(db)
    with db.transaction():
        current = latest_profile(db, profile.guild, profile.key)
        _require((current is None and expected_digest is None and profile.revision == 1)
                 or (current is not None and current.digest == expected_digest
                     and profile.revision == current.revision + 1), "stale_profile")
        db.execute("""INSERT INTO raid_assignment_profiles
            (guild_id,profile_key,revision,digest) VALUES (%s,%s,%s,%s)""",
                   (profile.guild, profile.key, profile.revision, profile.digest))
        for req in profile.requirements:
            db.execute("""INSERT INTO raid_assignment_profile_requirements
                (guild_id,profile_key,revision,requirement_key,kind,target_key,
                 primary_count,backup_count) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                       (profile.guild, profile.key, profile.revision, req.key, req.kind,
                        req.target, req.primary, req.backup))
        return profile.digest
