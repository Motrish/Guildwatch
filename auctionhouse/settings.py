"""Administrative AH settings; no network on reads/saves, explicit two-stage basis activation."""
import json
import hashlib
import hmac
import time
import os
from .config import Settings

# Only the source project's documented market is currently supported. Never infer
# another house ID from the faction or region. Live index verification follows.
MARKETS = {"Forever:EU:PvE:Alliance": ("eu", 2, 111, "alliance")}
NAME = "auctionhouse_settings"
RECEIPT = "auctionhouse_activation_receipt"
PREFLIGHT_TTL = 600
DEFAULT = dict(revision=0, enabled=False, provider="none", model="", ai_key="", poll_minutes=30,
               ai_minutes=30, news_minutes=15, ai_daily_limit=120, news_enabled=False)
# Exact deployment opt-in is eligibility only, never activation.
RUNTIME_READY = os.environ.get("GUILDWATCH_AH_BASE_READY") == "1"
# Separate release required; only isolated feature-parity fixtures may patch this.
OPTIONAL_RUNTIME_READY = False


def load(db):
    row = db.execute("SELECT value FROM portal_config WHERE name=%s",(NAME,)).fetchone()
    if not row:
        return DEFAULT.copy()
    value = json.loads(row[0])
    if isinstance(value,dict) and set(value)==set(DEFAULT)-{"enabled"}:
        value["enabled"]=False
    if not isinstance(value,dict) or set(value)!=set(DEFAULT):
        raise ValueError("Invalid stored AH configuration")
    if type(value["revision"]) is not int or value["revision"]<1:
        raise ValueError("Invalid stored AH revision")
    validate(value)
    return value


def validate(value):
    # Use a fixed test identity to validate editable non-market fields. A real
    # identity is separately required to construct live settings.
    if type(value["enabled"]) is not bool:
        raise ValueError("Invalid activation state")
    Settings(lambda: None,"eu",2,111,"alliance", **{
        k:value[k] for k in DEFAULT if k not in {"revision","enabled"}
    })


def public(value,realm,blizzard_ready):
    market=MARKETS.get(realm)
    return {**{k:value[k] for k in DEFAULT if k!="ai_key"},
            "key_present":bool(value["ai_key"]), "blizzard_ready":blizzard_ready,
            "market":"%s:%s:%s" % market[:3] if market else "",
            "supported":bool(market), "runtime_ready":RUNTIME_READY}


def update(previous,submitted,*,reviewed=False):
    """Prepare a validated write; blank key retains only the same provider's key."""
    if submitted.get("revision")!=str(previous["revision"]):
        raise Conflict("AH configuration changed")
    enabled=submitted.get("enabled","0")
    if enabled not in ("0","","1"):
        raise ValueError("Invalid activation flag")
    if enabled=="1" and (not RUNTIME_READY or not reviewed):
        raise Conflict("AH activation is locked")
    provider=submitted.get("provider","")
    clear=submitted.get("clear_key")=="1"
    key=submitted.get("ai_key","")
    if clear and key:
        raise ValueError("Cannot clear and replace an API key at the same time")
    if provider=="none" and key:
        raise ValueError("Select an AI provider first")
    if clear or provider=="none":
        key=""
    elif not key and provider==previous["provider"]:
        key=previous["ai_key"]
    if key and (not key.isascii() or any(not 33<=ord(char)<=126 for char in key)):
        raise ValueError("Invalid AI API key")
    value=dict(revision=previous["revision"]+1,enabled=enabled=="1",provider=provider,
               model=submitted.get("model","").strip() if provider!="none" else "",
               ai_key=key, news_enabled=submitted.get("news_enabled")=="1")
    for field in ("poll_minutes","ai_minutes","news_minutes","ai_daily_limit"):
        value[field]=int(submitted.get(field,""))
    validate(value)
    return value


class Conflict(ValueError):
    pass


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def activation_context(db):
    """Same approved site, exact market and valid credential syntax; no network."""
    from blizzard_config import settings as blizzard_settings
    row=db.execute("""SELECT g.id,g.realm FROM guilds g
        JOIN portal_config p ON p.name='site_guild' AND p.value=g.id
        WHERE g.approved=1""").fetchone()
    if not row:
        return None,"site"
    guild,realm=row
    if realm not in MARKETS:
        return None,"market"
    if db.execute("SELECT 1 FROM disabled_modules WHERE guild_id=%s AND module='auctionhouse'",(guild,)).fetchone():
        return None,"module"
    try:
        cfg=blizzard_settings(db)
        client,secret=cfg["client"],cfg["secret"]
        if (not isinstance(client,str) or not 1<=len(client)<=256 or ":" in client
                or not isinstance(secret,str) or not 1<=len(secret)<=512
                or any(not 33<=ord(c)<=126 for c in client+secret)):
            return None,"blizzard"
    except (ValueError,TypeError,KeyError):
        return None,"blizzard"
    # Never project this context or its credential binding to a client.
    return dict(guild=guild,realm=realm,market=list(MARKETS[realm]),
                credentials=_digest([client,secret])),None


def receipt(value,context):
    """Persist only a digest of the exact authorized revision and target."""
    return _digest({"version":2,"scope":"basis","value":value,"context":context})


def active_config(db):
    """Fail closed on legacy enabled flags, invalid settings or changed context."""
    if not RUNTIME_READY:
        return None
    try:
        value=load(db)
        if not value["enabled"] or (not OPTIONAL_RUNTIME_READY and not _basis(value)):
            return None
        context,blocker=activation_context(db)
        if blocker:
            return None
        row=db.execute("SELECT value FROM portal_config WHERE name=%s",(RECEIPT,)).fetchone()
        if not row or not isinstance(row[0],str) or not hmac.compare_digest(row[0],receipt(value,context)):
            return None
        return value,context
    except (ValueError,TypeError,KeyError):
        return None


