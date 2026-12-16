from database import named_rows, database_errors, json_array_select, begin_consistent_read
"""Bounded administrator diagnostics. Never persist raw exceptions or credentials."""
import json
import time
from worker_jobs import health as worker_health
from worker_service import worker_mode
from flask import abort,g,redirect,render_template,request,url_for
from blizzard_config import settings as blizzard_settings
from discord_oauth import config as discord_config
from warcraft_logs import config as wcl_config
from armory_v2 import identity
from security import audit
from backup_status import read_backup_status, format_archive_size, format_duration, summarize_history
from recovery_status import read_recovery_status, WINDOW as RECOVERY_WINDOW
from external_backup_status import read_external_status
from dr_status import read_dr_status

COMPONENTS={"armory_worker","discord_gateway","discord_board","discord_news","discord_reminders","roster_manual","wcl_probe"}
STATES={"ok","error","skipped","pending","imported","fresh","cooldown","budget","disabled","unconfigured","invalid","unavailable","changed","unsupported","testing","disconnected"}
SUCCESS={"ok","imported","fresh"}

def record(db,gid,component,status,now=None):
    if component not in COMPONENTS or status not in STATES:raise ValueError("Invalid diagnostic state")
    stamp=int(time.time()) if now is None else now
    db.execute("""INSERT INTO diagnostic_state VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT(guild_id,component) DO UPDATE SET attempted=excluded.attempted,
        succeeded=CASE WHEN excluded.succeeded>0 THEN excluded.succeeded ELSE diagnostic_state.succeeded END,status=excluded.status
        WHERE excluded.attempted>=diagnostic_state.attempted""",(gid,component,stamp,stamp if status in SUCCESS else 0,status))

def report(connect,component,status,gid=None):
    """Instrumentation must not interrupt worker operations if DB unavailable."""
    try:
        with connect() as db:
            if gid is None:
                row=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
                gid=row[0] if row else None
            if gid and db.execute("SELECT 1 FROM guilds WHERE id=%s",(gid,)).fetchone():record(db,gid,component,status)
    except database_errors():
        pass

