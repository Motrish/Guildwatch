import rank_permissions
from raid_board_updates import notify as notify_board
"""Transactional shared signup service for web and Discord."""
import datetime as dt
import json
from database import named_rows, raid_write_lock, begin_raid_write, snapshot_payload, update_snapshot
import time
import unicodedata
import hashlib
import secrets
from zoneinfo import ZoneInfo
from flask import abort
from discord_support import link_member, discord_event_user, link_guild, snowflake
from security import audit, quota
from characters import CLASSES, SPECS, SELECTABLE_SPECS, canonical_spec, spec_options

STATUSES=("6","8","2","5","9","remove")
ROLES=("T","M","R","H")
VALID_ROLES=ROLES+("D",)
ATTENDING=(1,3,6,9)
NOTE_STATUSES=(8,9)

def clean_note(note):
    if not isinstance(note,str) or len(note)>160 or any(not c.isprintable() for c in note):
        abort(400,"Anmeldenotiz darf maximal 160 Zeichen enthalten.")
    return note.strip()

def signup_note(db,gid,eid,uid):
    row=db.execute("SELECT note FROM raid_signup_notes WHERE guild_id=%s AND event_id=%s AND user_id=%s",(gid,eid,uid)).fetchone()
    return row[0] if row else ""

def guest_plan_key(gid,eid,server,discord_id):
    return "guest-"+hashlib.sha256(json.dumps([gid,eid,server,discord_id]).encode()).hexdigest()

def dialog_context_hash(server,channel,message,discord_id,uid,revision):
    return hashlib.sha256(json.dumps([server,channel,message,discord_id,uid,revision]).encode()).hexdigest()

def issue_dialog(db,gid,eid,server,channel,message,discord_id,uid,revision):
    raid_write_lock(db)
    now=int(time.time())
    db.execute("DELETE FROM raid_dialog_tickets WHERE expires<=%s",(now,))
    context=dialog_context_hash(server,channel,message,discord_id,uid,revision)
    # Only the newest dialog for the same actor and event can submit.
    db.execute("DELETE FROM raid_dialog_tickets WHERE guild_id=%s AND event_id=%s AND context_hash=%s",(gid,eid,context))
    if db.execute("SELECT count(*) FROM raid_dialog_tickets WHERE guild_id=%s",(gid,)).fetchone()[0]>=2000:abort(429)
    token=secrets.token_urlsafe(32)
    db.execute("INSERT INTO raid_dialog_tickets VALUES (%s,%s,%s,%s,%s)",(hashlib.sha256(token.encode()).hexdigest(),gid,eid,context,now+180))
    return token

def consume_dialog(db,gid,eid,server,channel,message,discord_id,uid,revision,ticket):
    if not isinstance(ticket,str) or len(ticket)!=43:abort(409,"Anmeldung wurde geändert. Bitte erneut öffnen.")
    context=dialog_context_hash(server,channel,message,discord_id,uid,revision)
    result=db.execute("DELETE FROM raid_dialog_tickets WHERE token_hash=%s AND guild_id=%s AND event_id=%s AND context_hash=%s AND expires>%s",(hashlib.sha256(ticket.encode()).hexdigest(),gid,eid,context,int(time.time())))
    if result.rowcount!=1:abort(409,"Anmeldung wurde geändert. Bitte erneut öffnen.")

def guest_name(value,maximum=80):
    if not isinstance(value,str):abort(400)
    value=unicodedata.normalize("NFC",value).strip()
    if not 1<=len(value)<=maximum or any(not c.isprintable() for c in value):abort(400)
    return value

def limit_status(db,gid,eid,event,role,status,uid=None,guest=None):
    if int(status) not in ATTENDING:return status
    registered=db.execute("SELECT user_id,role,status FROM event_signups WHERE guild_id=%s AND event_id=%s",(gid,eid))
    roles=[r[1] for r in registered if r[0]!=uid and r[2] in ATTENDING]
    guests=db.execute("SELECT server_id,discord_id,role,status FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s",(gid,eid))
    roles.extend(r[2] for r in guests if (r[0],r[1])!=guest and r[3] in ATTENDING)
    limits=event.get("roleLimits",{})
    if (event.get("capacity",0) and len(roles)>=event["capacity"]) or (limits.get(role,0) and roles.count(role)>=limits[role]) or (role in ("D","M","R") and limits.get("D",0) and sum(r in ("D","M","R") for r in roles)>=limits["D"]):return "5"
    return status


