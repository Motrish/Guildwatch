"""Separate draft/published raid plan; never mutate event_signups."""
import hashlib
from raid_signup import guest_plan_key
import json
import sqlite3
from database import execute_portable, named_rows, raid_write_lock, begin_raid_write, snapshot_payload, update_snapshot
import time
from flask import abort, g, redirect, render_template, request, url_for
from characters import SELECTABLE_SPECS, canonical_spec
from raid_signup import ATTENDING, VALID_ROLES, choices

SCHEMA="""
CREATE TABLE IF NOT EXISTS raid_plans (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 event_id TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
 draft_source TEXT NOT NULL DEFAULT '', published_source TEXT NOT NULL DEFAULT '',
 published_at INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(guild_id,event_id)
);
CREATE TABLE IF NOT EXISTS raid_plan_positions (
 guild_id TEXT NOT NULL,event_id TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('draft','published')),
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 40),
 spec TEXT NOT NULL,role TEXT NOT NULL,
 PRIMARY KEY(guild_id,event_id,stage,user_id),
 FOREIGN KEY(guild_id,event_id) REFERENCES raid_plans(guild_id,event_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS raid_guest_plan_positions (
 guild_id TEXT NOT NULL,event_id TEXT NOT NULL,stage TEXT NOT NULL CHECK(stage IN ('draft','published')),
 server_id TEXT NOT NULL,discord_id TEXT NOT NULL,position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 40),
 spec TEXT NOT NULL,role TEXT NOT NULL,
 PRIMARY KEY(guild_id,event_id,stage,server_id,discord_id),
 FOREIGN KEY(guild_id,event_id) REFERENCES raid_plans(guild_id,event_id) ON DELETE CASCADE,
 FOREIGN KEY(guild_id,event_id,server_id,discord_id) REFERENCES discord_guest_signups(guild_id,event_id,server_id,discord_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS raid_guest_plan_slot ON raid_guest_plan_positions(guild_id,event_id,stage,position) WHERE position>0;
CREATE UNIQUE INDEX IF NOT EXISTS raid_plan_slot ON raid_plan_positions(guild_id,event_id,stage,position) WHERE position>0;
"""
ELIGIBLE=(*ATTENDING,5)

def signups(db,gid,eid):
    named_rows(db)
    result=[dict(r) for r in execute_portable(db,"SELECT user_id,character_key,name,role,status,spec FROM event_signups WHERE guild_id=? AND event_id=? ORDER BY user_id",(gid,eid))]
    for row in execute_portable(db,"SELECT server_id,discord_id,character_key,name,role,status,spec,class_token FROM discord_guest_signups WHERE guild_id=? AND event_id=? ORDER BY server_id,discord_id",(gid,eid)):
        s=dict(row)
        s["user_id"]=guest_plan_key(gid,eid,s.pop("server_id"),s.pop("discord_id"))
        s["guest"]=True
        result.append(s)
    return result

def signature(event,answers):
    # Signup changes do not currently increment the event revision. Hash both.
    identity=[event["id"],event.get("revision",1),event.get("startTime"),event.get("capacity",0),event.get("roleLimits",{}),answers]
    return hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def head(db,gid,eid):
    named_rows(db)
    r=execute_portable(db,"SELECT * FROM raid_plans WHERE guild_id=? AND event_id=?",(gid,eid)).fetchone()
    return dict(r) if r else dict(revision=0,draft_source="",published_source="",published_at=0)

def positions(db,gid,eid,stage):
    result=[dict(r) for r in execute_portable(db,"SELECT user_id,position,spec,role FROM raid_plan_positions WHERE guild_id=? AND event_id=? AND stage=? ORDER BY position=0,position,user_id",(gid,eid,stage))]
    for row in execute_portable(db,"SELECT server_id,discord_id,position,spec,role FROM raid_guest_plan_positions WHERE guild_id=? AND event_id=? AND stage=?",(gid,eid,stage)):
        p=dict(row);p["user_id"]=guest_plan_key(gid,eid,p.pop("server_id"),p.pop("discord_id"));result.append(p)
    return sorted(result,key=lambda p:(p["position"]==0,p["position"],str(p["user_id"])))

