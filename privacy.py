"""Account-scoped export and deletion. Call deletion inside a verified write transaction."""
from database import execute_portable, begin_raid_write, raid_write_lock, named_rows
import sqlite3
import json
import time

from flask import abort
from security import audit

# Explicit projections: no passwords, bearer tokens, token digests, recovery codes,
# session credentials, configuration secrets or other accounts' records.
EXPORT = {
    "memberships": ("members", "guild_id"),
    "roles": ("guild_roles", "guild_id,role"),
    "characters": ("bnet_characters", "region,character_id,slug,name,verified"),
    "character_classes": ("bnet_character_classes", "region,character_id,class_token"),
    "character_proofs": ("bnet_claims", "guild_id,character_key,region,character_id"),
    "character_links": ("character_claims", "guild_id,character_key,name"),
    "archived_links": ("archived_character_links", "guild_id,character_key,name"),
    "guild_access": ("bnet_access", "guild_id,expires,rank"),
    "main_characters": ("bnet_main", "guild_id,character_key"),
    "specializations": ("bnet_character_specs", "region,character_id,main_spec,off_spec,main_slot"),
    "wishlists": ("character_wishlist", "guild_id,region,character_id,spec,item_id,slot,priority,note,source,status,updated"),
    "raid_signups": ("event_signups", "guild_id,event_id,character_key,name,role,status,spec"),
    "raid_plan_positions": ("raid_plan_positions", "guild_id,event_id,stage,position,spec,role"),
    "dashboard_layout": ("dashboard_layout", "version,payload"),
    "dashboard_calendar": ("dashboard_calendar", "mode"),
    "languages": ("user_languages", "ui_language,wow_language"),
    "discord_nickname_preferences": ("discord_nickname_preferences", "guild_id,server_id,enabled,include_rank,last_nick,status,checked"),
    "discord_reminder_preferences": ("discord_dm_preferences", "guild_id,server_id,enabled,minutes"),
    "discord_reminder_jobs": ("discord_dm_jobs", "guild_id,event_id,start_epoch,server_id,status,stamp"),
    "personal_feeds": ("personal_feeds", "guild_id,character,created"),
    "account_calendars": ("account_calendars", "mode,created"),
}

def protected_account(db, user):
    return bool(user["admin"] or execute_portable(db,"SELECT 1 FROM guilds WHERE owner=?", (user["id"],)).fetchone())

def export_account(db, user):
    named_rows(db)
    uid = user["id"]
    result = {
        "schema_version": 1, "exported_at": int(time.time()),
        "account": {"id": uid, "username": user["username"], "admin": bool(user["admin"]),
                    "battle_net_subject": user["subject"]},
    }
    for key, (table, columns) in EXPORT.items():
        result[key] = [dict(row) for row in execute_portable(db,
            f"SELECT {columns} FROM {table} WHERE user_id=?", (uid,))]
    result["owned_guilds"] = [dict(row) for row in execute_portable(db,
        "SELECT id,realm,name FROM guilds WHERE owner=?", (uid,))]
    result["discord"] = [dict(row) for row in execute_portable(db,
        """SELECT l.discord_id,l.username,l.linked,p.avatar,p.server_id,p.verified
        FROM discord_account_links l LEFT JOIN discord_oauth_profiles p USING(discord_id)
        WHERE l.subject=?""", (user["subject"],))]
    from raid_signup import guest_export
    result["discord_guest_data"]=[guest_export(db,row["discord_id"]) for row in result["discord"]]
    result["sessions"] = [dict(row) for row in execute_portable(db,
        "SELECT expires,verified FROM web_sessions WHERE user_id=?", (uid,))]
    result["security_activity"] = [
        {"stamp": row["stamp"], "action": row["action"].rsplit(".", 1)[0] if row["action"].startswith("role.assign.") else row["action"], "guild_id": row["guild_id"]}
        for row in execute_portable(db,"SELECT stamp,action,guild_id FROM security_audit WHERE actor=? ORDER BY stamp", (uid,))]
    # Only structured creator provenance is attributable; no other people's roster
    # or unstructured guild descriptions are copied into an account export.
    result["created_events"] = []
    for row in execute_portable(db,"SELECT realm,guild,payload FROM snapshots"):
        for event in json.loads(row["payload"]).get("events", []):
            if event.get("source") == "web" and event.get("creatorUserId") == uid:
                result["created_events"].append({"realm": row["realm"], "guild": row["guild"],
                    "id": event["id"], "creator_name": event.get("creatorName", "")})
    return result

