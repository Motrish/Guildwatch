"""Transactional shared signup service for web and Discord."""
import datetime as dt
import json
import sqlite3
import time
from zoneinfo import ZoneInfo
from flask import abort
from discord_support import link_member, discord_event_user
from security import audit, quota
from characters import CLASSES, SPECS, SELECTABLE_SPECS, canonical_spec, spec_options

STATUSES=("6","8","2","5","9","remove")
ROLES=("T","M","R","H")
VALID_ROLES=ROLES+("D",)
ATTENDING=(1,3,6,9)
NOTE_STATUSES=(8,9)
NOTE_SCHEMA="""CREATE TABLE IF NOT EXISTS raid_signup_notes (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 event_id TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 note TEXT NOT NULL CHECK(length(note)<=160),PRIMARY KEY(guild_id,event_id,user_id),
 FOREIGN KEY(guild_id,event_id,user_id) REFERENCES event_signups(guild_id,event_id,user_id) ON DELETE CASCADE
);"""

def clean_note(note):
    if not isinstance(note,str) or len(note)>160 or any(ord(c)<32 or ord(c)==127 for c in note):abort(400,"Anmeldenotiz darf maximal 160 Zeichen enthalten.")
    return note.strip()

def signup_note(db,gid,eid,uid):
    row=db.execute("SELECT note FROM raid_signup_notes WHERE guild_id=? AND event_id=? AND user_id=?",(gid,eid,uid)).fetchone()
    return row[0] if row else ""


def load_event(db,gid,eid,uid,revision,manager=False):
    db.row_factory=sqlite3.Row
    site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
    obj=db.execute("SELECT * FROM guilds WHERE id=? AND approved=1",(gid,)).fetchone()
    if not site or site[0]!=gid or not obj:abort(404)
    if db.execute("SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='signups'",(gid,)).fetchone():abort(404)
    if not manager and not link_member(db,gid,uid):abort(403)
    row=db.execute("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(obj["realm"],obj["name"])).fetchone()
    data=json.loads(row[0]) if row else {"events":[]}
    event=next((e for e in data["events"] if e["id"]==eid and eid.startswith("web-") and e.get("source")=="web"),None)
    if not event or (not manager and db.execute("SELECT 1 FROM hidden_events WHERE guild_id=? AND event_id=?",(gid,eid)).fetchone()):abort(404)
    now=dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None)
    closes=dt.datetime.fromisoformat(event["startTime"])-dt.timedelta(minutes=event.get("signupDeadline",0))
    if not manager and now>=closes:abort(409,"Anmeldung geschlossen.")
    if str(event["revision"])!=str(revision):abort(409,"Termin geändert. Bitte erneut öffnen.")
    return obj,data,event

def roster_classes(db,gid):
    row=db.execute("SELECT payload FROM bnet_rosters WHERE guild_id=? AND enabled=1 AND fetched>?",(gid,int(time.time())-7*86400)).fetchone()
    return {p["name"].casefold():p.get("classToken","") for p in json.loads(row[0]) if p.get("name")} if row else {}

def choices(db,gid,uid):
    db.row_factory=sqlite3.Row
    roster=roster_classes(db,gid)
    result=[dict(r) for r in db.execute("""SELECT c.character_key,c.name,COALESCE(k.class_token,'') AS class_token,b.region,b.character_id,
        EXISTS(SELECT 1 FROM bnet_main m WHERE m.guild_id=c.guild_id AND m.user_id=c.user_id AND m.character_key=c.character_key) AS main
        FROM character_claims c
        LEFT JOIN bnet_claims b ON b.guild_id=c.guild_id AND b.character_key=c.character_key AND b.user_id=c.user_id
        LEFT JOIN bnet_character_classes k ON k.user_id=b.user_id AND k.region=b.region AND k.character_id=b.character_id
        WHERE c.guild_id=? AND c.user_id=? ORDER BY main DESC,c.name""",(gid,uid))]
    for person in result:
        token=roster.get(person["name"].casefold()) or person["class_token"]
        person["class_token"]=token if token in CLASSES else ""
        from bnet_auth import character_spec_preferences
        person.update(character_spec_preferences(db,uid,person.pop("region"),person.pop("character_id"),person["class_token"]))
    return result

