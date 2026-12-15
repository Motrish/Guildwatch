import sqlite3
from database import execute_portable, execute_many, begin_raid_write, raid_write_lock
"""Battle.net browser identity, recovery and verified guild membership."""
import hashlib
import json
import time
import secrets
from urllib.parse import urlencode
from urllib.request import Request
from armory import read_json
from battlenet import redirect_uri, exchange, account_characters, revoke_verified, account_class
from blizzard_config import settings, configured

SCHEMA = """
CREATE TABLE IF NOT EXISTS bnet_identity (
    subject TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS bnet_auth_flow (
    binding TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    payload TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bnet_recovery (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    digest TEXT NOT NULL UNIQUE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bnet_access (
    guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL,
    rank INTEGER,
    PRIMARY KEY(guild_id,user_id)
);
CREATE TABLE IF NOT EXISTS bnet_character_specs (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    region TEXT NOT NULL, character_id INTEGER NOT NULL,
    main_spec TEXT NOT NULL DEFAULT '', off_spec TEXT NOT NULL DEFAULT '',
    main_slot INTEGER NOT NULL DEFAULT 0 CHECK(main_slot IN (0,1,2)),
    PRIMARY KEY(user_id,region,character_id)
);
CREATE TABLE IF NOT EXISTS bnet_main (
    guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    character_key TEXT NOT NULL,
    PRIMARY KEY(guild_id,user_id)
);
"""

def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def fingerprint(config):
    return digest(json.dumps(config,sort_keys=True))

def authorization_url(origin, state, config=None):
    config=config or settings()
    return "https://oauth.battle.net/authorize?" + urlencode({
        "client_id": config["client"], "response_type": "code", "scope": "openid wow.profile",
        "redirect_uri": redirect_uri(origin), "state": state,
    })

def identity(token):
    info=read_json(Request("https://oauth.battle.net/userinfo", headers={
        "Authorization":"Bearer "+token, "Accept":"application/json"}))
    subject=info.get("sub")
    if not isinstance(subject,str) or not 1<=len(subject)<=255 or any(not 33<=ord(c)<=126 for c in subject):
        raise ValueError("Invalid Battle.net subject")
    tag=info.get("battletag")
    if not isinstance(tag,str) or not 1<=len(tag)<=80 or any(ord(c)<32 or ord(c)==127 for c in tag):
        tag="Battle.net"
    return subject,tag

def create_recovery_token(connect, username):
    token=secrets.token_urlsafe(32)
    with connect() as db:
        begin_raid_write(db)
        row=execute_portable(db,"SELECT id FROM users WHERE username=?",(username,)).fetchone()
        if not row:raise SystemExit("User not found")
        execute_portable(db,"INSERT INTO bnet_recovery VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET digest=excluded.digest,expires=excluded.expires",(row[0],digest(token),int(time.time())+900))
    return token

def migrate(db):
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM portal_config WHERE name='bnet_auth_migrated'").fetchone():return
    db.execute("DELETE FROM web_sessions")
    for table in ("totp_enrollment","passkeys","passkey_challenges","admin_mfa"):
        db.execute("DROP TABLE IF EXISTS "+table)
    db.execute("UPDATE users SET password=''")
    db.execute("DELETE FROM portal_config WHERE name LIKE 'mfa_pending:%'")
    # Old character proofs were not bound to a Battle.net subject.
    for uid, in db.execute("SELECT DISTINCT user_id FROM bnet_characters").fetchall():
        revoke_verified(db,uid)
    db.execute("DELETE FROM bnet_state")
    db.execute("INSERT INTO portal_config VALUES ('bnet_auth_migrated','1')")

def new_user(db,subject,tag,admin=False):
    raid_write_lock(db)
    username=tag
    lookup = "SELECT 1 FROM users WHERE username=? COLLATE NOCASE" if isinstance(db,sqlite3.Connection) else "SELECT 1 FROM users WHERE translate(username,\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\',\'abcdefghijklmnopqrstuvwxyz\')=translate(?,\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\',\'abcdefghijklmnopqrstuvwxyz\')"
    while execute_portable(db,lookup,(username,)).fetchone():
        username=tag[:65]+"-"+secrets.token_hex(4)
    uid=execute_portable(db,"INSERT INTO users(username,password,admin) VALUES (?,'',?) RETURNING id",(username,int(admin))).fetchone()[0]
    execute_portable(db,"INSERT INTO bnet_identity VALUES (?,?)",(subject,uid))
    return uid

def matched_roster(db,gid,region,people,now=None):
    now=int(time.time()) if now is None else now
    row=execute_portable(db,"SELECT r.fetched,r.payload,g.realm FROM bnet_rosters r JOIN guilds g ON g.id=r.guild_id WHERE r.guild_id=? AND r.enabled=1 AND g.approved=1",(gid,)).fetchone()
    if not row or row[0]<=now-21600 or not row[2].startswith("Forever:"+region.upper()+":"):return []
    ids={p["id"]:p["slug"] for p in people}
    return [p for p in json.loads(row[1]) if ids.get(p["id"])==p["slug"]]

