from database import execute_portable, named_rows, raid_write_lock, begin_raid_write, snapshot_payload, update_snapshot
import re
import secrets
import time
import hashlib
import json
import unicodedata
from difflib import SequenceMatcher

SCHEMA="""
CREATE TABLE IF NOT EXISTS discord_config (
 guild_id TEXT PRIMARY KEY REFERENCES guilds(id),
 server_id TEXT NOT NULL UNIQUE,
 news_channel TEXT NOT NULL DEFAULT '',
 raid_channel TEXT NOT NULL DEFAULT '',
 recipe_channel TEXT NOT NULL DEFAULT '',
 enabled INTEGER NOT NULL DEFAULT 0,
 event_news INTEGER NOT NULL DEFAULT 0,
 loot_news INTEGER NOT NULL DEFAULT 0,
 participant_names INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS discord_seen (
 guild_id TEXT NOT NULL REFERENCES guilds(id),
 kind TEXT NOT NULL, channel TEXT NOT NULL, event_key TEXT NOT NULL,
 PRIMARY KEY(guild_id,kind,channel,event_key)
);
CREATE TABLE IF NOT EXISTS discord_baseline (
 guild_id TEXT NOT NULL REFERENCES guilds(id),
 kind TEXT NOT NULL, channel TEXT NOT NULL,
 PRIMARY KEY(guild_id,kind,channel)
);
CREATE TABLE IF NOT EXISTS discord_account_links (
 subject TEXT PRIMARY KEY NOT NULL REFERENCES bnet_identity(subject) ON DELETE CASCADE,
 discord_id TEXT NOT NULL UNIQUE,
 username TEXT NOT NULL,
 linked INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS discord_link_codes (
 digest TEXT PRIMARY KEY NOT NULL,
 discord_id TEXT NOT NULL UNIQUE,
 username TEXT NOT NULL,
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 server_id TEXT NOT NULL,
 created INTEGER NOT NULL,
 expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS discord_link_codes_expiry ON discord_link_codes(expires);
CREATE TABLE IF NOT EXISTS discord_raid_posts (
 guild_id TEXT NOT NULL REFERENCES guilds(id),
 event_id TEXT NOT NULL, server_id TEXT NOT NULL, channel_id TEXT NOT NULL,
 message_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
 PRIMARY KEY(guild_id,event_id)
);
"""
def snowflake(value, optional=True):
    return isinstance(value,str) and ((optional and value=="") or bool(re.fullmatch(r"[1-9][0-9]{16,19}",value)) and int(value)<2**64)

def normalized(s):
    s=unicodedata.normalize("NFKC",s.casefold()).replace("ä","ae").replace("ö","oe").replace("ü","ue")
    return " ".join(re.findall(r"\w+",s))

def recipe_question(message):
    m=re.match(r"^\s*(?:hey\s+|hallo\s+)?(?:wer\s+kann\s+|wer\s+stellt\s+|wer\s+craftet\s+|who\s+can\s+)(.{2,160}?)\s*[?!.]*\s*$",message,re.I)
    if not m:return None
    q=re.sub(r"\s+(?:herstellen|her|machen|craften|craft)\s*$","",m.group(1),flags=re.I).strip()
    return q if len(q)>=2 else None

def rank_recipes(recipes,query,limit=5):
    q=normalized(query)
    if not q:return []
    results=[]
    for r in recipes:
        names=[normalized(str(r.get(k,""))) for k in ("name","english","itemName","itemEnglish")]
        ids={str(r.get("spellId")),str(r.get("itemId"))}
        if q.isdecimal():
            score=1 if q in ids else 0
        else:
            score=max([1 if q==n else .94 if q in n and len(q)>=3 else SequenceMatcher(None,q,n).ratio()*.9 for n in names if n] or [0])
        if score>=.72:results.append((score,r))
    results.sort(key=lambda t:(-t[0],-len(t[1]["crafters"]),t[1]["name"].casefold()))
    return [r for _,r in results[:limit]]

