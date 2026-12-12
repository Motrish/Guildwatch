"""Transactional shared signup service for web and Discord."""
import datetime as dt
import json
import sqlite3
import time
from zoneinfo import ZoneInfo
from flask import abort
from discord_support import link_member, discord_event_user
from security import audit, quota

STATUSES=("6","8","2","5","9","remove")
ROLES=("T","H","D")
ATTENDING=(1,3,6,9)
REACTIONS={"✅":("6",None),"🛡":("6","T"),"💚":("6","H"),"⚔":("6","D"),"❔":("8",None),"❌":("2",None),"🪑":("5",None),"🕒":("9",None),"↩":("remove",None)}
REACTION_DISPLAY=("✅","🛡️","💚","⚔️","❔","❌","🪑","🕒","↩️")

def load_event(db,gid,eid,uid,revision):
    db.row_factory=sqlite3.Row
    site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
    obj=db.execute("SELECT * FROM guilds WHERE id=? AND approved=1",(gid,)).fetchone()
    if not site or site[0]!=gid or not obj:abort(404)
    if db.execute("SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='signups'",(gid,)).fetchone():abort(404)
    if not link_member(db,gid,uid):abort(403)
    row=db.execute("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(obj["realm"],obj["name"])).fetchone()
    data=json.loads(row[0]) if row else {"events":[]}
    event=next((e for e in data["events"] if e["id"]==eid and eid.startswith("web-") and e.get("source")=="web"),None)
    if not event or db.execute("SELECT 1 FROM hidden_events WHERE guild_id=? AND event_id=?",(gid,eid)).fetchone():abort(404)
    now=dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None)
    closes=dt.datetime.fromisoformat(event["startTime"])-dt.timedelta(minutes=event.get("signupDeadline",0))
    if now>=closes:abort(409,"Anmeldung geschlossen.")
    if str(event["revision"])!=str(revision):abort(409,"Termin geändert. Bitte erneut öffnen.")
    return obj,data,event

def choices(db,gid,uid):
    db.row_factory=sqlite3.Row
    return [dict(r) for r in db.execute("""SELECT c.character_key,c.name,
        EXISTS(SELECT 1 FROM bnet_main m WHERE m.guild_id=c.guild_id AND m.user_id=c.user_id AND m.character_key=c.character_key) AS main
        FROM character_claims c WHERE c.guild_id=? AND c.user_id=? ORDER BY main DESC,c.name""",(gid,uid))]

def previous(db,gid,eid,uid):
    row=db.execute("SELECT * FROM event_signups WHERE guild_id=? AND event_id=? AND user_id=?",(gid,eid,uid)).fetchone()
    return dict(row) if row else None

def respond(db,gid,eid,uid,revision,key,role,status,limit=16*1024*1024,source="web"):
    if status not in STATUSES:abort(400)
    obj,data,event=load_event(db,gid,eid,uid,revision)
    identity=(gid,eid,uid)
    if status=="remove":
        db.execute("DELETE FROM event_signups WHERE guild_id=? AND event_id=? AND user_id=?",identity)
    else:
        if role not in ROLES:abort(400)
        claim=db.execute("SELECT name FROM character_claims WHERE guild_id=? AND user_id=? AND character_key=?",(gid,uid,key)).fetchone()
        if not claim:abort(403)
        maximum=event.get("capacity",0)
        if maximum and int(status) in ATTENDING:
            occupied=db.execute("SELECT count(*) FROM event_signups WHERE guild_id=? AND event_id=? AND user_id<>? AND character_key<>? AND status IN (1,3,6,9)",(*identity,key)).fetchone()[0]
            if occupied>=maximum:status="5"
        db.execute("DELETE FROM event_signups WHERE guild_id=? AND event_id=? AND character_key=?",(gid,eid,key))
        db.execute("""INSERT INTO event_signups VALUES (?,?,?,?,?,?,?) ON CONFLICT(guild_id,event_id,user_id)
            DO UPDATE SET character_key=excluded.character_key,name=excluded.name,role=excluded.role,status=excluded.status""",
            (*identity,key,claim["name"],role,int(status)))
    event["participants"]=[dict(r) for r in db.execute("SELECT name,role,status FROM event_signups WHERE guild_id=? AND event_id=? ORDER BY name",(gid,eid))]
    data["exportedAt"]=int(time.time())
    db.execute("UPDATE snapshots SET exported=?,payload=? WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(data["exportedAt"],json.dumps(data,ensure_ascii=False),obj["realm"],obj["name"]))
    quota(db,gid,limit)
    audit(db,uid,"event.respond.discord" if source=="discord" else "event.respond",gid)
    return status

def discord_context(db,server,channel,message,discord_id,expected_revision=None):
    db.row_factory=sqlite3.Row
    post=db.execute("""SELECT p.* FROM discord_raid_posts p JOIN discord_config d ON d.guild_id=p.guild_id
        WHERE p.server_id=? AND p.channel_id=? AND p.message_id=? AND d.server_id=p.server_id AND d.raid_channel=p.channel_id AND d.enabled=1""",(server,channel,message)).fetchone()
    if not post:abort(404)
    uid=discord_event_user(db,server,discord_id,post["guild_id"])
    if uid is None:abort(403,"Verbinde dein Discord-Konto in Guildwatch und prüfe deinen Gildenzugang.")
    revision,sep,_=post["fingerprint"].partition(":")
    if not sep or not revision.isdecimal() or (expected_revision is not None and str(expected_revision)!=revision):abort(409,"Terminansicht wird aktualisiert.")
    load_event(db,post["guild_id"],post["event_id"],uid,revision)
    return post["guild_id"],post["event_id"],uid,revision

def discord_choices(connect,server,channel,message,discord_id):
    with connect() as db:
        gid,eid,uid,revision=discord_context(db,server,channel,message,discord_id)
        return gid,revision,choices(db,gid,uid),previous(db,gid,eid,uid)

def discord_respond(connect,server,channel,message,discord_id,status,role=None,key=None,revision=None,limit=16*1024*1024):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        gid,eid,uid,rev=discord_context(db,server,channel,message,discord_id,revision)
        old=previous(db,gid,eid,uid)
        if status!="remove":
            people=choices(db,gid,uid)
            available={p["character_key"]:p for p in people}
            if key is None:
                key=old["character_key"] if old and old["character_key"] in available else next((p["character_key"] for p in people if p["main"]),None)
                if key is None and len(people)==1:key=people[0]["character_key"]
                if key is None:abort(409,"Wähle zuerst deinen Charakter über Charakter / Rolle oder auf der Website.")
            if role is None:role=old["role"] if old and old["character_key"]==key else "D"
        return respond(db,gid,eid,uid,rev,key,role,status,limit,source="discord")