def load_event(db,gid,eid,uid,revision,manager=False,guest=False):
    named_rows(db)
    site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
    obj=db.execute("SELECT * FROM guilds WHERE id=%s AND approved=1",(gid,)).fetchone()
    if not site or site[0]!=gid or not obj:abort(404)
    if db.execute("SELECT 1 FROM disabled_modules WHERE guild_id=%s AND module='signups'",(gid,)).fetchone():abort(404)
    if not manager and not guest and not link_member(db,gid,uid):abort(403)
    if not manager and (rank_permissions.allows(db,gid,uid,"events_read") is False or rank_permissions.allows(db,gid,uid,"events_signup",2) is False):abort(403)
    row=snapshot_payload(db,obj["realm"],obj["name"])
    data=json.loads(row[0]) if row else {"events":[]}
    event=next((e for e in data["events"] if e["id"]==eid and eid.startswith("web-") and e.get("source")=="web"),None)
    if not event or (not manager and db.execute("SELECT 1 FROM hidden_events WHERE guild_id=%s AND event_id=%s",(gid,eid)).fetchone()):abort(404)
    now=dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None)
    closes=dt.datetime.fromisoformat(event["startTime"])-dt.timedelta(minutes=event.get("signupDeadline",0))
    if not manager and now>=closes:abort(409,"Anmeldung geschlossen.")
    if str(event["revision"])!=str(revision):abort(409,"Termin geändert. Bitte erneut öffnen.")
    return obj,data,event

def roster_classes(db,gid):
    row=db.execute("SELECT payload FROM bnet_rosters WHERE guild_id=%s AND enabled=1 AND fetched>%s",(gid,int(time.time())-7*86400)).fetchone()
    try:
        people=json.loads(row[0]) if row else []
    except (ValueError,TypeError):
        return {}
    if not isinstance(people,list):return {}
    return {p["name"].casefold():p.get("classToken","") for p in people
            if isinstance(p,dict) and isinstance(p.get("name"),str) and p["name"]
            and isinstance(p.get("classToken",""),str)}

def choices(db,gid,uid):
    named_rows(db)
    roster=roster_classes(db,gid)
    result=[dict(r) for r in db.execute("""SELECT c.character_key,c.name,COALESCE(k.class_token,'') AS class_token,b.region,b.character_id,
        EXISTS(SELECT 1 FROM bnet_main m WHERE m.guild_id=c.guild_id AND m.user_id=c.user_id AND m.character_key=c.character_key) AS main
        FROM character_claims c
        LEFT JOIN bnet_claims b ON b.guild_id=c.guild_id AND b.character_key=c.character_key AND b.user_id=c.user_id
        LEFT JOIN bnet_character_classes k ON k.user_id=b.user_id AND k.region=b.region AND k.character_id=b.character_id
        WHERE c.guild_id=%s AND c.user_id=%s ORDER BY main DESC,c.name""",(gid,uid))]
    for person in result:
        token=roster.get(person["name"].casefold()) or person["class_token"]
        person["class_token"]=token if token in CLASSES else ""
        from bnet_auth import character_spec_preferences
        person.update(character_spec_preferences(db,uid,person.pop("region"),person.pop("character_id"),person["class_token"]))
    return result

def previous(db,gid,eid,uid):
    row=db.execute("SELECT * FROM event_signups WHERE guild_id=%s AND event_id=%s AND user_id=%s",(gid,eid,uid)).fetchone()
    if not row:return None
    result=dict(row)
    result["spec"]=canonical_spec(result["spec"],result["role"])
    return result