def auto_access(db,gid,uid):
    now=int(time.time())
    return execute_portable(db,"""SELECT a.rank FROM bnet_access a JOIN bnet_rosters r ON r.guild_id=a.guild_id
        WHERE a.guild_id=? AND a.user_id=? AND a.expires>? AND r.enabled=1 AND r.fetched>?""",
        (gid,uid,now,now-43200)).fetchone()

def sync_characters(db,uid,region,people,site_id=None):
    raid_write_lock(db)
    for p in people:
        existing=execute_portable(db,"SELECT user_id FROM bnet_characters WHERE region=? AND character_id=?",(region,p["id"])).fetchone()
        if existing and existing[0]!=uid:return False
    previous=dict(execute_portable(db,"SELECT character_id,class_token FROM bnet_character_classes WHERE user_id=? AND region=?",(uid,region)).fetchall())
    revoke_verified(db,uid,region)
    now=int(time.time())
    execute_many(db,"INSERT INTO bnet_characters VALUES (?,?,?,?,?,?)",[(uid,region,p["id"],p["slug"],p["name"],now) for p in people])
    execute_many(db,"INSERT INTO bnet_character_classes VALUES (?,?,?,?)",[(uid,region,p["id"],account_class(p) or previous.get(p["id"],"")) for p in people])
    execute_portable(db,"""DELETE FROM bnet_character_specs WHERE user_id=? AND region=? AND NOT EXISTS (SELECT 1 FROM bnet_characters c WHERE c.user_id=bnet_character_specs.user_id AND c.region=bnet_character_specs.region AND c.character_id=bnet_character_specs.character_id)""",(uid,region))
    for gid,owner in execute_portable(db,"SELECT id,owner FROM guilds WHERE approved=1 AND realm LIKE ?",("Forever:"+region.upper()+":%",)).fetchall():
        matches=matched_roster(db,gid,region,people,now)
        execute_portable(db,"DELETE FROM bnet_access WHERE guild_id=? AND user_id=?",(gid,uid))
        if not matches:continue
        if gid==site_id:
            # Guild membership is independent of admin privileges.
            ranks=[p["rank"] for p in matches if type(p.get("rank")) is int]
            execute_portable(db,"INSERT INTO bnet_access VALUES (?,?,?,?)",(gid,uid,now+43200,min(ranks) if ranks else None))
        elif owner!=uid and not execute_portable(db,"SELECT 1 FROM members m JOIN guild_keys k ON k.id=m.key_id AND k.guild_id=m.guild_id WHERE m.guild_id=? AND m.user_id=? AND k.kind='viewer' AND k.revoked=0",(gid,uid)).fetchone():
            continue
        for member in matches:
            key=member["name"].casefold()
            old=execute_portable(db,"SELECT user_id FROM character_claims WHERE guild_id=? AND character_key=?",(gid,key)).fetchone()
            if old:continue
            if execute_portable(db,"SELECT count(*) FROM character_claims WHERE user_id=?",(uid,)).fetchone()[0]>=200:break
            execute_portable(db,"INSERT INTO character_claims VALUES (?,?,?,?)",(gid,key,uid,member["name"]))
            execute_portable(db,"INSERT INTO bnet_claims VALUES (?,?,?,?,?)",(gid,key,uid,region,member["id"]))
    return True

def character_spec_preferences(db,uid,region,cid,token=""):
    from characters import SELECTABLE_SPECS
    row=execute_portable(db,"SELECT main_spec,off_spec,main_slot FROM bnet_character_specs WHERE user_id=? AND region=? AND character_id=?",(uid,region,cid)).fetchone()
    main,off,slot=tuple(row) if row else ("","",0)
    def valid(spec):
        return spec if SELECTABLE_SPECS.get(spec,{}).get("class_token")==token else ""
    return dict(main_spec=valid(main),off_spec=valid(off),main_slot=slot)

