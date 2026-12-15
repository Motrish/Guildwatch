from database import execute_portable, begin_raid_write, named_rows, database_errors, json_array_select, snapshot_payload
"""Optional guild/account nickname sync. Manual changes pause automation."""
import sqlite3
import time
import unicodedata
import discord
from flask import abort, g, redirect, request, url_for
from bnet_auth import character_overview
from discord_support import account_link, link_guild
from security import audit

SCHEMA="""
CREATE TABLE IF NOT EXISTS discord_nickname_config (
 guild_id TEXT PRIMARY KEY REFERENCES guilds(id) ON DELETE CASCADE,
 server_id TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, cursor INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS discord_nickname_preferences (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 subject TEXT NOT NULL REFERENCES discord_account_links(subject) ON DELETE CASCADE,
 server_id TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, include_rank INTEGER NOT NULL DEFAULT 0,
 last_nick TEXT, status TEXT NOT NULL DEFAULT 'pending', checked INTEGER NOT NULL DEFAULT 0,
 generation INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(guild_id,user_id)
);
"""
BATCH=10

def config(db,gid):
    named_rows(db)
    server=execute_portable(db,"SELECT server_id FROM discord_config WHERE guild_id=?",(gid,)).fetchone()
    server=server[0] if server else ""
    row=execute_portable(db,"SELECT * FROM discord_nickname_config WHERE guild_id=? AND server_id=?",(gid,server)).fetchone()
    return dict(row) if row else dict(guild_id=gid,server_id=server,enabled=0,cursor=0)

def active(db,gid):
    c=config(db,gid)
    return c if c["enabled"] and link_guild(db,c["server_id"])==gid else None

def preferences(db,gid,uid):
    c=config(db,gid)
    row=execute_portable(db,"""SELECT p.* FROM discord_nickname_preferences p JOIN bnet_identity b
      ON b.user_id=p.user_id AND b.subject=p.subject JOIN discord_account_links l ON l.subject=p.subject
      WHERE p.guild_id=? AND p.user_id=? AND p.server_id=?""",(gid,uid,c["server_id"])).fetchone()
    return dict(row) if row else dict(enabled=0,include_rank=0,last_nick=None,status="disabled",checked=0,generation=0)

def format_nick(name,rank=None):
    value=" ".join("".join(c for c in unicodedata.normalize("NFC",name)
                       if not unicodedata.category(c).startswith("C")).split())
    suffix=f" · R{rank}" if type(rank) is int and 0<=rank<=100 else ""
    result=""
    for ch in value:
        if len((result+ch+suffix).encode("utf-16-le"))//2>32:break
        result+=ch
    return result.rstrip()+suffix if result.rstrip() else ""

def desired(db,gid,uid,did,server):
    c=active(db,gid)
    if not c or c["server_id"]!=server:return None
    p=preferences(db,gid,uid)
    link=account_link(db,uid)
    if not link or link["discord_id"]!=did or not p["enabled"] or p["status"]=="manual":return None
    roster=execute_portable(db,"SELECT fetched,attempted FROM bnet_rosters WHERE guild_id=? AND enabled=1",(gid,)).fetchone()
    now=int(time.time())
    main=None
    if roster and now-21600<=roster["fetched"]<=now and roster["fetched"]==roster["attempted"]:
        main=next((x for x in character_overview(db,uid,gid) if x["is_main"] and x["eligible"] and x["guild_id"]==gid),None)
    return p,format_nick(main["name"],main["rank"] if p["include_rank"] else None) if main else ""