def change_spec(db,gid,eid,uid,revision,key,spec,expected_spec,expected_status,limit=16*1024*1024):
    raid_write_lock(db)
    load_event(db,gid,eid,uid,revision)
    old=previous(db,gid,eid,uid)
    if not old or old["character_key"]!=key or old["spec"]!=expected_spec or str(old["status"])!=expected_status:
        abort(409,"Anmeldung wurde geändert. Bitte erneut öffnen.")
    if not spec or spec not in SELECTABLE_SPECS:abort(400)
    return respond(db,gid,eid,uid,revision,key,None,str(old["status"]),limit,spec=spec,preserve_status=True)

def respond(db,gid,eid,uid,revision,key,role,status,limit=16*1024*1024,source="web",manager_actor=None,spec=None,preserve_status=False,note=None):
    raid_write_lock(db)
    if status not in STATUSES and not (manager_actor is not None and status=="3") and not (preserve_status and status in ("1","3")):abort(400)
    obj,data,event=load_event(db,gid,eid,uid,revision,manager=manager_actor is not None)
    before=(previous(db,gid,eid,uid),signup_note(db,gid,eid,uid))
    if manager_actor is not None and not before[0]:abort(404)
    identity=(gid,eid,uid)
    if status=="remove":
        db.execute("DELETE FROM event_signups WHERE guild_id=%s AND event_id=%s AND user_id=%s",identity)
    else:
        if role is not None and role not in VALID_ROLES:abort(400)
        claim=db.execute("SELECT name FROM character_claims WHERE guild_id=%s AND user_id=%s AND character_key=%s",(gid,uid,key)).fetchone()
        if not claim:abort(403)
        if manager_actor is None and rank_permissions.revision(db,gid) and not rank_permissions.verified_character(db,gid,uid,key):abort(403)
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
        if db.execute("SELECT 1 FROM event_signups WHERE guild_id=%s AND event_id=%s AND character_key=%s AND user_id<>%s",(gid,eid,key,uid)).fetchone():abort(409,"Charakter bereits angemeldet.")
        if db.execute("SELECT 1 FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND character_key=%s",(gid,eid,key)).fetchone():
            if not db.execute("SELECT 1 FROM bnet_claims WHERE guild_id=%s AND character_key=%s AND user_id=%s",(gid,key,uid)).fetchone():
                abort(409,"Charakter bereits als Gast angemeldet. Gastantwort zuerst zurückziehen.")
            # A proven character owner takes precedence over an unverified reservation.
            # Cascading FK removes only the displaced guest's positions.
            db.execute("DELETE FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND character_key=%s",(gid,eid,key))
            audit(db,uid,"event.guest.superseded",gid)
        resolved=limit_status(db,gid,eid,event,role,status,uid=uid)
        if preserve_status and resolved!=status:abort(409,"Rollen- oder Teilnehmerlimit erreicht. Bisherige Anmeldung bleibt erhalten.")
        status=resolved
        db.execute("""INSERT INTO event_signups(guild_id,event_id,user_id,character_key,name,role,status,spec) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(guild_id,event_id,user_id)
            DO UPDATE SET character_key=excluded.character_key,name=excluded.name,role=excluded.role,status=excluded.status,spec=excluded.spec""",
            (*identity,key,claim["name"],role,int(status),spec))
    # A note belongs to its author, not the manager or the shared snapshot.
    if status=="remove" or int(status) not in NOTE_STATUSES:
        db.execute("DELETE FROM raid_signup_notes WHERE guild_id=%s AND event_id=%s AND user_id=%s",identity)
    elif note is not None and manager_actor is None and not preserve_status:
        value=clean_note(note)
        if value:
            db.execute("INSERT INTO raid_signup_notes VALUES (%s,%s,%s,%s) ON CONFLICT(guild_id,event_id,user_id) DO UPDATE SET note=excluded.note",(*identity,value))
        else:
            db.execute("DELETE FROM raid_signup_notes WHERE guild_id=%s AND event_id=%s AND user_id=%s",identity)
    participants_changed=refresh_participants(db,obj,data,event,limit)
    if participants_changed or before!=(previous(db,gid,eid,uid),signup_note(db,gid,eid,uid)):
        notify_board(db,gid,eid)
    audit(db,manager_actor if manager_actor is not None else uid,"event.roster.adjust" if manager_actor is not None else "event.respond.discord" if source=="discord" else "event.respond",gid)
    return status

