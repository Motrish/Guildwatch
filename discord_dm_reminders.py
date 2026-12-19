import rank_permissions
from database import begin_raid_write, begin_consistent_read, named_rows, snapshot_payload
"""Opt-in personal raid DMs; durable at-most-once reservation per start time."""
import datetime as dt
import json
import re
import secrets
import time
from zoneinfo import ZoneInfo
import discord
from flask import abort, g, redirect, request, url_for
from discord_support import account_link, link_guild, link_member
from security import audit

BATCH=10
# Confirmed, signed up, and attending late; not available-only, declined,
# uncertain, reserve, or removed.
ATTENDING=(3,6,9)

def config(db,gid):
    named_rows(db)
    server=db.execute("SELECT server_id FROM discord_config WHERE guild_id=%s",(gid,)).fetchone()
    server=server[0] if server else ""
    row=db.execute("SELECT * FROM discord_dm_config WHERE guild_id=%s AND server_id=%s",(gid,server)).fetchone()
    return dict(row) if row else dict(guild_id=gid,server_id=server,enabled=0)

def active(db,gid):
    c=config(db,gid)
    return c if c["enabled"] and link_guild(db,c["server_id"])==gid and not db.execute(
        "SELECT 1 FROM disabled_modules WHERE guild_id=%s AND module='signups'",(gid,)).fetchone() else None

def preferences(db,gid,uid):
    c=config(db,gid)
    row=db.execute("""SELECT p.* FROM discord_dm_preferences p JOIN bnet_identity b
       ON b.user_id=p.user_id AND b.subject=p.subject JOIN discord_account_links l ON l.subject=p.subject
       WHERE p.guild_id=%s AND p.user_id=%s AND p.server_id=%s""",(gid,uid,c["server_id"])).fetchone()
    p=dict(row) if row else dict(enabled=0,minutes=30)
    last=db.execute("""SELECT status,stamp FROM discord_dm_jobs WHERE guild_id=%s AND user_id=%s AND server_id=%s
        ORDER BY stamp DESC LIMIT 1""",(gid,uid,c["server_id"])).fetchone()
    p["last"]=dict(last) if last else None
    return p

def event_map(db,gid):
    named_rows(db)
    guild=db.execute("SELECT realm,name,timezone FROM guilds WHERE id=%s AND approved=1",(gid,)).fetchone()
    if not guild:return {}
    snapshot=snapshot_payload(db,guild["realm"],guild["name"])
    if not snapshot:return {}
    row={"payload":snapshot[0],"timezone":guild["timezone"]}
    hidden={x[0] for x in db.execute("SELECT event_id FROM hidden_events WHERE guild_id=%s",(gid,))}
    result={}
    zone=ZoneInfo(row["timezone"])
    for e in json.loads(row["payload"]).get("events",[]):
        eid=e.get("id","")
        if not re.fullmatch(r"web-[A-Za-z0-9_-]{1,100}",eid) or e.get("source")!="web" or eid in hidden:continue
        try:start=int(dt.datetime.fromisoformat(e["startTime"]).replace(tzinfo=zone).timestamp())
        except (ValueError,TypeError,KeyError,OverflowError):continue
        result[eid]=(start,str(e.get("title",""))[:200])
    return result

def current(db,gid,uid,did,eid,server,start,now,events=None):
    """Revalidate current account, bound server, opt-in, visibility and signup."""
    c=active(db,gid)
    if not c or c["server_id"]!=server:return None
    if rank_permissions.allows(db,gid,uid,"events_read") is False or rank_permissions.allows(db,gid,uid,"discord_reminders") is False:return None
    p=preferences(db,gid,uid)
    link=account_link(db,uid)
    if not p["enabled"] or not link or link["discord_id"]!=did or not link_member(db,gid,uid):return None
    e=(event_map(db,gid) if events is None else events).get(eid)
    if not e or e[0]!=start or not start-p["minutes"]*60<=now<start:return None
    row=db.execute("SELECT status FROM event_signups WHERE guild_id=%s AND event_id=%s AND user_id=%s",(gid,eid,uid)).fetchone()
    if not row or row[0] not in ATTENDING:return None
    lang=db.execute("SELECT ui_language FROM user_languages WHERE user_id=%s",(uid,)).fetchone()
    return dict(gid=gid,uid=uid,did=did,eid=eid,server=server,start=start,title=e[1],language=lang[0] if lang else "de")

def candidates(db,gid,now):
    c=active(db,gid)
    if not c:return []
    events=event_map(db,gid)
    rows=db.execute("""SELECT p.user_id,l.discord_id,s.event_id FROM discord_dm_preferences p
      JOIN bnet_identity b ON b.user_id=p.user_id AND b.subject=p.subject
      JOIN discord_account_links l ON l.subject=p.subject
      JOIN event_signups s ON s.guild_id=p.guild_id AND s.user_id=p.user_id
      WHERE p.guild_id=%s AND p.server_id=%s AND p.enabled=1 AND s.status IN (3,6,9)""",(gid,c["server_id"])).fetchall()
    result=[]
    for uid,did,eid in rows:
        if eid not in events:continue
        start=events[eid][0]
        if db.execute("""SELECT 1 FROM discord_dm_jobs WHERE guild_id=%s AND user_id=%s AND event_id=%s
          AND start_epoch=%s AND server_id=%s""",(gid,uid,eid,start,c["server_id"])).fetchone():continue
        job=current(db,gid,uid,did,eid,c["server_id"],start,now,events)
        if job:result.append(job)
    return sorted(result,key=lambda j:(j["start"],j["uid"],j["eid"]))[:BATCH]

