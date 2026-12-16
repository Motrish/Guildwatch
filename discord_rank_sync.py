from database import begin_raid_write, begin_consistent_read, named_rows
from guild_rank_names import valid_rank
"""Opt-in (guild administrator), conservative Discord rank reconciliation."""
import json
import time

import discord
from flask import abort, g, redirect, request, url_for
from discord_support import link_guild, snowflake
from security import audit

BATCH = 10

def parse_mapping(value):
    if len(value)>4096:raise ValueError("mapping")
    result={}
    for line in value.splitlines():
        if not line.strip():continue
        rank, sep, role = line.partition(":")
        rank,role=rank.strip(),role.strip()
        if not sep or not rank.isascii() or not rank.isdecimal() or len(rank)>3 or int(rank)>100 or not snowflake(role,False) or str(int(rank)) in result:
            raise ValueError("mapping")
        result[str(int(rank))]=role
    return result

def settings(db,gid):
    named_rows(db)
    binding=db.execute("SELECT server_id FROM discord_config WHERE guild_id=%s",(gid,)).fetchone()
    server=binding[0] if binding else ""
    row=db.execute("SELECT * FROM discord_rank_sync WHERE guild_id=%s AND server_id=%s",(gid,server)).fetchone()
    result=dict(row) if row else dict(guild_id=gid,server_id=server,enabled=0,dry_run=1,mapping="{}",cursor=0,checked=0,result="{}")
    result["mapping_text"]="\n".join(f"{k}: {v}" for k,v in sorted(json.loads(result["mapping"]).items(),key=lambda x:int(x[0])))
    result["summary"]=json.loads(result["result"])
    return result

def active(db,gid):
    c=settings(db,gid)
    return c if c["enabled"] and link_guild(db,c["server_id"])==gid else None

def fingerprint(c):
    return tuple(c[k] for k in ("guild_id","server_id","enabled","dry_run","mapping"))

def desired(db,gid,uid,discord_id,now=None):
    """None means uncertain, NOT departed. Empty set means confirmed no mapped rank."""
    now=int(time.time()) if now is None else now
    c=active(db,gid)
    if not c:return None
    if not db.execute("""SELECT 1 FROM discord_account_links l JOIN bnet_identity b USING(subject)
                         WHERE b.user_id=%s AND l.discord_id=%s""",(uid,discord_id)).fetchone():return None
    row=db.execute("""SELECT g.realm,r.fetched,r.attempted,r.payload FROM guilds g
        JOIN bnet_rosters r ON r.guild_id=g.id WHERE g.id=%s AND g.approved=1 AND r.enabled=1""",(gid,)).fetchone()
    # Failed or in-flight newer refresh, stale roster or missing account proof:
    # never interpret these as mass departures.
    if not row or not now-21600<=row["fetched"]<=now or row["attempted"]!=row["fetched"]:return None
    parts=row["realm"].split(":")
    if len(parts)!=4 or parts[0]!="Forever" or parts[1] not in ("EU","US"):return None
    proofs=db.execute("""SELECT character_id,slug,verified FROM bnet_characters WHERE user_id=%s AND region=%s""",
        (uid,parts[1].lower())).fetchall()
    if not proofs or any(not now-43200<verified<=now for _,_,verified in proofs):return None
    try:
        people=json.loads(row["payload"])
        if not isinstance(people,list) or not people:return None
        roster={}
        for p in people:
            if not isinstance(p,dict) or type(p.get("id")) is not int or p["id"] in roster or not valid_rank(p.get("rank")) or not isinstance(p.get("slug"),str):
                return None
            roster[p["id"]]=p
        ranks=[]
        for cid,slug,_ in proofs:
            member=roster.get(cid)
            if member is None:continue
            if member["slug"]!=slug:return None
            ranks.append(member["rank"])
        mapping=json.loads(c["mapping"])
        if not isinstance(mapping,dict) or any(not snowflake(value,False) for value in mapping.values()):return None
        role=mapping.get(str(min(ranks))) if ranks else None
        return {int(role)} if role else set()
    except (ValueError,TypeError,KeyError):return None

def safe_role(role,guild,me):
    # Dedicated roles with zero server permissions only. Discord still enforces
    # hierarchy and administrators must review channel-specific overwrites.
    return (role is not None and role.id!=guild.id and not role.managed
            and role.permissions.value==0 and role.position<me.top_role.position)

def safe_member(member,guild,me,roles):
    return (member.id not in (guild.owner_id,me.id) and not member.bot
            and all(r.id in roles and not roles[r.id].permissions.administrator for r in member.roles)
            and member.top_role.position<me.top_role.position)