def validate(db,gid,event,answers,form):
    plan=[]
    taken=set()
    counts={}
    for s in answers:
        uid=s["user_id"]
        raw=form.get("position_"+str(uid),"")
        if raw=="":continue
        if s["status"] not in ELIGIBLE:abort(400)
        if raw not in {str(i) for i in range(41)}:abort(400)
        pos=int(raw)
        if pos and pos in taken:abort(400,"Doppelter Aufstellungsplatz.")
        if pos:taken.add(pos)
        actual=canonical_spec(s["spec"],s["role"])
        spec=form.get("spec_"+str(uid),"") or actual
        role=s["role"]
        if spec!=actual:
            person=s if s.get("guest") else next((x for x in choices(db,gid,uid) if x["character_key"]==s["character_key"]),None)
            option=SELECTABLE_SPECS.get(spec)
            if not person or not option or option["class_token"]!=person["class_token"]:abort(400,"Spezialisierung passt nicht zur Klasse oder Rolle.")
            role=option["roles"]
        if role not in VALID_ROLES:abort(400)
        if pos:counts[role]=counts.get(role,0)+1
        plan.append(dict(user_id=uid,position=pos,spec=spec,role=role))
    # Reject foreign/stale participant IDs rather than silently ignoring them.
    known={str(s["user_id"]) for s in answers}
    if any(k.split("_",1)[1] not in known for k in form if k.startswith(("position_","spec_"))):abort(409)
    capacity=event.get("capacity",0) or 40
    limits=event.get("roleLimits",{})
    if len(taken)>min(40,capacity) or any(p>min(40,capacity) for p in taken):abort(400,"Aufstellung überschreitet das Teilnehmerlimit.")
    for role,count in counts.items():
        if limits.get(role,0) and count>limits[role]:abort(400,"Aufstellung überschreitet das Rollenlimit.")
    if limits.get("D",0) and sum(counts.get(r,0) for r in ("D","M","R"))>limits["D"]:abort(400,"Aufstellung überschreitet das Rollenlimit.")
    return plan

def save(db,gid,event,answers,form,action):
    raid_write_lock(db)
    if not isinstance(db, sqlite3.Connection):
        answers=signups(db,gid,event["id"])
    eid=event["id"];h=head(db,gid,eid);source=signature(event,answers)
    if form.get("revision")!=str(h["revision"]) or form.get("source")!=source:abort(409,"Anmeldung oder Aufstellung wurde geändert. Bitte erneut öffnen.")
    plan=validate(db,gid,event,answers,form) if action!="unpublish" else []
    if action=="publish" and form.get("confirm")!="1":abort(400)
    execute_portable(db,"INSERT INTO raid_plans(guild_id,event_id) VALUES (?,?) ON CONFLICT(guild_id,event_id) DO NOTHING",(gid,eid))
    if action=="unpublish":
        execute_portable(db,"DELETE FROM raid_plan_positions WHERE guild_id=? AND event_id=? AND stage='published'",(gid,eid))
        execute_portable(db,"DELETE FROM raid_guest_plan_positions WHERE guild_id=? AND event_id=? AND stage='published'",(gid,eid))
        execute_portable(db,"UPDATE raid_plans SET revision=revision+1,published_source='',published_at=0 WHERE guild_id=? AND event_id=?",(gid,eid))
        return
    stages=("draft","published") if action=="publish" else ("draft",)
    for stage in stages:
        execute_portable(db,"DELETE FROM raid_plan_positions WHERE guild_id=? AND event_id=? AND stage=?",(gid,eid,stage))
        execute_portable(db,"DELETE FROM raid_guest_plan_positions WHERE guild_id=? AND event_id=? AND stage=?",(gid,eid,stage))
        guests={guest_plan_key(gid,eid,r[0],r[1]):(r[0],r[1]) for r in execute_portable(db,"SELECT server_id,discord_id FROM discord_guest_signups WHERE guild_id=? AND event_id=?",(gid,eid))}
        for p in plan:
            if p["user_id"] in guests:
                execute_portable(db,"INSERT INTO raid_guest_plan_positions VALUES (?,?,?,?,?,?,?,?)",(gid,eid,stage,*guests[p["user_id"]],p["position"],p["spec"],p["role"]))
            else:
                execute_portable(db,"INSERT INTO raid_plan_positions VALUES (?,?,?,?,?,?,?)",(gid,eid,stage,p["user_id"],p["position"],p["spec"],p["role"]))
    execute_portable(db,"UPDATE raid_plans SET revision=revision+1,draft_source=? WHERE guild_id=? AND event_id=?",(source,gid,eid))
    if action=="publish":
        execute_portable(db,"UPDATE raid_plans SET published_source=?,published_at=? WHERE guild_id=? AND event_id=?",(source,int(time.time()),gid,eid))

