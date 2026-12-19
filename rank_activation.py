"""Locked activation preparation: exact policy review and scoped forward recovery.

The HTTP activation and rollback handlers remain unconditionally locked.
Service mutations are exercised only in isolated integration tests until a
separate reviewed release enables the handlers.
"""
import hashlib
import json
import re
import time

from itsdangerous import URLSafeTimedSerializer, BadData
from database import begin_raid_write
from guild_rank_names import valid_rank
from security import audit
from discord_support import link_member
from bnet_auth import auto_access
import rank_permissions as policy

TTL = 300

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

def fingerprint(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()

def encode(values):
    return [[r,k,v] for (r,k),v in sorted(values.items())]

def validate(db,gid,expected,values):
    if type(expected) is not int or expected<0 or expected!=policy.revision(db,gid):
        raise RuntimeError("stale policy")
    keys={(r,k) for r in policy.ranks(db,gid) for k in policy.KEYS}
    if not keys or set(values)!=keys or any(type(v) is not int or v not in (0,1,2) for v in values.values()):
        raise ValueError("invalid matrix")

def actor(db,gid,sid):
    if not isinstance(sid,str) or not 0<len(sid)<=100:raise PermissionError("session")
    row=db.execute("""SELECT u.id,u.admin,g.owner,b.subject,s.credential
        FROM web_sessions s JOIN users u ON u.id=s.user_id
        JOIN bnet_identity b ON b.user_id=u.id JOIN guilds g ON g.id=%s
        JOIN portal_config p ON p.name='site_guild' AND p.value=g.id
        WHERE s.digest=%s AND s.verified=1 AND s.expires>%s AND g.approved=1""",
        (gid,hashlib.sha256(sid.encode()).hexdigest(),int(time.time()))).fetchone()
    if not row or not (row[1] or row[0]==row[2]) or row[4]!=hashlib.sha256(row[3].encode()).hexdigest():
        raise PermissionError("session or owner")
    return row[0]

def context_rows(db,gid):
    # Hash authorization inputs. Raw roster, membership and configuration rows
    # never enter the report or browser token. The token carries only its
    # own actor/guild identifiers and binding fingerprints.
    queries=(
        ("SELECT id,owner,approved,visibility,realm,calendar,names,statuses FROM guilds WHERE id=%s",),
        ("SELECT enabled,fetched,payload FROM bnet_rosters WHERE guild_id=%s",),
        ("SELECT rank,name FROM guild_rank_names WHERE guild_id=%s",),
        ("SELECT user_id,role FROM guild_roles WHERE guild_id=%s",),
        ("SELECT user_id,expires,rank FROM bnet_access WHERE guild_id=%s",),
        ("SELECT user_id,character_key,region,character_id FROM bnet_claims WHERE guild_id=%s",),
        ("SELECT user_id,character_key FROM character_claims WHERE guild_id=%s",),
        ("SELECT user_id,character_key FROM bnet_main WHERE guild_id=%s",),
        ("SELECT user_id,key_id FROM members WHERE guild_id=%s",),
        ("SELECT id,kind,revoked,closed,expires,max_uses,use_count FROM guild_keys WHERE guild_id=%s",),
        ("SELECT module FROM disabled_modules WHERE guild_id=%s",),
        ("SELECT visible FROM roster_visibility WHERE guild_id=%s",),
        ("SELECT visible FROM recipe_visibility WHERE guild_id=%s",),
        ("SELECT module,visible FROM guild_view_visibility WHERE guild_id=%s",),
        ("SELECT public_sections FROM armory_visibility WHERE guild_id=%s",),
        ("SELECT * FROM discord_config WHERE guild_id=%s",),
        ("SELECT * FROM discord_dm_config WHERE guild_id=%s",),
        ("SELECT user_id,enabled,server_id FROM discord_dm_preferences WHERE guild_id=%s",),
        ("SELECT user_id FROM personal_feeds WHERE guild_id=%s",),
        ("SELECT applied_revision,previous_revision,payload FROM rank_policy_rollback WHERE guild_id=%s",),
        ("SELECT id,admin FROM users", False),
        ("SELECT user_id,subject FROM bnet_identity", False),
        ("SELECT user_id,region,character_id,slug,verified FROM bnet_characters", False),
        ("SELECT subject,discord_id FROM discord_account_links", False),
        ("SELECT user_id,mode FROM account_calendars", False),
        ("SELECT value FROM portal_config WHERE name='site_preferences'", False),
    )
    return [sorted(canonical(list(r)) for r in db.execute(q[0],(gid,) if len(q)==1 else ())) for q in queries]

def usable_roster(db,gid,realm,now):
    if not isinstance(realm,str) or not re.fullmatch(r"Forever:(EU|US):[^:]+:[^:]+",realm):
        return False
    roster=db.execute("SELECT enabled,fetched,payload FROM bnet_rosters WHERE guild_id=%s",(gid,)).fetchone()
    try:
        people=json.loads(roster[2]) if roster and roster[0] and now-43200<roster[1]<=now else []
        if not isinstance(people,list) or not people:
            return False
        ids=set()
        for p in people:
            if not (isinstance(p,dict) and type(p.get("id")) is int and p["id"] not in ids
                    and isinstance(p.get("slug"),str) and p["slug"] and isinstance(p.get("name"),str)
                    and p["name"] and valid_rank(p.get("rank"))):
                return False
            ids.add(p["id"])
    except (ValueError,TypeError):
        return False
    return True


def rollback_values(db,gid,expected):
    row=db.execute("SELECT applied_revision,previous_revision,payload FROM rank_policy_rollback WHERE guild_id=%s",(gid,)).fetchone()
    if not row or row[0]!=expected or expected!=policy.revision(db,gid):
        raise RuntimeError("rollback unavailable")
    guild=db.execute("SELECT realm FROM guilds WHERE id=%s AND approved=1",(gid,)).fetchone()
    if not guild:raise ValueError("guild")
    if not usable_roster(db,gid,guild[0],int(time.time())):
        # Without proof, do not restore any previous grants. Stored ranks
        # remain covered and unknown ranks are denied by the resolver.
        return {(r,k):0 for r in policy.ranks(db,gid) for k in policy.KEYS}, "emergency_deny_all"
    old={(r,k):v for r,k,v in json.loads(row[2])}
    # First activation has no previous active policy. Contain rather than
    # revive legacy grants or public publication. New ranks deny by default.
    values={(r,k):old.get((r,k),0) if row[1] else 0 for r in policy.ranks(db,gid) for k in policy.KEYS}
    return values, "previous_rank_policy" if row[1] else "deny_all_nonprivileged"

def report(db,gid,expected,values,mode="apply"):
    validate(db,gid,expected,values)
    guild=db.execute("SELECT owner,approved,visibility,realm,calendar FROM guilds WHERE id=%s",(gid,)).fetchone()
    if not guild or not guild[1]:raise ValueError("guild")
    now=int(time.time())
    valid=usable_roster(db,gid,guild[3],now)
    blockers=[]
    emergency=mode=="rollback" and expected>0 and not valid and not any(values.values())
    if not valid and not emergency:
        blockers.append("fresh_authoritative_roster_required")
    if not db.execute("SELECT 1 FROM users u JOIN bnet_identity b ON b.user_id=u.id WHERE u.admin=1").fetchone():
        blockers.append("linked_platform_admin_required")
    flags={}
    for key,table in (("roster_read","roster_visibility"),("characters_read","roster_visibility"),("recipes_read","recipe_visibility"),("loot_read","guild_view_visibility")):
        row=db.execute("SELECT visible FROM "+table+" WHERE guild_id=%s"+(" AND module='loot'" if key=="loot_read" else ""),(gid,)).fetchone()
        flags[key]=bool(row and row[0])
    prefs=db.execute("SELECT value FROM portal_config WHERE name='site_preferences'").fetchone()
    calendar_ranks=set(json.loads(prefs[0]).get("calendar_ranks",[])) if prefs else set()
    manual={r[0] for r in db.execute("SELECT user_id FROM guild_roles WHERE guild_id=%s AND role='raid_leader'",(gid,))}
    counts=dict(accounts=0,legacy_members=0,without_rank_proof=0,legacy_delegates=0,delegates_losing_write=0)
    effects={k:dict(before=0,after=0,gained=0,lost=0) for k in sorted(policy.KEYS)}
    settings_reads={k:dict(before=0,after=0,gained=0,lost=0) for k in sorted(policy.SETTINGS_WRITES | {"events_visibility"})}
    account_states=[]
    prior=policy.matrix(db,gid)
    for uid, in db.execute("SELECT id FROM users WHERE admin=0 AND id IS DISTINCT FROM %s ORDER BY id",(guild[0],)):
        counts["accounts"]+=1
        member=link_member(db,gid,uid)
        access=auto_access(db,gid,uid)
        delegate=bool(member and (uid in manual or (access and access[0] in calendar_ranks)))
        view=bool(guild[2] in ("public","unlisted") or member)
        ranks=policy.authoritative_rank(db,gid,uid) if valid else None
        counts["legacy_members"]+=int(member)
        counts["without_rank_proof"]+=int(member and not ranks)
        counts["legacy_delegates"]+=int(delegate)
        def grant(key,minimum=1):
            return bool(ranks and all(values.get((r,key),0)>=minimum for r in ranks))
        def prior_grant(key,minimum=1):
            return bool(ranks and all(prior.get((r,key),0)>=minimum for r in ranks))
        def candidate(key):
            minimum=2 if key in policy.EVENT_WRITES or key in policy.SETTINGS_WRITES or key=="events_signup" else 1
            if key in policy.EVENT_WRITES:return grant("events_read") and grant(key,minimum)
            if key=="events_signup":return member and grant("events_read") and grant(key,2)
            if key in policy.SETTINGS_WRITES:return grant(key,minimum)
            if key=="discord_recipe":return member and grant(key) and grant("recipes_read")
            if key=="discord_reminders":return member and grant(key) and grant("events_read")
            if key=="characters_read":return view and grant("roster_read") and grant(key)
            return view and grant(key)
        states=[]
        for key,stats in settings_reads.items():
            before=bool(expected and view and prior_grant(key))
            after=bool(view and grant(key))
            if key=="events_visibility":
                before=before and bool(prior_grant("events_read"))
                after=after and grant("events_read")
            stats["before"]+=int(before)
            stats["after"]+=int(after)
            stats["gained"]+=int(after and not before)
            stats["lost"]+=int(before and not after)
            states.append(("settings_read:"+key,before,after))
        for key,stats in effects.items():
            minimum=2 if key in policy.EVENT_WRITES or key in policy.SETTINGS_WRITES or key=="events_signup" else 1
            if expected:
                before=bool(prior_grant(key,minimum))
                if key in policy.EVENT_WRITES:before=before and bool(prior_grant("events_read"))
                elif key=="events_signup":before=before and member and bool(prior_grant("events_read"))
                elif key=="discord_recipe":before=before and member and bool(prior_grant("recipes_read"))
                elif key=="discord_reminders":before=before and member and bool(prior_grant("events_read"))
                elif key=="characters_read":before=before and view and bool(prior_grant("roster_read"))
                elif key not in policy.SETTINGS_WRITES:before=before and view
            elif key in policy.EVENT_WRITES:before=delegate
            elif key=="events_signup":before=member
            elif key=="events_read":before=view
            elif key in flags:before=view and flags[key]
            elif key=="discord_reminders":before=member
            elif key=="discord_recipe":before=True  # legacy channel lookup is rank-unbound
            else:before=False
            after=candidate(key)
            stats["before"]+=int(before)
            stats["after"]+=int(after)
            stats["gained"]+=int(after and not before)
            stats["lost"]+=int(before and not after)
            states.append((key,before,after))
        counts["delegates_losing_write"]+=int(delegate and any(not candidate(k) for k in policy.EVENT_WRITES))
        account_states.append((uid,member,delegate,ranks,states))
    shared=db.execute("""SELECT count(*) FROM guild_keys WHERE guild_id=%s AND kind='calendar'
        AND revoked=0 AND closed=0 AND (expires IS NULL OR expires>%s)
        AND (max_uses IS NULL OR use_count<max_uses)""",(gid,now)).fetchone()[0]
    discord=db.execute("SELECT enabled,raid_channel,news_channel,recipe_channel,event_news,loot_news FROM discord_config WHERE guild_id=%s",(gid,)).fetchone()
    publication=dict(public_calendar=bool(guild[4] and guild[2] in ("public","unlisted")),
        shared_calendars=shared, discord_board=bool(discord and discord[0] and discord[1]),
        discord_news=bool(discord and discord[0] and discord[2] and (discord[4] or discord[5])),
        discord_recipes=bool(discord and discord[0] and discord[3]), legacy_publication_restored=False)
    publication.update(personal_guild_feeds=db.execute("SELECT count(*) FROM personal_feeds WHERE guild_id=%s",(gid,)).fetchone()[0],
        account_feeds=db.execute("""SELECT count(*) FROM account_calendars a WHERE EXISTS
            (SELECT 1 FROM character_claims c WHERE c.user_id=a.user_id AND c.guild_id=%s)""",(gid,)).fetchone()[0],
        tracked_raid_posts=db.execute("SELECT count(*) FROM discord_raid_posts WHERE guild_id=%s",(gid,)).fetchone()[0],
        reminder_opt_ins=db.execute("SELECT count(*) FROM discord_dm_preferences WHERE guild_id=%s AND enabled=1",(gid,)).fetchone()[0])
    result=dict(revision=expected,mode=mode,counts=counts,permissions=effects,settings_reads=settings_reads,publication=publication,
        blockers=blockers, matrix=encode(values), activation_authorized=False, roster_unavailable=not valid,
        scope="rank_and_legacy_permission_gates_not_live_feature_eligibility")
    state=fingerprint([context_rows(db,gid),encode(prior),account_states,result])
    return result,state

def serializer(secret):
    return URLSafeTimedSerializer(secret,salt="guildwatch-rank-policy-review-v1",
        signer_kwargs={"digest_method":hashlib.sha256})

def reviewed(db,gid,sid,secret,expected,values,mode="apply"):
    uid=actor(db,gid,sid)
    if mode=="rollback":
        values,kind=rollback_values(db,gid,expected)
    elif mode=="apply":kind=None
    else:raise ValueError("mode")
    result,state=report(db,gid,expected,values,mode)
    if kind:result["rollback_kind"]=kind
    token=serializer(secret).dumps(dict(gid=gid,uid=uid,session=fingerprint(sid),revision=expected,
        mode=mode,matrix=fingerprint(encode(values)),state=state))
    return result,token if not result["blockers"] else None

def commit_review(db,gid,sid,secret,expected,values,token,confirmation,mode="apply"):
    """Caller must also enforce the deployment activation/rollback lock."""
    begin_raid_write(db)
    if confirmation!=["1"] or not isinstance(token,str) or len(token)>2048:
        raise ValueError("confirmation required")
    uid=actor(db,gid,sid)
    if mode=="rollback":values,kind=rollback_values(db,gid,expected)
    elif mode!="apply":raise ValueError("mode")
    try:claim=serializer(secret).loads(token,max_age=TTL)
    except BadData as exc:raise ValueError("invalid or expired review") from exc
    result,state=report(db,gid,expected,values,mode)
    if result["blockers"]:raise RuntimeError("review blockers")
    if claim!=dict(gid=gid,uid=uid,session=fingerprint(sid),revision=expected,mode=mode,
            matrix=fingerprint(encode(values)),state=state):
        raise RuntimeError("review stale or mismatched")
    if mode=="apply":
        previous=encode(policy.matrix(db,gid)) if expected else []
        db.execute("""INSERT INTO rank_policy_rollback(guild_id,applied_revision,previous_revision,payload)
            VALUES (%s,%s,%s,%s) ON CONFLICT(guild_id) DO UPDATE SET
            applied_revision=excluded.applied_revision,previous_revision=excluded.previous_revision,payload=excluded.payload""",
            (gid,expected+1,expected,canonical(previous)))
    policy.save(db,gid,expected,values)
    if mode=="rollback":db.execute("DELETE FROM rank_policy_rollback WHERE guild_id=%s",(gid,))
    audit(db,uid,"rank.permissions."+("emergency_containment" if mode=="rollback" and kind=="emergency_deny_all" else "rollback" if mode=="rollback" else "reviewed_save"),gid)
    return expected+1