def install(bp,connect,write_user):
    @bp.post("/admin/discord/ranks")
    @bp.post("/settings/admin/discord/ranks")
    def discord_rank_settings():
        if not g.site_id or not g.user or not g.user["admin"]:abort(403)
        try: mapping=parse_mapping(request.form.get("mapping",""))
        except ValueError:abort(400)
        enabled=int("enabled" in request.form)
        dry=int("apply" not in request.form)
        if enabled and not mapping:abort(400)
        with connect() as db:
            user=write_user(db)
            if not user["admin"]:abort(403)
            c=settings(db,g.site_id)
            if not c["server_id"] or request.form.get("server_id")!=c["server_id"]:abort(409)
            if enabled and link_guild(db,c["server_id"])!=g.site_id:abort(409)
            db.execute("""INSERT INTO discord_rank_sync(guild_id,server_id,enabled,dry_run,mapping) VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT(guild_id) DO UPDATE SET server_id=excluded.server_id,enabled=excluded.enabled,
                dry_run=excluded.dry_run,mapping=excluded.mapping,cursor=0,checked=0,result='{}'""",
                (g.site_id,c["server_id"],enabled,dry,json.dumps(mapping,sort_keys=True)))
            audit(db,user["id"],"discord.rank.settings",g.site_id)
        return redirect(url_for("portal.admin_section", section="discord",_anchor="discord-ranks"),code=303)

async def run(bot,connect):
    with connect() as db:
        gids=[r[0] for r in db.execute("SELECT guild_id FROM discord_rank_sync WHERE enabled=1")]
    for gid in gids:
        await reconcile(bot,connect,gid)

async def reconcile(bot,connect,gid):
    with connect() as db:
        begin_consistent_read(db)
        c=active(db,gid)
        if not c:return
        targets=[tuple(row) for row in db.execute("""SELECT b.user_id,l.discord_id FROM discord_account_links l
            JOIN bnet_identity b USING(subject) WHERE b.user_id>%s ORDER BY b.user_id LIMIT %s""",(c["cursor"],BATCH))]
        if not targets:
            db.execute("UPDATE discord_rank_sync SET cursor=0 WHERE guild_id=%s",(gid,))
            return
    summary=dict(checked=0,add=0,remove=0,skipped=0,errors=0)
    guild=bot.get_guild(int(c["server_id"]))
    managed={int(x) for x in json.loads(c["mapping"]).values()}
    status="ok"
    try:
        if guild is None:raise ValueError("server unavailable")
        me=await guild.fetch_member(bot.user.id)
        roles={role.id:role for role in await guild.fetch_roles()}
        if not me.guild_permissions.manage_roles or not all(safe_role(roles.get(i),guild,me) for i in managed):
            status="permissions"
        else:
            for uid,did in targets:
                with connect() as db:
                    begin_consistent_read(db)
                    latest=active(db,gid)
                    if not latest or fingerprint(latest)!=fingerprint(c):return
                    wanted=desired(db,gid,uid,did)
                if wanted is None:summary["skipped"]+=1;continue
                try:
                    member=await guild.fetch_member(int(did))
                    if not safe_member(member,guild,me,roles):summary["skipped"]+=1;continue
                    current={role.id for role in member.roles}&managed
                    summary["checked"]+=1
                    for action,ids in (("remove",current-wanted),("add",wanted-current)):
                        for rid in sorted(ids):
                            with connect() as db:
                                begin_consistent_read(db)
                                latest=active(db,gid)
                                if not latest or fingerprint(latest)!=fingerprint(c):return
                                if desired(db,gid,uid,did)!=wanted:break
                            if not c["dry_run"]:
                                if action=="remove":await member.remove_roles(roles[rid],reason="Guildwatch managed rank role",atomic=True)
                                else:await member.add_roles(roles[rid],reason="Guildwatch managed rank role",atomic=True)
                                with connect() as db:
                                    # Never attach an audit entry to a deleted/reused identity.
                                    if db.execute("SELECT 1 FROM bnet_identity b JOIN discord_account_links l USING(subject) WHERE b.user_id=%s AND l.discord_id=%s",(uid,did)).fetchone():
                                        audit(db,uid,"discord.rank."+action,gid)
                            summary[action]+=1
                except discord.NotFound:
                    summary["skipped"]+=1
                except discord.HTTPException:
                    summary["errors"]+=1
    except (discord.HTTPException,ValueError):
        status="unavailable"
    summary["status"]=status
    with connect() as db:
        begin_raid_write(db)
        latest=active(db,gid)
        if latest and fingerprint(latest)==fingerprint(c):
            db.execute("UPDATE discord_rank_sync SET cursor=%s,checked=%s,result=%s WHERE guild_id=%s",
                (targets[-1][0],int(time.time()),json.dumps(summary),gid))