def published(db,gid,event):
    """Return no plan if the underlying signup/metadata version changed."""
    h=head(db,gid,event["id"])
    if not h["published_source"]:return None
    answers=signups(db,gid,event["id"])
    if signature(event,answers)!=h["published_source"]:return None
    by_uid={s["user_id"]:s for s in answers}
    result=[]
    for p in positions(db,gid,event["id"],"published"):
        s=by_uid.get(p["user_id"])
        if not s or s["status"] not in ELIGIBLE:return None
        result.append(dict(name=s["name"],position=p["position"],role=p["role"],spec=p["spec"]))
    return result

def attach(db,gid,events):
    """Attach published plans to internal event objects only; callers filter visibility."""
    named_rows(db)
    if execute_portable(db,"SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='signups'",(gid,)).fetchone():return
    ids={r[0] for r in execute_portable(db,"SELECT event_id FROM raid_plans WHERE guild_id=? AND published_source<>''",(gid,))}
    for e in events:
        if e["id"] in ids and e.get("source")=="web":
            plan=published(db,gid,e)
            if plan is not None:e["publishedPlan"]=plan

def install(bp,connect,manage,write_owner,read_data,find_event):
    @bp.route("/guild/<gid>/events/plan",methods=["GET","POST"])
    @bp.route("/guild/events/plan",methods=["GET","POST"])
    def raid_plan_page(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        obj=manage(gid,"events")
        if g.site_id!=gid or not obj["approved"] or "signups" in g.disabled:abort(404)
        eid=request.args.get("id","") if request.method=="GET" else request.form.get("id","")
        with connect() as db:
            if request.method=="POST":
                action=request.form.get("action")
                if action not in ("save","publish","unpublish"):abort(400)
                raid_write_lock(db)
                obj=write_owner(db,gid,"event.plan."+action,permission="events")
                if not obj["approved"] or execute_portable(db,"SELECT 1 FROM disabled_modules WHERE guild_id=? AND module='signups'",(gid,)).fetchone():abort(404)
            elif isinstance(db, sqlite3.Connection):execute_portable(db,"BEGIN")
            event=find_event(read_data(db,obj),eid)
            if not event:abort(404)
            answers=signups(db,gid,eid)
            h=head(db,gid,eid)
            source=signature(event,answers)
            if request.method=="POST":
                save(db,gid,event,answers,request.form,action)
                return redirect(url_for("portal.raid_plan_page",gid=gid,id=eid),code=303)
            draft={r["user_id"]:r for r in positions(db,gid,eid,"draft")}
            for s in answers:
                s["planned"]=draft.get(s["user_id"],{})
                person=s if s.get("guest") else next((p for p in choices(db,gid,s["user_id"]) if p["character_key"]==s["character_key"]),{})
                s["classToken"]=person.get("class_token","")
                s["options"]=[(key,sp["label"],sp["roles"]) for key,sp in SELECTABLE_SPECS.items() if sp["class_token"]==person.get("class_token")]
                s["eligible"]=s["status"] in ELIGIBLE
        return render_template("portal.html",view="raid_plan",guild=obj,event=event,plan_head=h,plan_source=source,plan_answers=answers,
                                   plan_stale=bool(h["published_source"] and h["published_source"]!=source),
                                   plan_capacity=min(40,event.get("capacity",0) or 40))
