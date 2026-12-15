"""Rolling raid recurrence, additive to the legacy snapshot calendar."""
import datetime as dt
import hashlib
import json
import secrets
import sqlite3
from database import execute_portable, named_rows, raid_write_lock, begin_raid_write, snapshot_payload, update_snapshot
import time
from zoneinfo import ZoneInfo
from flask import abort, g, redirect, render_template, request, url_for
from security import quota

SCHEMA="""
CREATE TABLE IF NOT EXISTS raid_series (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 id TEXT NOT NULL, seed_id TEXT NOT NULL, anchor TEXT NOT NULL,
 weeks INTEGER NOT NULL CHECK(weeks BETWEEN 1 AND 12), until_date TEXT NOT NULL DEFAULT '',
 template TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1,
 lead_days INTEGER NOT NULL DEFAULT 7 CHECK(lead_days BETWEEN 1 AND 365),
 PRIMARY KEY(guild_id,id), UNIQUE(guild_id,seed_id)
);
CREATE TABLE IF NOT EXISTS raid_series_occurrences (
 guild_id TEXT NOT NULL, series_id TEXT NOT NULL, local_date TEXT NOT NULL, event_id TEXT NOT NULL,
 PRIMARY KEY(guild_id,series_id,local_date),
 FOREIGN KEY(guild_id,series_id) REFERENCES raid_series(guild_id,id) ON DELETE CASCADE
);
"""
DEFAULT_LEAD_DAYS=7
MAX_LEAD_DAYS=365
MAX_ACTIVE=50
FIELDS=("title","description","eventType","capacity","signupDeadline","roleLimits","reminderMinutes","raidLead")

def rules(anchor,weeks,until):
    try:
        local=dt.datetime.strptime(anchor,"%Y-%m-%dT%H:%M")
        weeks=int(weeks)
        end=dt.date.fromisoformat(until) if until else None
        if not 1901<=local.year<=9997 or not 1<=weeks<=12 or (end and end<local.date()):raise ValueError()
    except (ValueError,TypeError,OverflowError):abort(400)
    return local,weeks,end

def migrate(db):
    db.executescript(SCHEMA)
    db.execute("BEGIN IMMEDIATE")
    if "lead_days" not in {r[1] for r in db.execute("PRAGMA table_info(raid_series)")}:
        db.execute("ALTER TABLE raid_series ADD COLUMN lead_days INTEGER NOT NULL DEFAULT 7 CHECK(lead_days BETWEEN 1 AND 365)")
    db.commit()

def parse_lead_days(value):
    try:
        days=int(value)
        if not 1<=days<=MAX_LEAD_DAYS:raise ValueError()
    except (ValueError,TypeError,OverflowError):abort(400)
    return days