def remove_event_references(db, uid):
    """Remove only proven native signup rows and explicit creator provenance."""
    raid_write_lock(db)
    named_rows(db)
    signups = {}
    for row in execute_portable(db,"SELECT guild_id,event_id,name FROM event_signups WHERE user_id=?", (uid,)):
        signups.setdefault((row["guild_id"], row["event_id"]), set()).add(row["name"].casefold())
    match = "g.realm=s.realm COLLATE NOCASE AND g.name=s.guild COLLATE NOCASE" if isinstance(db,sqlite3.Connection) else "translate(g.realm,\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\',\'abcdefghijklmnopqrstuvwxyz\')=translate(s.realm,\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\',\'abcdefghijklmnopqrstuvwxyz\') AND translate(g.name,\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\',\'abcdefghijklmnopqrstuvwxyz\')=translate(s.guild,\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\',\'abcdefghijklmnopqrstuvwxyz\')"
    for row in execute_portable(db,"SELECT s.realm,s.guild,s.payload,g.id AS gid FROM snapshots s JOIN guilds g ON "+match).fetchall():
        data = json.loads(row["payload"])
        changed = False
        for event in data.get("events", []):
            if event.get("source") != "web" or not event.get("id", "").startswith("web-"):
                continue
            modified = False
            names = signups.get((row["gid"], event["id"]), set())
            participants = event.get("participants", [])
            remaining = [p for p in participants if p.get("name", "").casefold() not in names]
            if remaining != participants:
                event["participants"] = remaining
                modified = True
            if event.get("creatorUserId") == uid:
                creator = event.pop("creatorName", "")
                event.pop("creatorUserId", None)
                if event.get("raidLead") == creator:
                    event["raidLead"] = ""
                modified = True
            if modified:
                event["revision"] = int(event.get("revision", 0)) + 1
                changed = True
        if changed:
            data["exportedAt"] = int(time.time())
            execute_portable(db,"UPDATE snapshots SET payload=?,exported=? WHERE realm=? AND guild=?",
                       (json.dumps(data, ensure_ascii=False), data["exportedAt"], row["realm"], row["guild"]))

def delete_account(db, user):
    raid_write_lock(db)
    named_rows(db)
    uid, subject = user["id"], user["subject"]
    if protected_account(db, user):
        abort(409, "Administrators and guild owners require an operator-managed transfer before deletion.")
    remove_event_references(db, uid)
    sessions = {r[0] for r in execute_portable(db,"SELECT digest FROM web_sessions WHERE user_id=?", (uid,))}
    recovery = {r[0] for r in execute_portable(db,"SELECT digest FROM bnet_recovery WHERE user_id=?", (uid,))}
    for row in execute_portable(db,"SELECT binding,payload FROM bnet_auth_flow").fetchall():
        payload = json.loads(row["payload"])
        if payload.get("session") in sessions or payload.get("token") in recovery:
            execute_portable(db,"DELETE FROM bnet_auth_flow WHERE binding=?", (row["binding"],))
    link = execute_portable(db,"""SELECT l.discord_id,p.avatar FROM discord_account_links l
        LEFT JOIN discord_oauth_profiles p USING(discord_id) WHERE l.subject=?""", (subject,)).fetchone()
    if link:
        from raid_signup import guest_cleanup
        guest_cleanup(db,link["discord_id"])
        execute_portable(db,"DELETE FROM discord_link_codes WHERE discord_id=?", (link["discord_id"],))
        execute_portable(db,"DELETE FROM discord_oauth_profiles WHERE discord_id=?", (link["discord_id"],))
    execute_portable(db,"DELETE FROM discord_oauth_flows WHERE subject=?", (subject,))
    execute_portable(db,"DELETE FROM discord_account_links WHERE subject=?", (subject,))
    # Delete both FK and legacy non-FK account rows, in dependency order.
    for table in ("event_signups", "members", "personal_feeds", "account_calendars",
                  "character_claims", "archived_character_links", "bnet_claims",
                  "bnet_character_specs", "bnet_character_classes", "bnet_characters",
                  "bnet_state", "bnet_main", "bnet_access", "guild_roles",
                  "dashboard_layout", "dashboard_calendar", "user_languages",
                  "bnet_recovery", "web_sessions", "bnet_identity"):
        execute_portable(db,f"DELETE FROM {table} WHERE user_id=?", (uid,))
    for prefix in ("guild", "join", "personal", "discord-admin", "discord-oauth", "blizzard-config"):
        execute_portable(db,"DELETE FROM attempts WHERE bucket=?", (f"{prefix}:{uid}",))
    # Keep a non-identifying security event, not an orphan numeric account ID.
    execute_portable(db,"UPDATE security_audit SET actor=NULL WHERE actor=?", (uid,))
    for role in ("member", "officer", "raid_leader"):
        execute_portable(db,"UPDATE security_audit SET action=? WHERE action=?",
                   ("role.assign."+role, f"role.assign.{role}.{uid}"))
    execute_portable(db,"DELETE FROM users WHERE id=?", (uid,))
    audit(db, None, "account.delete")
    return (link["discord_id"], link["avatar"]) if link and link["avatar"] else None
