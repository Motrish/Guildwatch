from database import execute_portable, execute_many, begin_raid_write, named_rows, raid_write_lock, table_exists, json_array_select, database_errors
from blizzard_config import configured_for, settings_for
from database import execute_portable, raid_write_lock
"""Battle.net OAuth proof and opt-in guild roster import. Never store OAuth tokens."""
import os, re, json, time, base64
from urllib.parse import urlencode, quote, urlsplit
from urllib.request import Request
from blizzard_config import settings, configured
from armory import credentials, read_json, character_slug, log
from armory_v2 import obj, arr, label

SCHEMA="""
CREATE TABLE IF NOT EXISTS bnet_state(binding TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),state TEXT NOT NULL,region TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bnet_characters(user_id INTEGER NOT NULL REFERENCES users(id),region TEXT NOT NULL,character_id INTEGER NOT NULL,slug TEXT NOT NULL,name TEXT NOT NULL,verified INTEGER NOT NULL,PRIMARY KEY(user_id,region,character_id),UNIQUE(region,character_id));
CREATE TABLE IF NOT EXISTS bnet_character_classes(user_id INTEGER NOT NULL,region TEXT NOT NULL,character_id INTEGER NOT NULL,class_token TEXT NOT NULL,PRIMARY KEY(user_id,region,character_id),FOREIGN KEY(user_id,region,character_id) REFERENCES bnet_characters(user_id,region,character_id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS bnet_claims(guild_id TEXT NOT NULL,character_key TEXT NOT NULL,user_id INTEGER NOT NULL,region TEXT NOT NULL,character_id INTEGER NOT NULL,PRIMARY KEY(guild_id,character_key));
CREATE TABLE IF NOT EXISTS bnet_rosters(guild_id TEXT PRIMARY KEY REFERENCES guilds(id),slug TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0,fetched INTEGER NOT NULL DEFAULT 0,attempted INTEGER NOT NULL DEFAULT 0,payload TEXT NOT NULL DEFAULT '[]');
"""
CLASSES={1:"WARRIOR",2:"PALADIN",3:"HUNTER",4:"ROGUE",5:"PRIEST",7:"SHAMAN",8:"MAGE",9:"WARLOCK",11:"DRUID"}
def redirect_uri(origin):
    try:p=urlsplit(origin)
    except ValueError:raise ValueError("Invalid origin")
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.path or p.query or p.fragment:raise ValueError("Invalid origin")
    return origin+"/account/battlenet/callback"
def authorization_url(origin,state):
    return "https://oauth.battle.net/authorize?"+urlencode(dict(client_id=settings()["client"],response_type="code",scope="wow.profile",redirect_uri=redirect_uri(origin),state=state))
def exchange(code,origin,config=None):
    config=config or settings()
    basic=base64.b64encode((config["client"]+":"+config["secret"]).encode()).decode("ascii")
    data=urlencode(dict(grant_type="authorization_code",code=code,redirect_uri=redirect_uri(origin))).encode()
    response=read_json(Request("https://oauth.battle.net/token",data=data,headers={"Authorization":"Basic "+basic,"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json"}))
    token=response.get("access_token")
    if not isinstance(token,str) or not 1<=len(token)<=8192 or "\r" in token or "\n" in token:raise ValueError("Invalid token")
    return token
def clean_character(c):
    c=obj(c);cid=c.get("id")
    name=c.get("name");surname=c.get("surname")
    if not isinstance(name,str) or not name.strip() or len(name)>100 or type(cid) is not int or not 0<cid<2**63:return None
    if isinstance(surname,str) and surname.strip() and not name.casefold().endswith(" "+surname.casefold()):name+=" "+surname
    slug=character_slug(name)
    if not slug or ("slug" in c and c["slug"]!=slug):return None
    return dict(id=cid,name=name,slug=slug)
def account_class(character):
    for field in ("playable_class","character_class","class"):
        value=character.get(field)
        cid=obj(value).get("id") if isinstance(value,dict) else value
        if type(cid) is int and cid in CLASSES:return CLASSES[cid]
    token=character.get("classToken")
    return token if isinstance(token,str) and token in CLASSES.values() else ""