def install(bp,connect,write_user):
    @bp.post("/admin/discord/nicknames")
    @bp.post("/settings/admin/discord/nicknames")
    def discord_nickname_admin():
        if not g.user or not g.user["admin"] or not g.site_id:abort(403)
        enabled=int("enabled" in request.form)
        with connect() as db:
            user=write_user(db)
            if not user["admin"]:abort(403)
            c=config(db,g.site_id)
            if not c["server_id"] or request.form.get("server_id")!=c["server_id"]:abort(409)
            if enabled and link_guild(db,c["server_id"])!=g.site_id:abort(409)
            execute_portable(db,"""INSERT INTO discord_nickname_config VALUES (?,?,?,0)
              ON CONFLICT(guild_id) DO UPDATE SET server_id=excluded.server_id,enabled=excluded.enabled,cursor=0""",(g.site_id,c["server_id"],enabled))
            audit(db,user["id"],"discord.nickname.settings",g.site_id)
        return redirect(url_for("portal.admin_section", section="discord",_anchor="discord-nicknames"),code=303)
    @bp.post("/account/discord/nickname")
    @bp.post("/settings/account/discord/nickname")
    def discord_nickname_account():
        if not g.site_id:abort(404)
        enabled=int("enabled" in request.form)
        with connect() as db:
            user=write_user(db)
            c=config(db,g.site_id)
            if not account_link(db,user["id"]) or not c["server_id"] or request.form.get("server_id")!=c["server_id"]:abort(409)
            old=preferences(db,g.site_id,user["id"])
            reset=enabled and (not old["enabled"] or "resume" in request.form)
            if enabled and (not active(db,g.site_id) or (reset and "consent" not in request.form)):abort(400)
            status="pending" if reset else old["status"] if enabled else "disabled"
            execute_portable(db,"""INSERT INTO discord_nickname_preferences
              (guild_id,user_id,subject,server_id,enabled,include_rank,last_nick,status,generation)
              VALUES (?,?,?,?,?,?,?,?,?)
              ON CONFLICT(guild_id,user_id) DO UPDATE SET subject=excluded.subject,server_id=excluded.server_id,
              enabled=excluded.enabled,include_rank=excluded.include_rank,last_nick=excluded.last_nick,
              status=excluded.status,generation=discord_nickname_preferences.generation+1,checked=0""",
              (g.site_id,user["id"],user["subject"],c["server_id"],enabled,int("include_rank" in request.form),
               None if reset else old["last_nick"],status,old["generation"]+1))
            audit(db,user["id"],"discord.nickname.preference",g.site_id)
        return redirect(url_for("portal.account",_anchor="discord-nickname"),code=303)

async def run(bot,connect):
    with connect() as db:
        gids=[r[0] for r in execute_portable(db,"SELECT guild_id FROM discord_nickname_config WHERE enabled=1")]
    for gid in gids:await reconcile(bot,connect,gid)

async def reconcile(bot,connect,gid):
    with connect() as db:
        c=active(db,gid)
        if not c:return
        server=c["server_id"]
        targets=[tuple(row) for row in execute_portable(db,"""SELECT p.user_id,l.discord_id FROM discord_nickname_preferences p
          JOIN discord_account_links l USING(subject) WHERE p.guild_id=? AND p.server_id=? AND p.enabled=1
          AND p.status<>'manual' AND p.user_id>? ORDER BY p.user_id LIMIT ?""",(gid,server,c["cursor"],BATCH))]
        if not targets:
            execute_portable(db,"UPDATE discord_nickname_config SET cursor=0 WHERE guild_id=?",(gid,))
            return
    guild=bot.get_guild(int(server))
    me=None
    if guild:
        try:me=await guild.fetch_member(bot.user.id)
        except discord.HTTPException:pass
    for uid,did in targets:
        with connect() as db:job=desired(db,gid,uid,did,server)
        if not job:continue
        p,nick=job
        status="no_main" if not nick else "unavailable"
        changed=False
        if nick and me:
            try:
                member=await guild.fetch_member(int(did))
                if (not me.guild_permissions.manage_nicknames or member.bot or member.id in (guild.owner_id,me.id)
                    or member.guild_permissions.administrator or member.top_role.position>=me.top_role.position):
                    status="permissions"
                elif p["last_nick"] is not None and member.nick!=p["last_nick"]:
                    status="manual"
                else:
                    with connect() as db:
                        if desired(db,gid,uid,did,server)!=job:continue
                    if member.nick!=nick:
                        await member.edit(nick=nick,reason="Guildwatch nickname opt-in")
                        changed=True
                    status="synced"
            except discord.Forbidden:status="permissions"
            except discord.HTTPException:status="unavailable"
        with connect() as db:
            begin_raid_write(db)
            if desired(db,gid,uid,did,server)==job:
                execute_portable(db,"""UPDATE discord_nickname_preferences SET status=?,checked=?,
                  last_nick=CASE WHEN ?='synced' THEN ? ELSE last_nick END
                  WHERE guild_id=? AND user_id=? AND generation=?""",
                  (status,int(time.time()),status,nick,gid,uid,p["generation"]))
                if changed:audit(db,uid,"discord.nickname.synced",gid)
    with connect() as db:
        latest=active(db,gid)
        if latest and latest["server_id"]==server:
            execute_portable(db,"UPDATE discord_nickname_config SET cursor=? WHERE guild_id=?",(targets[-1][0],gid))