def refresh_participants(db,obj,data,event,limit):
    gid,eid=obj["id"],event["id"]
    old_participants=event.get("participants",[])
    db.execute("DELETE FROM raid_dialog_tickets WHERE guild_id=%s AND event_id=%s",(gid,eid))
    roster=roster_classes(db,gid)
    event["participants"]=[dict(r) for r in db.execute("""SELECT s.name,s.role,s.status,s.spec,COALESCE(k.class_token,'') AS account_class FROM event_signups s LEFT JOIN bnet_claims b ON b.guild_id=s.guild_id AND b.character_key=s.character_key AND b.user_id=s.user_id LEFT JOIN bnet_character_classes k ON k.user_id=b.user_id AND k.region=b.region AND k.character_id=b.character_id WHERE s.guild_id=%s AND s.event_id=%s ORDER BY s.name""",(gid,eid))]
    for person in event["participants"]:
        account_class=person.pop("account_class")
        token=roster.get(person["name"].casefold()) or account_class
        if token in CLASSES:person["class"]=token
        person["spec"]=canonical_spec(person["spec"],person["role"])
        if not person["spec"]:person.pop("spec",None)
    # Only the unverified marker is stored in the shared snapshot, not Discord IDs or usernames.
    event["participants"].extend(dict(name=r[0],role=r[1],status=r[2],spec=r[3],**{"class":r[4]},guest=True)
        for r in db.execute("SELECT name,role,status,spec,class_token FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s ORDER BY name",(gid,eid)))
    data["exportedAt"]=int(time.time())
    update_snapshot(db,data["exportedAt"],json.dumps(data,ensure_ascii=False),obj["realm"],obj["name"])
    quota(db,gid,limit)
    return old_participants!=event["participants"]

def discord_context(db,server,channel,message,discord_id,expected_revision=None,allow_guest=False):
    named_rows(db)
    post=db.execute("""SELECT p.* FROM discord_raid_posts p JOIN discord_config d ON d.guild_id=p.guild_id
        WHERE p.server_id=%s AND p.channel_id=%s AND p.message_id=%s AND d.server_id=p.server_id AND d.raid_channel=p.channel_id AND d.enabled=1""",(server,channel,message)).fetchone()
    if not post or not snowflake(discord_id,False) or link_guild(db,server)!=post["guild_id"]:abort(404)
    uid=discord_event_user(db,server,discord_id,post["guild_id"])
    if uid is None and (not allow_guest or db.execute("SELECT 1 FROM discord_account_links WHERE discord_id=%s",(discord_id,)).fetchone()):
        abort(403,"Verbinde dein Discord-Konto in Guildwatch und prüfe deinen Gildenzugang.")
    revision,sep,_=post["fingerprint"].partition(":")
    if not sep or not revision.isdecimal() or (expected_revision is not None and str(expected_revision)!=revision):abort(409,"Terminansicht wird aktualisiert.")
    load_event(db,post["guild_id"],post["event_id"],uid,revision,guest=uid is None)
    return post["guild_id"],post["event_id"],uid,revision

def discord_choices(connect,server,channel,message,discord_id,with_ticket=False):
    with connect() as db:
        if with_ticket:begin_raid_write(db)
        gid,eid,uid,revision=discord_context(db,server,channel,message,discord_id)
        old=previous(db,gid,eid,uid)
        if old:old["note"]=signup_note(db,gid,eid,uid)
        result=(gid,revision,choices(db,gid,uid),old)
        return (*result,issue_dialog(db,gid,eid,server,channel,message,discord_id,uid,revision)) if with_ticket else result

def discord_respond(connect,server,channel,message,discord_id,status,role=None,key=None,revision=None,limit=16*1024*1024,class_token=None,spec=None,ticket=None,note=None):
    with connect() as db:
        begin_raid_write(db)
        gid,eid,uid,rev=discord_context(db,server,channel,message,discord_id,revision)
        if ticket is not None:consume_dialog(db,gid,eid,server,channel,message,discord_id,uid,rev,ticket)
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

