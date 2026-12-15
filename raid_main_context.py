"""Shared visibility-gated main context for raid participants."""
from database import execute_portable, named_rows
import raid_plan
from characters import canonical_spec

def attach_main_context(db,gid,events):
    """Only add a verified, guild-visible main label to an actual signup.
    Never enumerate an account's other characters or expose account IDs."""
    from bnet_auth import character_overview
    from discord_support import link_member
    named_rows(db)
    guild=execute_portable(db, """SELECT g.names,g.statuses,r.visible FROM guilds g
      JOIN roster_visibility r ON r.guild_id=g.id WHERE g.id=? AND g.approved=1""",(gid,)).fetchone()
    if not guild or not all(guild):return
    if execute_portable(db, "SELECT 1 FROM disabled_modules WHERE guild_id=? AND module IN ('discord','signups')",(gid,)).fetchone():return
    cached={}
    for e in events:
        if e.get("source")!="web" or not e["id"].startswith("web-") or not e.get("participantsComplete"):continue
        answers={s["name"].casefold():s for s in raid_plan.signups(db,gid,e["id"])}
        for p in e.get("participants",[]):
            s=answers.get(p["name"].casefold())
            if p.get("guest") or not s or p.get("status")!=s["status"] or p.get("role")!=s["role"] or canonical_spec(p.get("spec",""),p.get("role"))!=canonical_spec(s["spec"],s["role"]):continue
            if s.get("guest"):continue
            uid=s["user_id"]
            if uid not in cached:
                cached[uid]=character_overview(db,uid,gid) if link_member(db,gid,uid) else []
            eligible=[x for x in cached[uid] if x["eligible"] and x["guild_id"]==gid]
            signed=next((x for x in eligible if x["character_key"]==s["character_key"] and x["name"].casefold()==p["name"].casefold()),None)
            main=next((x for x in eligible if x["is_main"]),None)
            if signed and main and signed["character_key"]!=main["character_key"]:
                p["mainContext"]={"name":main["name"],"classToken":main["classToken"]}