def character_overview(db,uid,site_id=None):
    """Join verified identities to the current official roster by region, ID and slug.

    A cached account name alone never grants eligibility. Legacy claims are
    handled separately by the portal and cannot become Battle.net mains.
    """
    now=int(time.time())
    accounts=execute_portable(db,"""SELECT c.region,c.character_id,c.slug,c.name,c.verified,COALESCE(k.class_token,'')
        FROM bnet_characters c LEFT JOIN bnet_character_classes k
        ON k.user_id=c.user_id AND k.region=c.region AND k.character_id=c.character_id
        WHERE c.user_id=? ORDER BY c.region,lower(c.name)""",(uid,)).fetchall()
    guilds=execute_portable(db,"""SELECT g.id,g.name,g.realm,r.enabled,r.fetched,r.payload
        FROM guilds g LEFT JOIN bnet_rosters r ON r.guild_id=g.id
        WHERE g.approved=1 AND (g.id=? OR (CAST(? AS TEXT) IS NULL AND EXISTS(
          SELECT 1 FROM bnet_claims b WHERE b.guild_id=g.id AND b.user_id=?)))""",(site_id,site_id,uid)).fetchall()
    roster_maps={}
    for gid,name,realm,enabled,fetched,payload in guilds:
        if enabled and fetched and fetched>now-43200:
            roster_maps[gid]={(p["id"],p["slug"]):p for p in json.loads(payload)}
    proofs={(gid,region,cid):key for gid,region,cid,key in execute_portable(db,"""SELECT b.guild_id,b.region,b.character_id,b.character_key
        FROM bnet_claims b JOIN character_claims c ON c.guild_id=b.guild_id AND c.character_key=b.character_key AND c.user_id=b.user_id
        WHERE b.user_id=?""",(uid,))}
    mains=dict(execute_portable(db,"SELECT guild_id,character_key FROM bnet_main WHERE user_id=?",(uid,)).fetchall())
    result=[]
    for region,cid,slug,name,verified,token in accounts:
        matches=[]
        known=False
        for gid,guild_name,realm,enabled,fetched,payload in guilds:
            if not realm.startswith("Forever:"+region.upper()+":"):
                if site_id:known=True
                continue
            if gid not in roster_maps:continue
            known=True
            member=roster_maps[gid].get((cid,slug))
            if member is None:continue
            key=proofs.get((gid,region,cid))
            eligible=bool(key and key==member["name"].casefold() and now-43200<verified<=now)
            matches.append(dict(name=name,region=region,classToken=account_class(member) or token,guild_id=gid,
                guild_name=guild_name,rank=member.get("rank"),character_key=key or "",member=True,known=True,eligible=eligible,
                is_main=bool(eligible and mains.get(gid)==key)))
        result.extend(matches or [dict(name=name,region=region,classToken=token,guild_id=None,guild_name="",rank=None,
            character_key="",member=False,known=known,eligible=False,is_main=False)])
    by_name={(region,name):cid for region,cid,slug,name,verified,token in accounts}
    for p in result:
        cid=by_name[(p["region"],p["name"])]
        p["character_id"]=cid
        p.update(character_spec_preferences(db,uid,p["region"],cid,p["classToken"]))
    return sorted(result,key=lambda p:(not p["is_main"],not p["member"],p["name"].casefold(),p["region"]))

def reconcile_roster(db,gid,people):
    """Update automatic membership after a successful authoritative roster refresh."""
    raid_write_lock(db)
    realm=execute_portable(db,"SELECT realm FROM guilds WHERE id=?",(gid,)).fetchone()[0]
    region=realm.split(":")[1].lower()
    site=execute_portable(db,"SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
    if not site or site[0]!=gid:
        execute_portable(db,"DELETE FROM bnet_access WHERE guild_id=?",(gid,))
        return
    now=int(time.time())
    roster={p["id"]:p for p in people}
    matches={}
    for uid,cid,slug,verified in execute_portable(db,"""SELECT c.user_id,c.character_id,c.slug,c.verified FROM bnet_characters c
        JOIN bnet_identity i ON i.user_id=c.user_id WHERE c.region=? AND c.verified>? AND c.verified<=?""",
        (region,now-43200,now)):
        member=roster.get(cid)
        if member and member["slug"]==slug:
            matches.setdefault(uid,[]).append((member,verified))
    execute_portable(db,"DELETE FROM bnet_access WHERE guild_id=?",(gid,))
    for uid,entries in matches.items():
        ranks=[p["rank"] for p,_ in entries if type(p.get("rank")) is int]
        # An Armory refresh never extends the original account proof lifetime.
        expiry=min(verified for _,verified in entries)+43200
        execute_portable(db,"INSERT INTO bnet_access VALUES (?,?,?,?)",(gid,uid,expiry,min(ranks) if ranks else None))
        for member,_ in entries:
            key=member["name"].casefold()
            if execute_portable(db,"SELECT 1 FROM character_claims WHERE guild_id=? AND character_key=?",(gid,key)).fetchone():continue
            if execute_portable(db,"SELECT count(*) FROM character_claims WHERE user_id=?",(uid,)).fetchone()[0]>=200:break
            execute_portable(db,"INSERT INTO character_claims(guild_id,character_key,user_id,name) VALUES (?,?,?,?)",(gid,key,uid,member["name"]))
            execute_portable(db,"INSERT INTO bnet_claims VALUES (?,?,?,?,?)",(gid,key,uid,region,member["id"]))