def clean_account(data):
    if not isinstance(data.get("wow_accounts"),list):raise ValueError("Unexpected account schema")
    result={}
    for account in arr(data["wow_accounts"],100):
        if not isinstance(obj(account).get("characters"),list):raise ValueError("Unexpected character list")
        for character in arr(account["characters"],1000):
            c=clean_character(character)
            if not c:raise ValueError("Invalid character identity in account response")
            token=account_class(character)
            if token:c["classToken"]=token
            result[c["id"]]=c
    if len(result)>200:raise ValueError("Too many characters")
    return list(result.values())
def account_characters(token,region):
    if region not in ("eu","us"):raise ValueError("Invalid region")
    url=f"https://{region}.api.blizzard.com/profile/user/wow?"+urlencode({"namespace":"profile-forever-"+region,"locale":"en_US"})
    return clean_account(read_json(Request(url,headers={"Authorization":"Bearer "+token,"Accept":"application/json"})))
def guild_slug(value):
    return value if isinstance(value,str) and 1<=len(value)<=150 and all(ch.isalpha() or ch.isdigit() or ch=="-" for ch in value) else ""
def suggested_guild_slug(name):
    """Forever's lookup convention; always verify the returned guild identity."""
    if not isinstance(name,str):return ""
    return guild_slug(re.sub(r"\s+","-",name.strip().lower().replace("'","").replace("’","")))
def normalized(value):
    return re.sub(r"[^a-z]","",label(value).lower())
def ruleset(value):
    return {"normal":"PvE","pve":"PvE","pvp":"PvP","rp":"RP-PvE","roleplaying":"RP-PvE","rppve":"RP-PvE","rppvp":"RP-PvP","roleplaypvp":"RP-PvP","roleplayingpvp":"RP-PvP","hardcore":"Hardcore"}.get(normalized(value))
def clean_roster(data,guild,metadata=None):
    parts=guild["realm"].split(":")
    if len(parts)!=4 or parts[1] not in ("EU","US"):raise ValueError("Unknown realm")
    stub=obj(data.get("guild"));meta=obj(metadata) if metadata is not None else stub
    if metadata is not None and (type(stub.get("id")) is not int or stub["id"]<=0 or type(meta.get("id")) is not int or stub["id"]!=meta.get("id")):raise ValueError("Guild roster ID mismatch")
    if label(meta.get("name")).casefold()!=guild["name"].casefold() or ruleset(meta.get("ruleset"))!=parts[2] or normalized(meta.get("faction"))!=parts[3].lower():raise ValueError("Guild identity mismatch")
    members=data.get("members")
    if not isinstance(members,list) or not members or len(members)>5000:raise ValueError("Invalid guild roster")
    result=[];seen=set();names=set()
    for entry in members:
        entry=obj(entry);c=obj(entry.get("character"));person=clean_character(c)
        if not person or person["id"] in seen or person["name"].casefold() in names:raise ValueError("Invalid member identity")
        seen.add(person["id"]);names.add(person["name"].casefold())
        lv=c.get("level");cl=obj(c.get("playable_class") or c.get("character_class")).get("id");rank=entry.get("rank")
        person.update(level=lv if type(lv) is int and 1<=lv<=100 else 0,classToken=CLASSES.get(cl,"") if type(cl) is int else "",rank=rank if type(rank) is int and 0<=rank<=100 else None)
        result.append(person)
    return result