def private_discord_context(db,server,discord_id,gid,eid,revision):
    """Authorize a private dialog independently of any shared Discord post."""
    if not snowflake(discord_id,False) or link_guild(db,server)!=gid:abort(404)
    policy_revision=rank_permissions.revision(db,gid)
    uid=discord_event_user(db,server,discord_id,gid)
    if not policy_revision or uid is None:abort(403)
    if (rank_permissions.allows(db,gid,uid,"events_read") is not True
            or rank_permissions.allows(db,gid,uid,"events_signup",2) is not True
            or not rank_permissions.verified_candidates(db,gid,uid)):abort(403)
    load_event(db,gid,eid,uid,revision)
    return uid,policy_revision


def private_discord_choices(connect,server,discord_id,gid,eid,revision):
    with connect() as db:
        begin_raid_write(db)
        uid,policy_revision=private_discord_context(db,server,discord_id,gid,eid,revision)
        people=[p for p in choices(db,gid,uid)
                if rank_permissions.verified_character(db,gid,uid,p["character_key"])]
        if not people:abort(403)
        # Separate ticket namespace from public message interactions. Bind to
        # policy revision as well as actor, server, guild, event and event rev.
        ticket=issue_dialog(db,gid,eid,server,"private:"+str(policy_revision),"private",discord_id,uid,revision)
        old=previous(db,gid,eid,uid)
        if old:old["note"]=signup_note(db,gid,eid,uid)
        return people,old,ticket


def private_discord_respond(connect,server,discord_id,gid,eid,status,role=None,key=None,
                            revision=None,limit=16*1024*1024,spec=None,ticket=None,note=None):
    with connect() as db:
        begin_raid_write(db)
        uid,policy_revision=private_discord_context(db,server,discord_id,gid,eid,revision)
        consume_dialog(db,gid,eid,server,"private:"+str(policy_revision),"private",discord_id,uid,revision,ticket)
        if status!="remove" and not rank_permissions.verified_character(db,gid,uid,key):abort(403)
        return respond(db,gid,eid,uid,revision,key,role,status,limit,source="discord",spec=spec,note=note)


def guest_context(connect,server,channel,message,discord_id,with_ticket=False):
    """Read-only modal preparation; authenticated interaction identity, not user input."""
    with connect() as db:
        if with_ticket:begin_raid_write(db)
        gid,eid,uid,revision=discord_context(db,server,channel,message,discord_id,allow_guest=True)
        if uid is not None:return None
        row=db.execute("SELECT name,spec FROM discord_raid_guests WHERE guild_id=%s AND server_id=%s AND discord_id=%s",(gid,server,discord_id)).fetchone()
        answer=db.execute("SELECT name,spec,status FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND server_id=%s AND discord_id=%s",(gid,eid,server,discord_id)).fetchone()
        return dict(revision=revision,name=answer[0] if answer else row[0] if row else "",spec=answer[1] if answer else row[1] if row else "",status=str(answer[2]) if answer else None,
                    ticket=issue_dialog(db,gid,eid,server,channel,message,discord_id,None,revision) if with_ticket else None)

