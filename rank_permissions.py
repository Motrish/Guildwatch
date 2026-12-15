"""Rank policy storage and shared authorization."""
import json
from bnet_auth import auto_access
from guild_rank_names import known_ranks, valid_rank

GROUPS = (
    ("Raids & Kalender", (("events_read","Raids sehen"),("events_create","Raids anlegen"),("events_edit","Raids bearbeiten"),("events_delete","Raids löschen"),("events_visibility","Raid-Sichtbarkeit verwalten"),("events_roster","Teilnehmer verwalten"),("events_plan","Raidaufstellung verwalten"),("events_series","Raidserien verwalten"),("events_signup","Eigene Anmeldung"))),
    ("Mitglieder & Charaktere", (("roster_read","Mitglieder sehen"),("characters_read","Charakterprofile sehen"))),
    ("Berufe & Rezepte", (("recipes_read","Berufe und Rezepte sehen"),)),
    ("Raid & Loot", (("loot_read","Loot sehen"),)),
    ("Discord", (("discord_recipe","Discord-Rezeptabfrage"),("discord_reminders","Persönliche Raid-Erinnerungen"))),
    ("Gildenverwaltung", (("guild_visibility","Modulfreigaben verwalten"),)),
)
KEYS = frozenset(k for _, items in GROUPS for k,_ in items)
EVENT_WRITES = frozenset(("events_create","events_edit","events_delete","events_visibility","events_roster","events_plan","events_series"))
SCHEMA = """
CREATE TABLE IF NOT EXISTS rank_permission_revisions (
 guild_id TEXT PRIMARY KEY REFERENCES guilds(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL CHECK(revision>=1));
CREATE TABLE IF NOT EXISTS rank_permissions (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 rank INTEGER NOT NULL CHECK(rank BETWEEN 0 AND 100),
 permission TEXT NOT NULL,
 level INTEGER NOT NULL CHECK(level BETWEEN 0 AND 2),
 PRIMARY KEY(guild_id,rank,permission));
"""

def revision(db,gid):
    row=db.execute("SELECT revision FROM rank_permission_revisions WHERE guild_id=?",(gid,)).fetchone()
    return row[0] if row else 0

def ranks(db,gid):
    return sorted(set(known_ranks(db,gid)) | {r[0] for r in db.execute("SELECT DISTINCT rank FROM rank_permissions WHERE guild_id=?",(gid,))})

def initial(db,gid,rank,key):
    if key in EVENT_WRITES:
        row=db.execute("SELECT value FROM portal_config WHERE name='site_preferences'").fetchone()
        return 2 if row and rank in json.loads(row[0]).get("calendar_ranks",[]) else 0
    if key=="events_read":return 1
    if key=="events_signup":return 2
    if key in ("discord_recipe","discord_reminders"):return 1
    table={"roster_read":"roster_visibility","characters_read":"roster_visibility","recipes_read":"recipe_visibility","loot_read":"guild_view_visibility"}.get(key)
    if not table:return 0
    sql="SELECT visible FROM "+table+" WHERE guild_id=?"+(" AND module='loot'" if key=="loot_read" else "")
    row=db.execute(sql,(gid,)).fetchone()
    return 1 if row and row[0] else 0

def matrix(db,gid):
    active=revision(db,gid)
    stored={(r,k):v for r,k,v in db.execute("SELECT rank,permission,level FROM rank_permissions WHERE guild_id=?",(gid,))}
    return {(r,k):stored.get((r,k),0) if active else initial(db,gid,r,k) for r in ranks(db,gid) for k in KEYS}

def save(db,gid,expected,values):
    if revision(db,gid)!=expected:raise RuntimeError("stale policy")
    expected_keys={(r,k) for r in ranks(db,gid) for k in KEYS}
    if not expected_keys or set(values)!=expected_keys or any(type(v) is not int or v not in (0,1,2) for v in values.values()):
        raise ValueError("invalid policy")
    db.execute("DELETE FROM rank_permissions WHERE guild_id=?",(gid,))
    db.executemany("INSERT INTO rank_permissions VALUES (?,?,?,?)",[(gid,r,k,v) for (r,k),v in values.items()])
    db.execute("INSERT INTO rank_permission_revisions VALUES (?,1) ON CONFLICT(guild_id) DO UPDATE SET revision=revision+1",(gid,))

def allows(db,gid,uid,key,minimum=1):
    """None means legacy policy; otherwise explicit decision."""
    if key not in KEYS or minimum not in (1,2):return False
    if not revision(db,gid):return None
    row=db.execute("SELECT g.owner,u.admin FROM guilds g LEFT JOIN users u ON u.id=? WHERE g.id=? AND g.approved=1",(uid,gid)).fetchone()
    if not row:return False
    if uid is not None and (row[0]==uid or row[1]):return True
    if uid is None:return False
    access=auto_access(db,gid,uid)
    if not access or not valid_rank(access[0]):return False
    value=db.execute("SELECT level FROM rank_permissions WHERE guild_id=? AND rank=? AND permission=?",(gid,access[0],key)).fetchone()
    return bool(value and value[0]>=minimum)

def publication_allowed(db,gid,key):
    """Unbound audiences cannot be evaluated per user. Fail closed after activation."""
    return key in ("events_read","loot_read","recipes_read") and not revision(db,gid)

def migration_losses(db,gid,values):
    """Report legacy individual raid delegates not covered by the proposed matrix."""
    losses=[]
    for uid, in db.execute("SELECT user_id FROM guild_roles WHERE guild_id=? AND role='raid_leader'",(gid,)):
        access=auto_access(db,gid,uid)
        rank=access[0] if access else None
        if values.get((rank,"events_read"),0)<1 or any(values.get((rank,k),0)<2 for k in EVENT_WRITES):
            losses.append(uid)
    return losses