def stable_key(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()

# Account linking uses Discord interaction identities and never accepts a
# user-supplied Discord snowflake as proof. Only a hash of the code is stored.
LINK_TTL = 600

def link_guild(db, server_id):
    if not snowflake(server_id, False):return None
    row=execute_portable(db,"""SELECT d.guild_id FROM discord_config d JOIN guilds g ON g.id=d.guild_id
        WHERE d.server_id=? AND d.enabled=1 AND g.approved=1
        AND NOT EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='discord')
        AND (NOT EXISTS(SELECT 1 FROM portal_config WHERE name='site_guild')
             OR d.guild_id=(SELECT value FROM portal_config WHERE name='site_guild'))""",(server_id,)).fetchone()
    return row[0] if row else None

def link_member(db, gid, uid):
    """Match web signup access; Discord membership alone grants no WoW access."""
    from bnet_auth import auto_access
    row=execute_portable(db,"SELECT g.owner,u.admin FROM guilds g JOIN users u ON u.id=? WHERE g.id=? AND g.approved=1",(uid,gid)).fetchone()
    if not row:return False
    return bool(row[1] or row[0]==uid or auto_access(db,gid,uid) or execute_portable(db,
        """SELECT 1 FROM members m JOIN guild_keys k ON k.id=m.key_id
        WHERE m.guild_id=? AND m.user_id=? AND k.guild_id=m.guild_id AND k.kind='viewer' AND k.revoked=0""",(gid,uid)).fetchone())

def issue_link_code(connect, server_id, discord_id, username):
    """Called only by the authenticated Discord bot interaction handler."""
    if not snowflake(discord_id,False):return "unavailable",None
    username="".join(c for c in str(username)[:80] if c.isprintable()) or "Discord"
    now=int(time.time())
    with connect() as db:
        begin_raid_write(db)
        gid=link_guild(db,server_id)
        if not gid:return "unavailable",None
        execute_portable(db,"DELETE FROM discord_link_codes WHERE expires<=?",(now,))
        if execute_portable(db,"SELECT 1 FROM discord_account_links WHERE discord_id=?",(discord_id,)).fetchone():return "linked",None
        previous=execute_portable(db,"SELECT created FROM discord_link_codes WHERE discord_id=?",(discord_id,)).fetchone()
        if previous and now-previous[0]<30:return "cooldown",None
        if not previous and execute_portable(db,"SELECT count(*) FROM discord_link_codes").fetchone()[0]>=2000:return "busy",None
        code=secrets.token_urlsafe(24)
        digest=hashlib.sha256(code.encode("ascii")).hexdigest()
        execute_portable(db,"""INSERT INTO discord_link_codes VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(discord_id) DO UPDATE SET digest=excluded.digest,username=excluded.username,
            guild_id=excluded.guild_id,server_id=excluded.server_id,created=excluded.created,expires=excluded.expires""",
            (digest,discord_id,username,gid,server_id,now,now+LINK_TTL))
    return "created",code

def redeem_link(db, uid, code):
    """Caller holds an IMMEDIATE transaction and has revalidated its web session."""
    from security import audit
    raid_write_lock(db)
    if not isinstance(code,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32}",code):return "invalid"
    now=int(time.time())
    digest=hashlib.sha256(code.encode("ascii")).hexdigest()
    row=execute_portable(db,"SELECT discord_id,username,guild_id,server_id FROM discord_link_codes WHERE digest=? AND expires>?",(digest,now)).fetchone()
    if not row:return "invalid"
    discord_id,username,gid,server_id=row
    if link_guild(db,server_id)!=gid or not link_member(db,gid,uid):return "unavailable"
    identity=execute_portable(db,"SELECT subject FROM bnet_identity WHERE user_id=?",(uid,)).fetchone()
    if not identity:return "unavailable"
    subject=identity[0]
    if execute_portable(db,"SELECT 1 FROM discord_account_links WHERE subject=? OR discord_id=?",(subject,discord_id)).fetchone():return "conflict"
    from raid_signup import guest_cleanup
    guest_cleanup(db,discord_id,uid=uid)
    execute_portable(db,"INSERT INTO discord_account_links VALUES (?,?,?,?)",(subject,discord_id,username,now))
    execute_portable(db,"DELETE FROM discord_link_codes WHERE digest=?",(digest,))
    audit(db,uid,"discord.link",gid)
    return "linked"

def account_link(db,uid):
    row=execute_portable(db,"""SELECT l.discord_id,l.username,l.linked FROM discord_account_links l
        JOIN bnet_identity b ON b.subject=l.subject WHERE b.user_id=?""",(uid,)).fetchone()
    return dict(discord_id=row[0],username=row[1],linked=row[2]) if row else None

def unlink_account(db,uid):
    from security import audit
    raid_write_lock(db)
    row=account_link(db,uid)
    if not row:return False
    # Invalidate outstanding dialogs before changing the account binding.
    execute_portable(db,"DELETE FROM raid_dialog_tickets")
    execute_portable(db,"DELETE FROM discord_account_links WHERE discord_id=?",(row["discord_id"],))
    execute_portable(db,"DELETE FROM discord_link_codes WHERE discord_id=?",(row["discord_id"],))
    audit(db,uid,"discord.unlink")
    return True

def unlink_discord(connect,server_id,discord_id):
    """Only invoked for the actual Discord interaction user."""
    with connect() as db:
        begin_raid_write(db)
        if not link_guild(db,server_id):return "unavailable"
        row=execute_portable(db,"""SELECT b.user_id FROM discord_account_links l JOIN bnet_identity b ON b.subject=l.subject
            WHERE l.discord_id=?""",(discord_id,)).fetchone()
        execute_portable(db,"DELETE FROM discord_link_codes WHERE discord_id=?",(discord_id,))
        if not row:
            execute_portable(db,"DELETE FROM raid_dialog_tickets")
            return "unlinked"
        unlink_account(db,row[0])
        return "unlinked"

def discord_event_user(db,server_id,discord_id,gid):
    """Resolve a future signup actor in the caller's transaction.
    Event visibility, revision, start time and character ownership still need
    validation by the event mutation handler. Never resolve by display name.
    """
    if not snowflake(discord_id,False) or link_guild(db,server_id)!=gid:return None
    if execute_portable(db,"SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='signups'",(gid,)).fetchone():return None
    row=execute_portable(db,"""SELECT b.user_id FROM discord_account_links l
        JOIN bnet_identity b ON b.subject=l.subject WHERE l.discord_id=?""",(discord_id,)).fetchone()
    return row[0] if row and link_member(db,gid,row[0]) else None