def guest_respond(connect,server,channel,message,discord_id,status,revision=None,name=None,spec=None,display_name=None,limit=16*1024*1024,ticket=None):
    """Guest-only mutation. Recheck bound post, actor, deadlines, ownership and capacity in one transaction."""
    if status not in STATUSES:abort(400)
    with connect() as db:
        begin_raid_write(db)
        gid,eid,uid,rev=discord_context(db,server,channel,message,discord_id,revision,allow_guest=True)
        if uid is not None:abort(409,"Nutze deine verifizierte Anmeldung.")
        if ticket is not None:consume_dialog(db,gid,eid,server,channel,message,discord_id,None,rev,ticket)
        obj,data,event=load_event(db,gid,eid,None,rev,guest=True)
        identity=(gid,server,discord_id)
        def event_reply():
            row=db.execute("SELECT * FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND server_id=%s AND discord_id=%s",(gid,eid,server,discord_id)).fetchone()
            return tuple(row) if row else None
        before=event_reply()
        if status=="remove":
            db.execute("DELETE FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND server_id=%s AND discord_id=%s",(gid,eid,server,discord_id))
        else:
            old=db.execute("SELECT * FROM discord_raid_guests WHERE guild_id=%s AND server_id=%s AND discord_id=%s",identity).fetchone()
            name=guest_name(name if name is not None else old["name"] if old else "",24)
            if not all(c.isalpha() for c in name):abort(400,"Ungültiger Charaktername.")
            key=name.casefold()
            spec=spec if spec is not None else old["spec"] if old else ""
            selected=SELECTABLE_SPECS.get(spec)
            if not selected:abort(400,"Bitte zuerst einen Specc auswählen.")
            role,token=selected["roles"],selected["class_token"]
            roster=roster_classes(db,gid)
            if key in roster and roster[key] and roster[key]!=token:abort(400,"Spezialisierung passt nicht zur Klasse oder Rolle.")
            # Guests cannot replace a claimed character, even before a verified signup.
            if db.execute("SELECT 1 FROM character_claims WHERE guild_id=%s AND character_key=%s",(gid,key)).fetchone():abort(409,"Charakter ist bereits verifiziert.")
            if db.execute("SELECT 1 FROM event_signups WHERE guild_id=%s AND event_id=%s AND character_key=%s",(gid,eid,key)).fetchone():abort(409,"Charakter bereits angemeldet.")
            if db.execute("SELECT 1 FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND character_key=%s AND NOT (server_id=%s AND discord_id=%s)",(gid,eid,key,server,discord_id)).fetchone():abort(409,"Charakter bereits angemeldet.")
            display=guest_name("".join(c for c in str(display_name)[:80] if c.isprintable()).strip() or "Discord" if display_name is not None else old["display_name"] if old else "Discord",80)
            if not old and db.execute("SELECT count(*) FROM discord_raid_guests WHERE guild_id=%s",(gid,)).fetchone()[0]>=2000:abort(429)
            if not db.execute("SELECT 1 FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND server_id=%s AND discord_id=%s",(gid,eid,server,discord_id)).fetchone() and db.execute("SELECT count(*) FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s",(gid,eid)).fetchone()[0]>=200:abort(429)
            status=limit_status(db,gid,eid,event,role,status,guest=(server,discord_id))
            db.execute("""INSERT INTO discord_raid_guests VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(guild_id,server_id,discord_id) DO UPDATE SET character_key=excluded.character_key,name=excluded.name,class_token=excluded.class_token,spec=excluded.spec,display_name=excluded.display_name,updated=excluded.updated""",(*identity,key,name,token,spec,display,int(time.time())))
            db.execute("""INSERT INTO discord_guest_signups VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(guild_id,event_id,server_id,discord_id) DO UPDATE SET character_key=excluded.character_key,name=excluded.name,class_token=excluded.class_token,spec=excluded.spec,role=excluded.role,status=excluded.status,display_name=excluded.display_name""",(gid,eid,server,discord_id,key,name,token,spec,role,int(status),display))
        participants_changed=refresh_participants(db,obj,data,event,limit)
        if participants_changed or before!=event_reply():notify_board(db,gid,eid)
        audit(db,None,"event.respond.discord.guest",gid)
        return status

def guest_export(db,discord_id,server=None):
    """Only call with authenticated Discord interaction ID or verified account link."""
    named_rows(db)
    condition="discord_id=%s" + (" AND server_id=%s" if server else "")
    args=(discord_id,server) if server else (discord_id,)
    return {"defaults":[dict(r) for r in db.execute("SELECT guild_id,server_id,name,class_token,spec,display_name,updated FROM discord_raid_guests WHERE "+condition,args)],
            "signups":[dict(r) for r in db.execute("SELECT guild_id,event_id,server_id,name,class_token,spec,role,status,display_name FROM discord_guest_signups WHERE "+condition,args)],
            "positions":[dict(r) for r in db.execute("SELECT guild_id,event_id,server_id,stage,position,spec,role FROM raid_guest_plan_positions WHERE "+condition,args)]}