def _basis(value):
    return value["provider"]=="none" and not value["ai_key"] and not value["model"] and not value["news_enabled"]


def _review_token(value,context,sid,secret,stamp):
    key=secret.encode() if isinstance(secret,str) else secret
    payload=json.dumps(["ah-preflight-v2",sid,stamp,receipt(value,context)],separators=(",",":")).encode()
    return str(stamp)+"."+hmac.new(key,payload,hashlib.sha256).hexdigest()


def preflight(db,sid,secret,*,external_worker,now=None):
    """Read-only review of the saved settings and current target, not authorization."""
    value=load(db)
    context,blocker=activation_context(db)
    blockers=[]
    if not RUNTIME_READY: blockers.append("locked")
    if blocker: blockers.append(blocker)
    if not external_worker: blockers.append("worker")
    if value["enabled"]: blockers.append("enabled")
    if not _basis(value): blockers.append("options")
    token=""
    if not blockers and sid and secret:
        token=_review_token(value,context,sid,secret,int(time.time() if now is None else now))
    return dict(revision=value["revision"],blockers=blockers,token=token,
                active=bool(active_config(db)),activation_authorized=False)


def _verify_review(value,context,token,sid,secret,now):
    if not token or not sid or not secret or len(token)>100:
        return False
    try:
        stamp=int(token.split(".",1)[0])
        return (0<=now-stamp<=PREFLIGHT_TTL and
                hmac.compare_digest(token,_review_token(value,context,sid,secret,stamp)))
    except (ValueError,TypeError):
        return False


def save(db,submitted,*,sid=None,secret=None,external_worker=False,now=None):
    # Caller holds Guildwatch's transactional write lock and has revalidated
    # platform-admin authorization. Read-only preflight never writes a receipt.
    previous=load(db)
    enabling=submitted.get("enabled")=="1"
    if enabling and not RUNTIME_READY:
        raise Conflict("AH activation is locked")
    value=update(previous,submitted,reviewed=enabling)
    if enabling:
        context,blocker=activation_context(db)
        # Review only saved settings. A changed form must first be saved disabled,
        # then freshly reviewed. Optional services require a separate release.
        if (previous["enabled"] or blocker or not external_worker or not _basis(value)
                or any(value[k]!=previous[k] for k in DEFAULT if k not in {"revision","enabled"})
                or submitted.get("confirm_activation")!="auctionhouse"
                or not _verify_review(previous,context,submitted.get("preflight_token"),sid,secret,
                                      int(time.time() if now is None else now))):
            raise Conflict("AH preflight missing, stale or not eligible")
        db.execute("INSERT INTO portal_config(name,value) VALUES (%s,%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                   (RECEIPT,receipt(value,context)))
    else:
        db.execute("DELETE FROM portal_config WHERE name=%s",(RECEIPT,))
    db.execute("INSERT INTO portal_config(name,value) VALUES (%s,%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
               (NAME,json.dumps(value,separators=(",",":"))))
    return value["revision"]


def diagnostics(db,realm,blizzard_ready):
    """Safe projection; report actual cached values, never credentials."""
    value=load(db)
    result=public(value,realm,blizzard_ready)
    result["active"]=bool(active_config(db))
    market=result["market"]
    result.update(snapshot_count=0,last_snapshot=0,source_at=0,blueposts=0,events=0,pending=0,ai_used=0,tasks=[],worker_jobs=[])
    if market:
        row=db.execute("SELECT count(*),max(observed_at) FROM ah_snapshots WHERE market=%s",(market,)).fetchone()
        result["snapshot_count"]=row[0]
        if row[1]:
            result["last_snapshot"]=int(row[1].timestamp())
            source=db.execute("SELECT source_at FROM ah_snapshots WHERE market=%s ORDER BY observed_at DESC,id DESC LIMIT 1",(market,)).fetchone()
            result["source_at"]=int(source[0].timestamp()) if source and source[0] else 0
        result["events"]=db.execute("SELECT count(*) FROM ah_events WHERE market=%s",(market,)).fetchone()[0]
        result["pending"]=db.execute("SELECT count(*) FROM ah_item_jobs WHERE market=%s AND state='pending'",(market,)).fetchone()[0]
        task_names=set(("capture","market_ai","news","event_classification","event_checks","item_ai","item_names","item_visuals"))
        for name,status,attempt,success in db.execute("SELECT name,status,last_attempt,last_success FROM ah_tasks WHERE market=%s ORDER BY name",(market,)):
            if name in task_names:
                result["tasks"].append(dict(name=name,status=status if status in {"ok","error","deferred"} else "unknown",
                                             last_attempt=int(attempt.timestamp()),last_success=int(success.timestamp()) if success else 0))
        if db.execute("SELECT to_regclass('worker_jobs')").fetchone()[0] is not None:
            from worker_jobs import AH_JOBS
            result["worker_jobs"]=[dict(name=name,next_run=next_run,last_success=success) for name,next_run,success in
                                   db.execute("SELECT name,next_run,last_success FROM worker_jobs ORDER BY name") if name in AH_JOBS]
    result["blueposts"]=db.execute("SELECT count(DISTINCT source_key) FROM ah_news").fetchone()[0]
    used=db.execute("SELECT calls FROM ah_ai_usage WHERE day=(now() AT TIME ZONE 'UTC')::date").fetchone()
    result["ai_used"]=used[0] if used else 0
    return result
