"""Rank policy storage and shared authorization."""
import json
import time
from database import begin_raid_write
from guild_rank_names import known_ranks, valid_rank

GROUPS = (
    ("Raids & Kalender", (("events_read","Raids sehen"),("events_create","Raids anlegen"),("events_edit","Raids bearbeiten"),("events_delete","Raids löschen"),("events_visibility","Raid-Sichtbarkeit verwalten"),("events_roster","Teilnehmer verwalten"),("events_plan","Raidaufstellung verwalten"),("events_series","Raidserien verwalten"),("events_signup","Eigene Anmeldung"))),
    ("Mitglieder & Charaktere", (("roster_read","Mitglieder sehen"),("characters_read","Charakterprofile sehen"))),
    ("Berufe & Rezepte", (("recipes_read","Berufe und Rezepte sehen"),)),
    ("Raid & Loot", (("loot_read","Loot sehen"),)),
    ("Discord", (("discord_recipe","Discord-Rezeptabfrage"),("discord_reminders","Persönliche Raid-Erinnerungen"))),
    ("Gildenverwaltung", (("guild_visibility","Gildensichtbarkeit verwalten"),("settings_members","Mitgliedereinstellungen"),("settings_professions","Berufseinstellungen"),("settings_loot","Loot-Einstellungen"),("settings_discord","Discord-Einstellungen"),)),
)
KEYS = frozenset(k for _, items in GROUPS for k,_ in items)
EVENT_WRITES = frozenset(("events_create","events_edit","events_delete","events_visibility","events_roster","events_plan","events_series"))

SETTINGS_WRITES = frozenset(("guild_visibility","settings_members","settings_professions","settings_loot","settings_discord"))

def revision(db,gid):
    row=db.execute("SELECT revision FROM rank_permission_revisions WHERE guild_id=%s",(gid,)).fetchone()
    return row[0] if row else 0

def ranks(db,gid):
    return sorted(set(known_ranks(db,gid)) | {r[0] for r in db.execute("SELECT DISTINCT rank FROM rank_permissions WHERE guild_id=%s",(gid,))})

def initial(db,gid,rank,key):
    if key in EVENT_WRITES:
        return 0  # Individual legacy grants cannot safely be promoted to rank-wide grants.
    if key=="events_read":return 1
    if key=="events_signup":return 0
    if key in ("discord_recipe","discord_reminders"):return 0
    table={"roster_read":"roster_visibility","characters_read":"roster_visibility","recipes_read":"recipe_visibility","loot_read":"guild_view_visibility"}.get(key)
    if not table:return 0
    sql="SELECT visible FROM "+table+" WHERE guild_id=%s"+(" AND module='loot'" if key=="loot_read" else "")
    row=db.execute(sql,(gid,)).fetchone()
    return 1 if row and row[0] else 0

def matrix(db,gid):
    active=revision(db,gid)
    stored={(r,k):v for r,k,v in db.execute("SELECT rank,permission,level FROM rank_permissions WHERE guild_id=%s",(gid,))}
    return {(r,k):stored.get((r,k),0) if active else initial(db,gid,r,k) for r in ranks(db,gid) for k in KEYS}

def save(db,gid,expected,values):
    begin_raid_write(db)
    if revision(db,gid)!=expected:raise RuntimeError("stale policy")
    expected_keys={(r,k) for r in ranks(db,gid) for k in KEYS}
    if not expected_keys or set(values)!=expected_keys or any(type(v) is not int or v not in (0,1,2) for v in values.values()):
        raise ValueError("invalid policy")
    if expected:
        changed=db.execute("UPDATE rank_permission_revisions SET revision=revision+1 WHERE guild_id=%s AND revision=%s",(gid,expected))
    else:
        changed=db.execute("INSERT INTO rank_permission_revisions VALUES (%s,1) ON CONFLICT(guild_id) DO NOTHING",(gid,))
    if changed.rowcount!=1:raise RuntimeError("stale policy")
    db.execute("DELETE FROM rank_permissions WHERE guild_id=%s",(gid,))
    with db.cursor() as cursor:
        cursor.executemany("INSERT INTO rank_permissions VALUES (%s,%s,%s,%s)",[(gid,r,k,v) for (r,k),v in values.items()])