def guest_cleanup(db,discord_id,server=None,uid=None,limit=16*1024*1024):
    """Caller owns write transaction. On linking, adopt only matching proven characters
    without an existing account response. Withdraw unmatched/conflicting guest replies.
    Never overwrite a verified response, infer ownership from a name, or transfer a plan.
    """
    raid_write_lock(db)
    named_rows(db)
    condition="discord_id=%s" + (" AND server_id=%s" if server else "")
    args=(discord_id,server) if server else (discord_id,)
    db.execute("DELETE FROM raid_dialog_tickets")
    replies=db.execute("SELECT * FROM discord_guest_signups WHERE "+condition,args).fetchall()
    adopted=0;withdrawn=0
    affected={}
    for s in replies:
        gid,eid=s["guild_id"],s["event_id"]
        obj=db.execute("SELECT * FROM guilds WHERE id=%s",(gid,)).fetchone()
        if not obj:continue
        if gid not in affected:
            row=snapshot_payload(db,obj["realm"],obj["name"])
            affected[gid]=(obj,json.loads(row[0]) if row else {"events":[]},set())
        data=affected[gid][1]
        event=next((e for e in data["events"] if e["id"]==eid and e.get("source")=="web"),None)
        db.execute("DELETE FROM discord_guest_signups WHERE guild_id=%s AND event_id=%s AND server_id=%s AND discord_id=%s",(gid,eid,s["server_id"],discord_id))
        affected[gid][2].add(eid)
        proof=db.execute("""SELECT c.name FROM character_claims c JOIN bnet_claims b USING(guild_id,user_id,character_key)
            WHERE c.guild_id=%s AND c.user_id=%s AND c.character_key=%s""",(gid,uid,s["character_key"])).fetchone() if uid is not None else None
        existing=db.execute("SELECT 1 FROM event_signups WHERE guild_id=%s AND event_id=%s AND (user_id=%s OR character_key=%s)",(gid,eid,uid,s["character_key"])).fetchone()
        # Guest adoption is a signup mutation too: legacy reservations cannot
        # bypass active rank read/write gates or current character proof.
        permitted=bool(proof and (not rank_permissions.revision(db,gid) or (
            rank_permissions.allows(db,gid,uid,"events_read") is True
            and rank_permissions.allows(db,gid,uid,"events_signup",2) is True
            and rank_permissions.verified_character(db,gid,uid,s["character_key"]))))
        person=next((p for p in choices(db,gid,uid) if p["character_key"]==s["character_key"]),None) if permitted else None
        selected=SELECTABLE_SPECS.get(s["spec"])
        if (event and proof and person and selected and selected["class_token"]==person["class_token"] and selected["roles"]==s["role"]
                and not existing and link_member(db,gid,uid) and link_guild(db,s["server_id"])==gid
                and not db.execute("SELECT 1 FROM disabled_modules WHERE guild_id=%s AND module='signups'",(gid,)).fetchone()
                and not db.execute("SELECT 1 FROM hidden_events WHERE guild_id=%s AND event_id=%s",(gid,eid)).fetchone()
                and dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None)<dt.datetime.fromisoformat(event["startTime"])-dt.timedelta(minutes=event.get("signupDeadline",0))):
            status=limit_status(db,gid,eid,event,s["role"],str(s["status"]),uid=uid)
            db.execute("INSERT INTO event_signups VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",(gid,eid,uid,s["character_key"],proof[0],s["role"],int(status),s["spec"]))
            adopted+=1
        else:withdrawn+=1
    db.execute("DELETE FROM discord_raid_guests WHERE "+condition,args)
    for obj,data,ids in affected.values():
        for event in data["events"]:
            if event["id"] in ids and event.get("source")=="web":
                refresh_participants(db,obj,data,event,limit)
                notify_board(db,obj["id"],event["id"])
    return dict(adopted=adopted,withdrawn=withdrawn)