def dates(anchor,weeks,end,now,zone,lead_days=DEFAULT_LEAD_DAYS):
    """Advance in wall-clock weeks, skip ambiguous/nonexistent DST slots."""
    interval=dt.timedelta(weeks=weeks)
    n=max(0,(now.date()-anchor.date()).days//interval.days)
    value=anchor+n*interval
    horizon=now+dt.timedelta(days=lead_days)
    result=[]
    while value<=horizon and (end is None or value.date()<=end):
        if value>=now:
            valid=value.replace(tzinfo=zone,fold=0).utcoffset()==value.replace(tzinfo=zone,fold=1).utcoffset()
            result.append((value,valid))
        value+=interval
    return result

def rows(db,gid):
    named_rows(db)
    return [dict(r) for r in execute_portable(db,"SELECT * FROM raid_series WHERE guild_id=? ORDER BY enabled DESC,id",(gid,))]

def snapshot(db,obj):
    row=snapshot_payload(db,obj["realm"],obj["name"])
    return json.loads(row[0]) if row else dict(schemaVersion=1,realm=obj["realm"],guild=obj["name"],exportedAt=0,events=[])

def materialize(db,obj,now=None,limit=16*1024*1024):
    """Caller owns transaction; ledger and events commit together."""
    raid_write_lock(db)
    zone=ZoneInfo(obj["timezone"])
    now=now if now is not None else dt.datetime.now(zone).replace(tzinfo=None)
    data=snapshot(db,obj)
    existing={e["id"] for e in data["events"]}
    created=0
    for series in rows(db,obj["id"]):
        if not series["enabled"]:continue
        anchor,weeks,end=rules(series["anchor"],series["weeks"],series["until_date"])
        template=json.loads(series["template"])
        for value,valid in dates(anchor,weeks,end,now,zone,series["lead_days"]):
            day=value.date().isoformat()
            if not valid or execute_portable(db,"SELECT 1 FROM raid_series_occurrences WHERE guild_id=? AND series_id=? AND local_date=?",(obj["id"],series["id"],day)).fetchone():continue
            if len(data["events"])>=5000:break
            eid="web-series-"+hashlib.sha256((series["id"]+":"+day).encode()).hexdigest()[:32]
            if eid in existing:abort(409,"Konflikt bei Serien-Termin-ID.")
            event=dict(template,id=eid,source="web",revision=1,startTime=value.isoformat(timespec="seconds"),participantsComplete=True,participants=[])
            data["events"].append(event);existing.add(eid);created+=1
            execute_portable(db,"INSERT INTO raid_series_occurrences VALUES (?,?,?,?)",(obj["id"],series["id"],day,eid))
    if created:
        data["exportedAt"]=int(time.time())
        payload=json.dumps(data,ensure_ascii=False)
        if update_snapshot(db,data["exportedAt"],payload,obj["realm"],obj["name"]).rowcount == 0:
            execute_portable(db,"INSERT INTO snapshots VALUES (?,?,?,?)",(obj["realm"],obj["name"],data["exportedAt"],payload))
        quota(db,obj["id"],limit)
    return created

def tick(connect,limit=16*1024*1024):
    with connect() as db:
        named_rows(db)
        begin_raid_write(db)
        obj=execute_portable(db,"""SELECT g.* FROM guilds g JOIN portal_config p ON p.name='site_guild' AND p.value=g.id
            WHERE g.approved=1 AND EXISTS(SELECT 1 FROM raid_series s WHERE s.guild_id=g.id AND s.enabled=1)""").fetchone()
        return materialize(db,obj,limit=limit) if obj else 0

def run(should_continue,logger,connect,limit):
    while should_continue():
        try:tick(connect,limit)
        except Exception as exc:logger.warning("Raid series generation failed (%s)",type(exc).__name__)
        for _ in range(60):
            if not should_continue():return
            time.sleep(1)

def install(bp,app,connect,manage,write_owner):
    @bp.route("/guild/<gid>/series",methods=["GET","POST"])
    @bp.route("/guild/events/series",methods=["GET","POST"])
    def raid_series_page(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        obj=manage(gid,"events")
        if g.site_id!=gid or not obj["approved"]:abort(404)
        def page(db,obj,preview=None,draft=None):
            data=snapshot(db,obj)
            sources=[e for e in data["events"] if e.get("source")=="web" and e["id"].startswith("web-")]
            return render_template("portal.html",view="raid_series",guild=obj,series_rows=rows(db,gid),series_sources=sources,series_preview=preview,series_draft=draft)
        if request.method=="GET":
            with connect() as db:return page(db,obj)
        action=request.form.get("action")
        if action not in ("preview","save","stop"):abort(400)
        with connect() as db:
            raid_write_lock(db)
            obj=write_owner(db,gid,"event.series."+action,permission="events")
            if g.site_id!=gid or not obj["approved"]:abort(404)
            sid=request.form.get("series","")
            old=next((x for x in rows(db,gid) if x["id"]==sid),None)
            if sid and (not old or request.form.get("revision")!=str(old["revision"])):abort(409)
            if action=="stop":
                if not old or request.form.get("confirm")!="1":abort(400)
                execute_portable(db,"UPDATE raid_series SET enabled=0,revision=revision+1 WHERE guild_id=? AND id=?",(gid,sid))
                return redirect(url_for("portal.raid_series_page",gid=gid),code=303)
            seed_id=old["seed_id"] if old else request.form.get("seed","")
            source_id=request.form.get("template_source","") or seed_id
            source=next((e for e in snapshot(db,obj)["events"] if e["id"]==source_id and e.get("source")=="web" and e["id"].startswith("web-")),None)
            if not old and (not source or source_id!=seed_id):abort(404)
            if old and request.form.get("template_source") and not source:abort(404)
            template={k:source[k] for k in FIELDS if k in source} if source and (not old or request.form.get("template_source")) else json.loads(old["template"])
            anchor=request.form.get("anchor","")
            weeks=request.form.get("weeks","1")
            until=request.form.get("until_date","")
            lead_days=parse_lead_days(request.form.get("lead_days",str(old["lead_days"] if old else DEFAULT_LEAD_DAYS)))
            local,weeks,end=rules(anchor,weeks,until)
            zone=ZoneInfo(obj["timezone"])
            now=dt.datetime.now(zone).replace(tzinfo=None)
            # Preview and save share exactly the same validated wall-clock rule.
            known={x[0] for x in execute_portable(db,"SELECT local_date FROM raid_series_occurrences WHERE guild_id=? AND series_id=?",(gid,sid))}
            if not old:known.add(source["startTime"][:10])
            preview=[dict(start=v.isoformat(timespec="minutes"),state="existing" if v.date().isoformat() in known else "new" if valid else "dst") for v,valid in dates(local,weeks,end,now,zone,lead_days)]
            draft=dict(series=sid,revision=old["revision"] if old else "",seed=seed_id,template_source=request.form.get("template_source",""),anchor=anchor,weeks=weeks,until_date=until,lead_days=lead_days)
            if action=="preview":return page(db,obj,preview,draft)
            if request.form.get("confirm")!="1":abort(400)
            if old:
                execute_portable(db,"UPDATE raid_series SET anchor=?,weeks=?,until_date=?,template=?,lead_days=?,enabled=1,revision=revision+1 WHERE guild_id=? AND id=?",(anchor,weeks,until,json.dumps(template,ensure_ascii=False),lead_days,gid,sid))
            else:
                if execute_portable(db,"SELECT 1 FROM raid_series WHERE guild_id=? AND seed_id=?",(gid,seed_id)).fetchone():abort(409)
                if execute_portable(db,"SELECT count(*) FROM raid_series WHERE guild_id=?",(gid,)).fetchone()[0]>=MAX_ACTIVE:abort(429)
                sid=secrets.token_hex(16)
                execute_portable(db,"INSERT INTO raid_series (guild_id,id,seed_id,anchor,weeks,until_date,template,enabled,revision,lead_days) VALUES (?,?,?,?,?,?,?,1,1,?)",(gid,sid,seed_id,anchor,weeks,until,json.dumps(template,ensure_ascii=False),lead_days))
                execute_portable(db,"INSERT INTO raid_series_occurrences VALUES (?,?,?,?)",(gid,sid,source["startTime"][:10],seed_id))
            materialize(db,obj,now,app.config["GUILD_STORAGE_LIMIT"])
        return redirect(url_for("portal.raid_series_page",gid=gid),code=303)
