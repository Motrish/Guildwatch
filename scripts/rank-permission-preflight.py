"""Read-only, aggregate-only rank policy migration inventory.

Run from the application working directory using:
    docker compose exec -T guildwatch python - < scripts/rank-permission-preflight.py

Does not import app (which initializes schema), make external calls, change
permissions, or output names, account IDs, tokens, credentials or message IDs.
"""
import json
import sys
import time

from database import application_backend
from bnet_auth import auto_access
from discord_support import link_member
import rank_permissions
from guild_rank_names import valid_rank
from postgres_schema import migration_steps


def inventory(db):
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    def scalar(sql, args=()):
        return db.execute(sql, args).fetchone()[0]

    versions = sorted(r[0] for r in db.execute("SELECT version FROM guildwatch_schema_versions"))
    if versions != [v for v, _ in migration_steps()]:
        raise ValueError("schema history mismatch")
    site = db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
    if not site:
        raise ValueError("site not configured")
    gid = site[0]
    guild = db.execute("SELECT approved,owner,visibility,calendar,names,statuses,realm FROM guilds WHERE id=%s", (gid,)).fetchone()
    if not guild:
        raise ValueError("site guild missing")
    approved, owner, visibility, calendar, names, statuses, realm = guild
    now = int(time.time())
    revision = rank_permissions.revision(db, gid)
    blockers = []
    if revision:
        blockers.append("policy_already_active")
    if not approved:
        blockers.append("guild_not_approved")
    if realm.split(":")[:2] not in (["Forever","EU"],["Forever","US"]) or len(realm.split(":")) != 4:
        blockers.append("unsupported_realm")
    roster = db.execute("SELECT enabled,fetched,payload FROM bnet_rosters WHERE guild_id=%s", (gid,)).fetchone()
    roster_valid = False
    observed_ranks = set()
    if roster and roster[0] and now-43200 < roster[1] <= now:
        try:
            people = json.loads(roster[2])
            ids = set()
            if isinstance(people, list) and people:
                roster_valid = True
                for p in people:
                    if not (isinstance(p, dict) and type(p.get("id")) is int and p["id"] not in ids
                            and isinstance(p.get("slug"), str) and p["slug"]
                            and isinstance(p.get("name"), str) and p["name"]
                            and valid_rank(p.get("rank"))):
                        roster_valid = False
                        break
                    ids.add(p["id"])
                    observed_ranks.add(p["rank"])
        except (ValueError,TypeError):
            pass
    if not roster_valid:
        blockers.append("fresh_authoritative_roster_required")
    privileged = scalar("""SELECT count(*) FROM users u JOIN bnet_identity b ON b.user_id=u.id
        WHERE u.admin=1 OR u.id=%s""", (owner,))
    admins = scalar("SELECT count(*) FROM users u JOIN bnet_identity b ON b.user_id=u.id WHERE u.admin=1")
    if not admins:
        blockers.append("battle_net_linked_platform_admin_account_required")

    # The report describes the current server's initial template (or stored
    # matrix if active). It cannot predict unsaved browser edits.
    policy = rank_permissions.matrix(db,gid) if roster_valid else {}
    prefs = db.execute("SELECT value FROM portal_config WHERE name='site_preferences'").fetchone()
    calendar_ranks = set(json.loads(prefs[0]).get("calendar_ranks", [])) if prefs else set()
    manual = {r[0] for r in db.execute("SELECT user_id FROM guild_roles WHERE guild_id=%s AND role='raid_leader'", (gid,))}
    counts = dict(nonprivileged_accounts=0, legacy_members=0, rank_resolvable=0,
                  legacy_members_without_rank_proof=0, legacy_raid_delegates=0,
                  legacy_raid_delegates_losing_any_write=0, legacy_members_without_template_signup_grant=0)
    grants = {k:0 for k in sorted(rank_permissions.KEYS)}
    for uid, in db.execute("SELECT id FROM users WHERE admin=0 AND id IS DISTINCT FROM %s", (owner,)):
        counts["nonprivileged_accounts"] += 1
        member = link_member(db,gid,uid)
        access = auto_access(db,gid,uid)
        ranks = rank_permissions.authoritative_rank(db,gid,uid) if roster_valid else None
        def permits(key, minimum=1):
            return bool(approved and ranks and all(policy.get((r,key),0)>=minimum for r in ranks))
        if member:
            counts["legacy_members"] += 1
            if not ranks:
                counts["legacy_members_without_rank_proof"] += 1
            if not (permits("events_read") and permits("events_signup",2)):
                counts["legacy_members_without_template_signup_grant"] += 1
        if ranks:
            counts["rank_resolvable"] += 1
        if member and (uid in manual or (access and access[0] in calendar_ranks)):
            counts["legacy_raid_delegates"] += 1
            if not permits("events_read") or any(not permits(k,2) for k in rank_permissions.EVENT_WRITES):
                counts["legacy_raid_delegates_losing_any_write"] += 1
        for key in grants:
            minimum = 2 if key in rank_permissions.EVENT_WRITES or key in rank_permissions.SETTINGS_WRITES or key=="events_signup" else 1
            if permits(key,minimum):
                grants[key] += 1
    feeds = dict(
        public_calendar_configured=bool(approved and calendar and visibility in ("public","unlisted")),
        active_shared_calendar_keys=scalar("""SELECT count(*) FROM guild_keys WHERE guild_id=%s AND kind='calendar'
            AND revoked=0 AND closed=0 AND (expires IS NULL OR expires>%s)""",(gid,now)),
        personal_guild_feeds=scalar("SELECT count(*) FROM personal_feeds WHERE guild_id=%s",(gid,)),
        account_feeds_with_guild_claim=scalar("""SELECT count(*) FROM account_calendars a WHERE EXISTS
            (SELECT 1 FROM character_claims c WHERE c.user_id=a.user_id AND c.guild_id=%s)""",(gid,)))
    discord = db.execute("SELECT enabled,raid_channel,news_channel,recipe_channel,event_news,loot_news FROM discord_config WHERE guild_id=%s",(gid,)).fetchone()
    return dict(schema_versions=versions, revision=revision, roster_fresh_and_valid=roster_valid,
        observed_rank_numbers=sorted(observed_ranks) if roster_valid else [],
        matrix_rank_numbers=sorted({r for r,k in policy}), battle_net_linked_privileged_accounts=privileged,
        battle_net_linked_platform_admin_accounts=admins, counts=counts, accounts_with_template_grant=grants,
        calendar=feeds, discord=dict(enabled=bool(discord and discord[0]),
            raid_channel_configured=bool(discord and discord[1]),
            news_configured=bool(discord and discord[2] and (discord[4] or discord[5])),
            recipe_channel_configured=bool(discord and discord[3]),
            tracked_raid_posts=scalar("SELECT count(*) FROM discord_raid_posts WHERE guild_id=%s",(gid,)),
            reminder_opt_ins=scalar("SELECT count(*) FROM discord_dm_preferences WHERE guild_id=%s AND enabled=1",(gid,))),
        blockers=blockers, activation_authorized=False,
        scope="stored_matrix" if revision else "initial_template_only",
        note="Inventory only; live authentication, approved final matrix, external publishing decision, independently reviewed recovery and rollback remain separate gates.")


def main():
    try:
        with application_backend() as backend:
            with backend.connect() as db:
                report=inventory(db)
        print(json.dumps(report,indent=2,sort_keys=True))
        return 2 if report["blockers"] else 0
    except Exception as exc:
        # Never output database errors or connection details.
        print(json.dumps(dict(error=type(exc).__name__,activation_authorized=False)),file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