def refresh_job(db,j,now):
    return current(db,j["gid"],j["uid"],j["did"],j["eid"],j["server"],j["start"],now)

def reserve(db,j,now):
    begin_raid_write(db)
    if not refresh_job(db,j,now):return None
    token=secrets.token_hex(16)
    changed=db.execute("""INSERT INTO discord_dm_jobs VALUES (%s,%s,%s,%s,%s,%s,'reserved',%s) ON CONFLICT(guild_id,user_id,event_id,start_epoch,server_id) DO NOTHING""",
        (j["gid"],j["uid"],j["eid"],j["start"],j["server"],token,now)).rowcount
    return token if changed else None

def finish(db,j,token,status):
    db.execute("UPDATE discord_dm_jobs SET status=%s,stamp=%s WHERE reservation=%s AND status='reserved'",
               (status,int(time.time()),token))

def install(bp,connect,write_user):
    @bp.post("/admin/discord/reminders")
    @bp.post("/settings/admin/discord/reminders")
    def discord_dm_admin():
        if not g.user or not g.user["admin"] or not g.site_id:abort(403)
        enabled=int("enabled" in request.form)
        with connect() as db:
            user=write_user(db)
            if not user["admin"]:abort(403)
            c=config(db,g.site_id)
            if not c["server_id"] or request.form.get("server_id")!=c["server_id"]:abort(409)
            if enabled and link_guild(db,c["server_id"])!=g.site_id:abort(409)
            db.execute("""INSERT INTO discord_dm_config VALUES (%s,%s,%s) ON CONFLICT(guild_id)
              DO UPDATE SET server_id=excluded.server_id,enabled=excluded.enabled""",(g.site_id,c["server_id"],enabled))
            audit(db,user["id"],"discord.dm.settings",g.site_id)
        return redirect(url_for("portal.admin_section", section="discord",_anchor="discord-dm-admin"),code=303)
    @bp.post("/account/discord/reminders")
    @bp.post("/settings/account/discord/reminders")
    def discord_dm_account():
        if not g.site_id:abort(404)
        enabled=int("enabled" in request.form)
        try:
            minutes=int(request.form.get("minutes","30"))
            if not 5<=minutes<=1440:raise ValueError()
        except ValueError:abort(400)
        with connect() as db:
            user=write_user(db)
            c=config(db,g.site_id)
            if not account_link(db,user["id"]) or not c["server_id"] or request.form.get("server_id")!=c["server_id"]:abort(409)
            if enabled and (not active(db,g.site_id) or not link_member(db,g.site_id,user["id"])
                    or rank_permissions.allows(db,g.site_id,user["id"],"events_read") is False
                    or rank_permissions.allows(db,g.site_id,user["id"],"discord_reminders") is False):abort(403)
            db.execute("""INSERT INTO discord_dm_preferences VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(guild_id,user_id)
              DO UPDATE SET subject=excluded.subject,server_id=excluded.server_id,enabled=excluded.enabled,minutes=excluded.minutes""",
              (g.site_id,user["id"],user["subject"],c["server_id"],enabled,minutes))
            audit(db,user["id"],"discord.dm.preference",g.site_id)
        return redirect(url_for("portal.account",_anchor="discord-dm"),code=303)

async def run(bot,connect,base):
    now=int(time.time())
    with connect() as db:
        db.execute("DELETE FROM discord_dm_jobs WHERE start_epoch<%s",(now-30*86400,))
        db.execute("UPDATE discord_dm_jobs SET status='uncertain' WHERE status='reserved' AND stamp<%s",(now-600,))
        gids=[r[0] for r in db.execute("SELECT guild_id FROM discord_dm_config WHERE enabled=1")]
    for gid in gids:
        with connect() as db:
            begin_consistent_read(db)
            jobs=candidates(db,gid,int(time.time()))
        for j in jobs:
            with connect() as db:token=reserve(db,j,int(time.time()))
            if not token:continue
            status="unavailable"
            guild=bot.get_guild(int(j["server"]))
            try:
                if guild:
                    member=await guild.fetch_member(int(j["did"]))
                    with connect() as db:
                        begin_consistent_read(db)
                        fresh=refresh_job(db,j,int(time.time()))
                    if not fresh:status="cancelled"
                    elif member.bot or member.id!=int(j["did"]):status="unavailable"
                    else:
                        title=discord.utils.escape_mentions(discord.utils.escape_markdown(" ".join(fresh["title"].split())))
                        prefix="Raid reminder" if fresh["language"]=="en" else "Raid-Erinnerung"
                        text=f"{prefix}: {title}\n<t:{fresh['start']}:F> · <t:{fresh['start']}:R>\n{base}/guild/{gid}#{fresh['eid']}"
                        await member.send(text,allowed_mentions=discord.AllowedMentions.none(),suppress_embeds=True)
                        status="sent"
            except discord.Forbidden:status="forbidden"
            except discord.HTTPException:status="uncertain"
            with connect() as db:finish(db,j,token,status)