def refresh_roster(connect,guild,testing=False,force=False):
    """Return a safe status. Keep the last good roster on upstream failures."""
    if testing:return "testing"
    if not configured_for(connect):return "unconfigured"
    gid=guild["id"];now=int(time.time())
    parts=guild["realm"].split(":")
    if len(parts)!=4 or parts[0]!="Forever" or parts[1] not in ("EU","US"):return "unsupported"
    region=parts[1].lower()
    with connect() as db:
        begin_raid_write(db)
        row=execute_portable(db,"SELECT slug,enabled,fetched,attempted FROM bnet_rosters WHERE guild_id=?",(gid,)).fetchone()
        if not row or not row[1]:return "disabled"
        if not force and now-row[2]<21600:return "fresh"
        if now-row[3]<(60 if force else 900):return "cooldown"
        slug=guild_slug(row[0])
        if not slug:return "invalid"
        budget="armory-budget:"+str(now//60)
        count=execute_portable(db,"SELECT value FROM portal_config WHERE name=?",(budget,)).fetchone()
        if count and int(count[0])>10:return "budget"
        execute_portable(db,"DELETE FROM portal_config WHERE name LIKE ? AND name<>?",("armory-budget:%",budget,))
        execute_portable(db,"INSERT INTO portal_config VALUES (?, '2') ON CONFLICT(name) DO UPDATE SET value=CAST(CAST(portal_config.value AS BIGINT)+2 AS TEXT)",(budget,))
        execute_portable(db,"UPDATE bnet_rosters SET attempted=? WHERE guild_id=?",(now,gid))
    try:
        token=credentials(settings_for(connect))
        if not token:return "unconfigured"
        base=f"https://{region}.api.blizzard.com/data/wow/guild/{quote(slug,safe='')}"
        query="?"+urlencode({"namespace":"profile-forever-"+region,"locale":"en_US"})
        headers={"Authorization":"Bearer "+token,"Accept":"application/json"}
        meta=read_json(Request(base+query,headers=headers))
        people=clean_roster(read_json(Request(base+"/roster"+query,headers=headers)),guild,meta)
        with connect() as db:
            begin_raid_write(db)
            current=execute_portable(db,"SELECT realm,name,approved,owner FROM guilds WHERE id=?",(gid,)).fetchone()
            if not current or current[0]!=guild["realm"] or current[1]!=guild["name"] or not current[2] or current[3]!=guild["owner"]:return "changed"
            updated=execute_portable(db,"UPDATE bnet_rosters SET fetched=?,payload=? WHERE guild_id=? AND slug=? AND enabled=1 AND attempted=?",(now,json.dumps(people,ensure_ascii=False),gid,slug,now)).rowcount
            if not updated:return "changed"
            from bnet_auth import reconcile_roster
            reconcile_roster(db,gid,people)
            current_ids={(p["id"],p["name"].casefold()) for p in people}
            for key,uid,cid in execute_portable(db,"SELECT character_key,user_id,character_id FROM bnet_claims WHERE guild_id=?",(gid,)).fetchall():
                if (cid,key) not in current_ids:
                    execute_portable(db,"DELETE FROM character_claims WHERE guild_id=? AND character_key=? AND user_id=?",(gid,key,uid))
                    execute_portable(db,"DELETE FROM bnet_claims WHERE guild_id=? AND character_key=?",(gid,key))
        return "imported"
    except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError) as exc:
        log.warning("Blizzard roster refresh failed (%s)",type(exc).__name__)
        return "invalid" if isinstance(exc,ValueError) else "unavailable"
def roster_snapshot(db,gid):
    row=execute_portable(db,"SELECT fetched,payload FROM bnet_rosters WHERE guild_id=? AND enabled=1",(gid,)).fetchone()
    if not row or not row[0] or row[0]<=time.time()-7*86400:return None
    return dict(exportedAt=row[0],characters=json.loads(row[1]))

def cached_roster(db,gid):
    snapshot=roster_snapshot(db,gid)
    return snapshot["characters"] if snapshot else []
def revoke_verified(db,uid,region=None):
    raid_write_lock(db)
    where="user_id=?"+(" AND region=?" if region else "")
    args=(uid,region) if region else (uid,)
    for gid,key in execute_portable(db,"SELECT guild_id,character_key FROM bnet_claims WHERE "+where,args).fetchall():
        execute_portable(db,"DELETE FROM character_claims WHERE guild_id=? AND character_key=? AND user_id=?",(gid,key,uid))
    execute_portable(db,"DELETE FROM bnet_claims WHERE "+where,args)
    execute_portable(db,"DELETE FROM bnet_character_classes WHERE "+where,args)
    execute_portable(db,"DELETE FROM bnet_characters WHERE "+where,args)