def previous(db,gid,eid,uid):
    row=db.execute("SELECT * FROM event_signups WHERE guild_id=? AND event_id=? AND user_id=?",(gid,eid,uid)).fetchone()
    if not row:return None
    result=dict(row)
    result["spec"]=canonical_spec(result["spec"],result["role"])
    return result

def respond(db,gid,eid,uid,revision,key,role,status,limit=16*1024*1024,source="web",manager_actor=None,spec=None,note=None):
    if status not in STATUSES and not (manager_actor is not None and status=="3"):abort(400)
    obj,data,event=load_event(db,gid,eid,uid,revision,manager=manager_actor is not None)
    if manager_actor is not None and not previous(db,gid,eid,uid):abort(404)
    identity=(gid,eid,uid)
    if status=="remove":
        db.execute("DELETE FROM event_signups WHERE guild_id=? AND event_id=? AND user_id=?",identity)
    else:
        if role is not None and role not in VALID_ROLES:abort(400)
        claim=db.execute("SELECT name FROM character_claims WHERE guild_id=? AND user_id=? AND character_key=?",(gid,uid,key)).fetchone()
        if not claim:abort(403)
        old=previous(db,gid,eid,uid)
        person=next((p for p in choices(db,gid,uid) if p["character_key"]==key),None)
        token=person["class_token"] if person else ""
        same=old and old["character_key"]==key
        if spec is None or (not spec and int(status) not in ATTENDING and same and role is None):
            spec=old["spec"] if same and (role is None or old["role"]==role) else ""
            if not spec and person and manager_actor is None:
                for preferred in (person["main_spec"],person["off_spec"]):
                    if preferred and (role is None or SELECTABLE_SPECS[preferred]["roles"]==role):
                        spec=preferred
                        break
            if not spec and role in ROLES and token:
                matches=spec_options(token,role)
                if len(matches)==1:spec=matches[0][0]
        if spec:
            spec=canonical_spec(spec,role)
            selected=SELECTABLE_SPECS.get(spec)
            if not selected or selected["class_token"]!=token or (role is not None and role!=selected["roles"]):
                abort(400,"Spezialisierung passt nicht zur Klasse oder Rolle.")
            role=selected["roles"]
        elif int(status) in ATTENDING and manager_actor is None and (token or role is None):
            abort(409,"Bitte zuerst einen Specc auswählen. Nutze den Specc-Button oder Guildwatch.")
        else:
            # Existing legacy replies and non-attendance can be preserved without guessing a spec.
            role=role or (old["role"] if same else "D")
        maximum=event.get("capacity",0)
        if int(status) in ATTENDING:
            occupied=db.execute("SELECT count(*) FROM event_signups WHERE guild_id=? AND event_id=? AND user_id<>? AND character_key<>? AND status IN (1,3,6,9)",(*identity,key)).fetchone()[0]
            role_max=event.get("roleLimits",{}).get(role,0)
            role_used=db.execute("SELECT count(*) FROM event_signups WHERE guild_id=? AND event_id=? AND user_id<>? AND character_key<>? AND role=? AND status IN (1,3,6,9)",(*identity,key,role)).fetchone()[0]
            dps_max=event.get("roleLimits",{}).get("D",0) if role in ("D","M","R") else 0
            dps_used=db.execute("SELECT count(*) FROM event_signups WHERE guild_id=? AND event_id=? AND user_id<>? AND character_key<>? AND role IN ('D','M','R') AND status IN (1,3,6,9)",(*identity,key)).fetchone()[0]
            if (maximum and occupied>=maximum) or (role_max and role_used>=role_max) or (dps_max and dps_used>=dps_max):status="5"
        if db.execute("SELECT 1 FROM event_signups WHERE guild_id=? AND event_id=? AND character_key=? AND user_id<>?",(gid,eid,key,uid)).fetchone():abort(409,"Charakter bereits angemeldet.")
        db.execute("""INSERT INTO event_signups(guild_id,event_id,user_id,character_key,name,role,status,spec) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(guild_id,event_id,user_id)
            DO UPDATE SET character_key=excluded.character_key,name=excluded.name,role=excluded.role,status=excluded.status,spec=excluded.spec""",
            (*identity,key,claim["name"],role,int(status),spec))
    # Notes belong to the responding account, never the public snapshot.
    # Preserve a note on spec-only/manager edits, but clear when status no longer allows it.
    if status=="remove" or int(status) not in NOTE_STATUSES:
        db.execute("DELETE FROM raid_signup_notes WHERE guild_id=? AND event_id=? AND user_id=?",identity)
    elif note is not None and manager_actor is None:
        value=clean_note(note)
        if value:
            db.execute("INSERT INTO raid_signup_notes VALUES (?,?,?,?) ON CONFLICT(guild_id,event_id,user_id) DO UPDATE SET note=excluded.note",(*identity,value))
        else:
            db.execute("DELETE FROM raid_signup_notes WHERE guild_id=? AND event_id=? AND user_id=?",identity)
    roster=roster_classes(db,gid)
    event["participants"]=[dict(r) for r in db.execute("""SELECT s.name,s.role,s.status,s.spec,COALESCE(k.class_token,'') AS account_class FROM event_signups s LEFT JOIN bnet_claims b ON b.guild_id=s.guild_id AND b.character_key=s.character_key AND b.user_id=s.user_id LEFT JOIN bnet_character_classes k ON k.user_id=b.user_id AND k.region=b.region AND k.character_id=b.character_id WHERE s.guild_id=? AND s.event_id=? ORDER BY s.name""",(gid,eid))]
    for person in event["participants"]:
        account_class=person.pop("account_class")
        token=roster.get(person["name"].casefold()) or account_class
        if token in CLASSES:person["class"]=token
        person["spec"]=canonical_spec(person["spec"],person["role"])
        if not person["spec"]:person.pop("spec",None)
    data["exportedAt"]=int(time.time())
    db.execute("UPDATE snapshots SET exported=?,payload=? WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(data["exportedAt"],json.dumps(data,ensure_ascii=False),obj["realm"],obj["name"]))
    quota(db,gid,limit)
    audit(db,manager_actor if manager_actor is not None else uid,"event.roster.adjust" if manager_actor is not None else "event.respond.discord" if source=="discord" else "event.respond",gid)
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
        old=previous(db,gid,eid,uid)
        if old:old["note"]=signup_note(db,gid,eid,uid)
        return gid,revision,choices(db,gid,uid),old

def discord_respond(connect,server,channel,message,discord_id,status,role=None,key=None,revision=None,limit=16*1024*1024,class_token=None,spec=None,note=None):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        gid,eid,uid,rev=discord_context(db,server,channel,message,discord_id,revision)
        old=previous(db,gid,eid,uid)
        if status!="remove":
            people=choices(db,gid,uid)
            if class_token is not None:
                if class_token not in CLASSES:abort(400)
                people=[p for p in people if p["class_token"]==class_token]
                if not people:abort(403,"Kein bestätigter Gildencharakter dieser Klasse.")
            available={p["character_key"]:p for p in people}
            if key is not None and key not in available:abort(403,"Charakter nicht verfügbar.")
            if key is None:
                key=old["character_key"] if old and old["character_key"] in available else next((p["character_key"] for p in people if p["main"]),None)
                if key is None and len(people)==1:key=people[0]["character_key"]
                if key is None:abort(409,"Wähle zuerst deinen Charakter über den Specc-Button oder auf der Website.")
            # No default DPS: the shared service derives the role from the chosen spec.
        return respond(db,gid,eid,uid,rev,key,role,status,limit,source="discord",spec=spec,note=note)
