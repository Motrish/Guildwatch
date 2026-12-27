"""Read-only, cached AH projections for the native Guildwatch portal.

Caller establishes a consistent authorized transaction; no vendor calls here.
No credential projections are returned to templates or JSON clients.
"""
from contextlib import contextmanager
from urllib.parse import urlsplit
from psycopg.rows import dict_row
from . import db, settings, compact
from .catalog import load_catalog, CATEGORY_LABELS
from .config import Settings
from .news import related_news

WIDGETS = {
    "ah_prices": "AH Preise Raidmats", "ah_intelligence": "Market Intelligence",
    "ah_report": "KI-Marktbericht", "ah_events": "Marktereignisse", "blueposts": "Blueposts",
}
PERIODS = (1, 7, 30, 90, 365)


@contextmanager
def rows(conn):
    previous = conn.row_factory
    try:
        conn.row_factory = dict_row
        yield conn
    finally:
        conn.row_factory = previous


def config(conn, realm, locale):
    if not settings.RUNTIME_READY or realm not in settings.MARKETS:
        return None
    active = settings.active_config(conn)
    if active is None or active[1]["realm"] != realm:
        return None
    value, _ = active
    return Settings(lambda: None, *settings.MARKETS[realm], item_locale=locale,
                    **{k: value[k] for k in settings.DEFAULT if k not in {"revision", "enabled"}})


def fresh(shot):
    return db.snapshot_fresh(shot)


def official_url(value):
    """Only links on the official sources, never arbitrary imported/AI URLs."""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.netloc in {
                "us.forums.blizzard.com", "worldofwarcraft.blizzard.com"}):
            return value
    except (ValueError, TypeError):
        pass
    return ""


def events(conn, s, limit=5):
    if not s.news_enabled:
        return []
    return conn.execute("""SELECT e.id,e.event_type,e.prediction,e.announced_at,
            e.effective_at,e.effective_confirmed,n.title,n.url
        FROM ah_events e JOIN ah_news n USING(source_key,revision)
        WHERE e.market=%s ORDER BY e.created_at DESC,e.id DESC LIMIT %s""",
        (s.market, limit)).fetchall()


def posts(conn, s, limit=5, relations=False):
    if not s.news_enabled:
        return []
    result = conn.execute("""SELECT * FROM (
        SELECT DISTINCT ON(source_key) source_key,revision,topic,title,url,published_at,observed_at
        FROM ah_news ORDER BY source_key,observed_at DESC,revision DESC
        ) latest ORDER BY published_at DESC,source_key LIMIT %s""", (limit,)).fetchall()
    if relations:
        links = related_news(conn, [(p["source_key"], p["revision"]) for p in result], all_revisions=True)
        for p in result:
            p["related"] = links.get((p["source_key"], p["revision"]), [])
    return result


def overview(conn, s, widgets=None, *, compact_market=False):
    """Load only the projections needed by visible widgets or the full AH page."""
    selected = set(WIDGETS) if widgets is None else set(widgets)
    result = dict(shot=None, rows=[], lookup={}, deals=[], alerts=[], events=[], posts=[],
                  report=None, fresh=False, ai_enabled=s.ai_enabled, news_enabled=s.news_enabled)
    with rows(conn):
        if selected & {"ah_prices", "ah_intelligence", "ah_report"}:
            shot, items = db.overview(conn, s, load_catalog())
            result.update(shot=shot, rows=items, lookup={r["item_id"]:r for r in items}, fresh=fresh(shot))
            if compact_market:
                compact.decorate(items, db.compact_history(conn, s, shot, result["lookup"]), result["fresh"])
                result["compact_filters"] = compact.filters(items, CATEGORY_LABELS)
                result["max_listings"] = max((r["compact_listings"] or 0 for r in items), default=0) or 1
            if result["fresh"]:
                result["deals"] = sorted((r for r in items if r["signal"]=="buy"), key=lambda r:r["delta"])
                result["alerts"] = sorted((r for r in items if r.get("cheap_units",0)>0),
                                           key=lambda r:r["cheap_units"], reverse=True)
        if "ah_report" in selected:
            result["report"] = db.latest_analysis(conn,s,"market","all")
            result["report_current"] = current_analysis(result["report"], result["shot"], s)
        if selected & {"ah_intelligence","ah_events"}:
            result["events"] = events(conn,s)
        if "blueposts" in selected:
            result["posts"] = posts(conn,s)
    return result