def verified_candidates(db,gid,uid):
    """Resolve the current rank from official roster and fresh account proof.

    A single verified guild character needs no explicit main. With multiple
    eligible characters, use the lowest privilege common to all candidates:
    the caller evaluates each rank separately, never combining grants.
    """
    now=int(time.time())
    row=db.execute("""SELECT g.realm,r.payload FROM guilds g
        JOIN bnet_rosters r ON r.guild_id=g.id
        WHERE g.id=%s AND g.approved=1 AND r.enabled=1 AND r.fetched>%s AND r.fetched<=%s""",
        (gid,now-43200,now)).fetchone()
    if not row:return None
    parts=row[0].split(":")
    if len(parts)!=4 or parts[0]!="Forever" or parts[1] not in ("EU","US"):return None
    region=parts[1].lower()
    try:
        roster=json.loads(row[1])
        if not isinstance(roster,list):return None
        by_id={}
        for p in roster:
            if not isinstance(p,dict) or type(p.get("id")) is not int:return None
            if p["id"] in by_id:return None
            by_id[p["id"]]=p
    except (ValueError,TypeError):return None
    candidates=[]
    # Inspect every known account character in the guild, not only rows that
    # already have a fresh claim. A missing/stale lower-rank claim must never
    # promote the account to the privileges of its remaining officer alt.
    for cid,slug,verified,key,claimed_uid in db.execute("""SELECT c.character_id,c.slug,c.verified,b.character_key,q.user_id
        FROM bnet_characters c JOIN bnet_identity i ON i.user_id=c.user_id
        LEFT JOIN bnet_claims b ON b.user_id=c.user_id AND b.region=c.region AND b.character_id=c.character_id AND b.guild_id=%s
        LEFT JOIN character_claims q ON q.guild_id=b.guild_id AND q.character_key=b.character_key AND q.user_id=b.user_id
        WHERE c.user_id=%s AND c.region=%s""",(gid,uid,region)):
        p=by_id.get(cid)
        if p is None:continue
        if not (now-43200<verified<=now and key and claimed_uid==uid and p.get("slug")==slug
                and isinstance(p.get("name"),str) and p["name"].casefold()==key and valid_rank(p.get("rank"))):
            return None
        candidates.append((key,p["rank"]))
    if not candidates:return None
    main=db.execute("SELECT character_key FROM bnet_main WHERE guild_id=%s AND user_id=%s",(gid,uid)).fetchone()
    # Main selection is self-service. Never let switching to an officer
    # alt increase effective rights beyond the other verified characters.
    if main and not any(key==main[0] for key,_ in candidates):return None
    return tuple(candidates)

def authoritative_rank(db,gid,uid):
    candidates=verified_candidates(db,gid,uid)
    return tuple(sorted({rank for _,rank in candidates})) if candidates else None

def verified_character(db,gid,uid,key):
    return any(name==key for name,_ in (verified_candidates(db,gid,uid) or ()))

def allows(db,gid,uid,key,minimum=1):
    """None means legacy policy; otherwise explicit decision."""
    if key not in KEYS or minimum not in (1,2):return False
    if not revision(db,gid):return None
    row=db.execute("SELECT g.owner,u.admin FROM guilds g LEFT JOIN users u ON u.id=%s WHERE g.id=%s AND g.approved=1",(uid,gid)).fetchone()
    if not row:return False
    if uid is not None and (row[0]==uid or row[1]):return True
    if uid is None:return False
    ranks=authoritative_rank(db,gid,uid)
    if not ranks:return False
    for rank in ranks:
        value=db.execute("SELECT level FROM rank_permissions WHERE guild_id=%s AND rank=%s AND permission=%s",(gid,rank,key)).fetchone()
        if not value or value[0]<minimum:return False
    return True

def legendary_watchlist_allowed(db,gid,uid):
    """Shared HTTP/worker authorization; caller owns a consistent read."""
    import quest_tracker
    if not quest_tracker.LEGENDARY_READY:return False
    from discord_support import link_member
    if uid is None:return False
    row=db.execute("""SELECT g.owner,g.approved,g.visibility,u.admin FROM guilds g
        JOIN users u ON u.id=%s WHERE g.id=%s""",(uid,gid)).fetchone()
    if not row or not row[1]:return False
    if row[0]==uid or row[3]:return True
    if row[2] not in ("public","unlisted") and not link_member(db,gid,uid):return False
    decision=allows(db,gid,uid,"roster_read")
    legacy=db.execute("SELECT visible FROM roster_visibility WHERE guild_id=%s",(gid,)).fetchone()
    if not (bool(legacy and legacy[0]) if decision is None else decision):return False
    if allows(db,gid,uid,"characters_read") is False:return False
    visibility=db.execute("SELECT public_sections FROM armory_visibility WHERE guild_id=%s",(gid,)).fetchone()
    try:
        sections=json.loads(visibility[0]) if visibility else []
        return isinstance(sections,list) and "quests" in sections
    except (ValueError,TypeError):return False

def publication_allowed(db,gid,key):
    """Unbound audiences cannot be evaluated per user. Fail closed after activation."""
    return key in ("events_read","loot_read","recipes_read") and not revision(db,gid)

def migration_losses(db,gid,values):
    """Report legacy individual raid delegates not covered by the proposed matrix."""
    losses=[]
    for uid, in db.execute("SELECT user_id FROM guild_roles WHERE guild_id=%s AND role='raid_leader'",(gid,)):
        ranks=authoritative_rank(db,gid,uid)
        if not ranks or any(values.get((rank,"events_read"),0)<1 or any(values.get((rank,k),0)<2 for k in EVENT_WRITES) for rank in ranks):
            losses.append(uid)
    return losses


def bound_calendar_allowed(db,gid,uid):
    """Private guild-wide ICS: bound to the current site and verified account.
    
    Never upgrade an existing shared calendar key or fall back to legacy grants.
    The bearer token is evaluated against current rank policy on every fetch.
    """
    from discord_support import link_member
    if not gid or uid is None:return False
    row=db.execute("""SELECT 1 FROM guilds g
        JOIN portal_config p ON p.name='site_guild' AND p.value=g.id
        JOIN bnet_identity b ON b.user_id=%s
        JOIN users u ON u.id=b.user_id
        WHERE g.id=%s AND g.approved=1 AND g.calendar=1""",(uid,gid)).fetchone()
    return bool(row and link_member(db,gid,uid) and allows(db,gid,uid,"events_read") is True)