def collect(db,gid):
    named_rows(db)
    now=int(time.time())
    site=db.execute("SELECT realm FROM guilds WHERE id=%s AND approved=1",(gid,)).fetchone()
    if not site:abort(404)
    bnet=blizzard_settings(db)
    dc=discord_config(db);wcl=wcl_config(db)
    discord_enabled=db.execute("SELECT enabled FROM discord_config WHERE guild_id=%s",(gid,)).fetchone()
    disabled={x[0] for x in db.execute("SELECT module FROM disabled_modules WHERE guild_id=%s",(gid,))}
    roster=db.execute("SELECT enabled,fetched,attempted,payload FROM bnet_rosters WHERE guild_id=%s",(gid,)).fetchone()
    keys=set()
    if roster and roster["enabled"] and roster["fetched"]:
        keys={k for p in json.loads(roster["payload"]) if (k:=identity(site["realm"],p["name"]))}
    counts=[]
    region=next(iter(keys))[0] if keys else ""
    slugs=json.dumps([s for r,s in keys])
    for name in ("equipment","professions","statistics","specializations","character-media"):
        if name=="equipment":
            sql="""SELECT p.fetched,COALESCE(a.attempted,0) FROM ("""+json_array_select(db)+""") j
                LEFT JOIN armory_cache p ON p.region=%s AND p.slug=j.value
                LEFT JOIN armory_attempt a ON a.region=%s AND a.slug=j.value"""
            params=(slugs,region,region)
        else:
            sql="""SELECT p.fetched,COALESCE(a.attempted,0) FROM ("""+json_array_select(db)+""") j
                LEFT JOIN armory_sections p ON p.region=%s AND p.slug=j.value AND p.section=%s
                LEFT JOIN armory_section_attempt a ON a.region=%s AND a.slug=j.value AND a.section=%s"""
            params=(slugs,region,name,region,name)
        rows=[(f or 0,a or 0) for f,a in db.execute(sql,params)]
        ttl=86400 if name=="professions" else 21600
        counts.append(dict(name=name,total=len(keys),cached=sum(f>0 for f,a in rows),fresh=sum(f>now-ttl for f,a in rows),
                           unresolved=sum(a>f for f,a in rows),last_success=max((f for f,a in rows),default=0),last_attempt=max((a for f,a in rows),default=0)))
    budget=db.execute("SELECT value FROM portal_config WHERE name=%s",("armory-budget:"+str(now//60),)).fetchone()
    tick=db.execute("SELECT value FROM portal_config WHERE name='armory_refresh_tick'").fetchone()
    states={r["component"]:dict(r) for r in db.execute("SELECT component,attempted,succeeded,status FROM diagnostic_state WHERE guild_id=%s",(gid,))}
    heartbeat=states.get("discord_gateway",{})
    worker=states.get("armory_worker",{})
    external = worker_mode() == "external"
    jobs = worker_health(db, now) if external else []
    return dict(now=now, backend="PostgreSQL",
        external_worker=external, worker_jobs=jobs, db_ok=db.execute("SELECT 1").fetchone()[0]==1,
        blizzard_ready=bool(bnet["client"] and bnet["secret"]),roster_enabled=bool(roster and roster["enabled"]),
        roster_success=roster["fetched"] if roster else 0,roster_attempt=roster["attempted"] if roster else 0,
        discord_configured=bool(dc.get("token")),discord_oauth=bool(dc["enabled"] and dc["client"] and dc["secret"]),
        discord_enabled=bool(discord_enabled and discord_enabled[0] and "discord" not in disabled),
        discord_recent=bool(heartbeat.get("status")=="ok" and 0<=now-heartbeat.get("attempted",0)<=120),
        worker_recent=bool(worker and 0<=now-worker["attempted"]<=120),
        wcl_configured=bool(wcl.get("client") and wcl.get("secret")),wcl_enabled=bool(wcl.get("enabled")),
        wcl_verified=wcl.get("verified_at",0),counts=counts,states=states,
        budget_used=int(budget[0]) if budget else 0,budget_reset=(now//60+1)*60,
        next_tick=max(now,int(tick[0])+60) if tick else 0,manual_after=states.get("roster_manual",{}).get("attempted",0)+60)

def install(bp,app,connect,write_owner,read_owner):
    @bp.route("/admin/diagnostics",methods=["GET","POST"])
    @bp.route("/settings/admin/diagnostics",methods=["GET","POST"])
    def system_diagnostics():
        if not g.site_id or not g.user or not g.user["admin"]:abort(403)
        if request.method=="POST":
            if request.form.get("action")!="roster":abort(400)
            with connect() as db:
                obj=write_owner(db,g.site_id,"diagnostics.roster",admin_only=True)
                if not obj["approved"]:abort(404)
                now=int(time.time())
                previous=db.execute("SELECT attempted FROM diagnostic_state WHERE guild_id=%s AND component='roster_manual'",(g.site_id,)).fetchone()
                if previous and now-previous[0]<60:abort(429)
                record(db,g.site_id,"roster_manual","pending",now)
            from battlenet import refresh_roster
            try:result=refresh_roster(connect,obj,app.testing,force=True)
            except database_errors() + (ValueError,TypeError,KeyError,OSError):result="error"
            report(connect,"roster_manual",result if result in STATES else "error",g.site_id)
            return redirect(url_for("portal.system_diagnostics"),code=303)
        with connect() as db:
            begin_consistent_read(db)
            read_owner(db,g.site_id,admin_only=True)
            data=collect(db,g.site_id)
        data["backup"]=read_backup_status(data["now"])
        data["backup"]["size_label"]=format_archive_size(data["backup"]["archive_bytes"])
        data["backup_history"]=summarize_history(data["backup"], data["now"])
        recovery=read_recovery_status(data["now"])
        def display_recovery(row):
            return dict(row, size_label=format_archive_size(row["archive_bytes"]),
                        duration_label=format_duration(row["duration_ms"]))
        recovery["last"]=display_recovery(recovery["last"]) if recovery["last"] else None
        recovery["history"]=[display_recovery(row) for row in reversed(recovery["history"])]
        recovery["total"]=len(recovery["history"])
        recovery["successes"]=sum(row["status"]=="ok" for row in recovery["history"])
        recovery["failures"]=recovery["total"]-recovery["successes"]
        recovery["partial"]=bool(recovery["since"] and recovery["since"]>data["now"]-RECOVERY_WINDOW)
        recovery["since"]=max(recovery["since"],data["now"]-RECOVERY_WINDOW) if recovery["since"] else 0
        data["recovery"]=recovery
        external=read_external_status(data["now"])
        external["size_label"]=format_archive_size(external["archive_bytes"])
        external["duration_label"]=format_duration(external["duration_ms"] if external["verified_at"] else None)
        data["external_backup"]=external
        dr=read_dr_status(data["now"])
        dr["size_label"]=format_archive_size(dr["archive_bytes"])
        dr["duration_label"]=format_duration(dr["duration_ms"] if dr["verified"] else None)
        data["disaster_recovery"]=dr
        return render_template("portal.html",view="diagnostics",diag=data)