def current_analysis(report, shot, s):
    return bool(s.ai_enabled and report and fresh(shot) and report["snapshot_id"]==shot["id"]
                and report["provider"]==s.provider and report["model"]==s.model)


def filter_items(items, q, category):
    query=q[:100].casefold()
    return [r for r in items if compact.matches(r,category)
            and (not query or query==str(r["item_id"]) or any(query in (r.get(k) or "").casefold()
                  for k in ("name","name_en","name_de")))]


def item_detail(conn,s,item_id):
    catalog=load_catalog()
    if item_id not in catalog:
        return None
    with rows(conn):
        shot, items=db.overview(conn,s,catalog)
        lookup={r["item_id"]:r for r in items}
        row=lookup[item_id]
        analysis=db.latest_analysis(conn,s,"item",str(item_id))
        timing=db.timing_profile(conn,s,item_id)
        quotes={q["spell_id"]:q for q in row.get("craft_quotes",[])}
        recipes=[dict(definition=r,quote=quotes.get(r["spell_id"]),
                      materials=[(lookup[i["id"]],i["quantity"]) for i in r["ingredients"]])
                 for r in row.get("recipes",[])]
        linked=conn.execute("""SELECT id,event_type,prediction,announced_at FROM ah_events
          WHERE market=%s AND prediction->'items' @> %s::jsonb ORDER BY created_at DESC LIMIT 30""",
          (s.market,'[{"item_id":'+str(item_id)+'}]')).fetchall() if s.news_enabled else []
    return dict(shot=shot,fresh=fresh(shot),rows=[row],lookup=lookup,row=row,recipes=recipes,
                timing=timing,analysis=analysis,analysis_current=current_analysis(analysis,shot,s),
                linked=linked,ai_enabled=s.ai_enabled,news_enabled=s.news_enabled)


def event_detail(conn,s,event_id):
    if not s.news_enabled:
        return None
    with rows(conn):
        event=conn.execute("""SELECT e.*,n.title,n.url FROM ah_events e JOIN ah_news n
            USING(source_key,revision) WHERE e.id=%s AND e.market=%s""",(event_id,s.market)).fetchone()
        if event is None:
            return None
        checks=conn.execute("SELECT * FROM ah_event_checks WHERE event_id=%s ORDER BY due_at",(event_id,)).fetchall()
        shot,items=db.overview(conn,s,load_catalog())
        lookup={r["item_id"]:r for r in items}
        related=related_news(conn,[(event["source_key"],event["revision"])]).get((event["source_key"],event["revision"]),[])
    return dict(event=event,checks=checks,lookup=lookup,related=related,news_enabled=True,shot=shot,fresh=fresh(shot))


def history(conn,s,item_id,days):
    if item_id not in load_catalog() or days not in PERIODS:
        return None
    with rows(conn):
        return [{**r,"at":r["at"].isoformat()} for r in db.history(conn,s,item_id,days)]


def queue(conn,s,item_id):
    if not s.ai_enabled or item_id not in load_catalog():
        return False
    with rows(conn):
        shot, items=db.overview(conn,s,load_catalog())
        if not fresh(shot) or not any(r["item_id"]==item_id and r["market"] is not None for r in items):
            return False
        db.enqueue(conn,s,item_id,shot["id"])
    return True


def money(value):
    if value is None:
        return "—"
    sign="−" if value<0 else ""
    value=abs(value)
    return f"{sign}{value//10000}g {(value//100)%100:02d}s {value%100:02d}c"


def utc(value):
    return value.strftime("%d.%m.%Y %H:%M UTC") if value is not None else "—"
