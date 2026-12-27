from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from .statistics import aggregate,fingerprint,signal,change
from .catalog import present_catalog
from .crafting import quotes,comparison,recipe_signature
from .item_visuals import safe_icon_url

UTC=timezone.utc

def now():
    return datetime.now(UTC)


def verified_at_observation(observed_at,source_at):
    return bool(observed_at is not None and source_at is not None and
                observed_at-timedelta(hours=2)<=source_at<=observed_at+timedelta(minutes=5))


def snapshot_fresh(shot,current=None):
    """Unknown/stale/future source times cannot authorize current recommendations."""
    current=current or now()
    if not shot or not verified_at_observation(shot["observed_at"],shot["source_at"]):
        return False
    return all(current-timedelta(hours=2)<=value<=current+timedelta(minutes=5)
               for value in (shot["observed_at"],shot["source_at"]))

@contextmanager
def connect(s):
    """Reuse the Guildwatch pool, without leaking a dict row factory to other modules."""
    with s.connect_factory() as conn:
        original = conn.row_factory
        try:
            conn.row_factory = dict_row
            yield conn
        finally:
            conn.row_factory = original

def latest(c,market):
    return c.execute("SELECT * FROM ah_snapshots WHERE market=%s ORDER BY observed_at DESC,id DESC LIMIT 1",(market,)).fetchone()

def save_snapshot(s,offers,catalog,source_at,observed_at=None):
    observed_at=observed_at or now()
    if source_at and source_at>observed_at+timedelta(minutes=5):
        raise ValueError("Invalid future source timestamp")
    digest=fingerprint(offers)
    with connect(s) as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("guildwatch:ah:capture:"+s.market,))
        previous=latest(c,s.market)
        if previous and previous["source_at"] is not None and source_at is not None and source_at<previous["source_at"]:
            return None
        # Identical content is normally deduplicated. A verified newer export may
        # recover a previously unverified/stale observation without waiting for
        # prices to change; the source clock must actually advance.
        recovered=bool(previous and verified_at_observation(observed_at,source_at) and
                       not snapshot_fresh(previous,observed_at) and
                       (previous["source_at"] is None or source_at>previous["source_at"]))
        if previous and previous["fingerprint"]==digest and not recovered:
            saved={r["item_id"] for r in c.execute("SELECT item_id FROM ah_prices WHERE snapshot_id=%s",(previous["id"],))}
            signatures={r["item_id"]:r["recipe_signature"] for r in c.execute("SELECT item_id,recipe_signature FROM ah_recipe_quotes WHERE snapshot_id=%s",(previous["id"],))}
            if set(catalog)<=saved and all(signatures.get(i)==recipe_signature(entry) for i,entry in catalog.items() if entry.get("recipes")):
                return None
        sid=c.execute("INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint) VALUES(%s,%s,%s,%s) RETURNING id",
                      (s.market,observed_at,source_at,digest)).fetchone()["id"]
        rows=aggregate(offers,catalog)
        with c.cursor() as cur:
            cur.executemany("""INSERT INTO ah_prices(snapshot_id,item_id,units,listings,minimum,market,maximum,mad,p10,p90,cheap_units,depth20)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                [(sid,i,*(r[k] for k in ("units","listings","minimum","market","maximum","mad","p10","p90","cheap_units","depth20"))) for i,r in rows.items()])
            cur.executemany("INSERT INTO ah_recipe_quotes(snapshot_id,item_id,recipe_signature,variants) VALUES(%s,%s,%s,%s)",
                            [(sid,i,recipe_signature(catalog[i]),Jsonb(variants)) for i,variants in quotes(offers,catalog).items()])
        return sid

def localized_catalog(c,s,catalog):
    names=c.execute("SELECT item_id,name FROM ah_item_metadata WHERE region=%s AND locale=%s AND name IS NOT NULL",
                    (s.region,s.item_locale)).fetchall()
    result=present_catalog(catalog,s.item_locale,{r["item_id"]:r["name"] for r in names})
    visuals=c.execute("SELECT item_id,icon_url,tooltip FROM ah_item_visual_metadata WHERE region=%s AND locale=%s",(s.region,s.item_locale)).fetchall()
    for row in visuals:
        if row["item_id"] in result:
            entry=result[row["item_id"]]
            blizzard_icon=safe_icon_url(row["icon_url"])
            # The pinned, ID-verified Forever graphic is available from the first render.
            # A separately verified Blizzard image is an alternative if the CDN is unavailable.
            if entry.get("icon_url"):
                entry["icon_fallback_url"]=blizzard_icon
            else:
                entry["icon_url"]=blizzard_icon
            entry["tooltip"]=row["tooltip"]
    return result

def overview(c,s,catalog):
    catalog=localized_catalog(c,s,catalog)
    shot=latest(c,s.market)
    if not shot:
        return None,[{**v,"item_id":i,"market":None,"minimum":None,"units":0,"samples":0,"signal":"insufficient","delta":None,**comparison(v)} for i,v in catalog.items()]
    rows=c.execute("""SELECT p.*, hist.reference, hist.samples FROM ah_prices p
        LEFT JOIN LATERAL (
          SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY q.market) AS reference, count(q.market) AS samples
          FROM ah_prices q JOIN ah_snapshots h ON h.id=q.snapshot_id
          WHERE q.item_id=p.item_id AND q.market IS NOT NULL AND h.market=%s
            AND h.observed_at >= %s - interval '7 days' AND h.id<>%s AND h.observed_at<=%s
            AND h.source_at BETWEEN h.observed_at-interval '2 hours' AND h.observed_at+interval '5 minutes'
        ) hist ON true WHERE p.snapshot_id=%s""",(s.market,shot["observed_at"],shot["id"],shot["observed_at"],shot["id"])).fetchall()
    stored_quotes={r["item_id"]:r for r in c.execute("SELECT item_id,recipe_signature,variants FROM ah_recipe_quotes WHERE snapshot_id=%s",(shot["id"],))}
    result=[]
    saved={r["item_id"]:r for r in rows}
    for i,entry in catalog.items():
        row={**entry,**saved.get(i,{"item_id":i,"market":None,"minimum":None,"units":0,"samples":0})}
        row["signal"]=signal(row) if snapshot_fresh(shot) else "insufficient"
        row["delta"]=change(row["market"],row.get("reference"))
        quote=stored_quotes.get(i)
        variants=quote["variants"] if quote and quote["recipe_signature"]==recipe_signature(entry) else None
        row.update(comparison(entry,variants,row.get("minimum")))
        result.append(row)
    return shot,result

def compact_history(c, s, shot, item_ids):
    """One bounded, verified, same-market read of rolling daily price buckets."""
    if not shot or not item_ids:
        return {}
    at = shot["observed_at"]
    # Buckets 0..6: each represents the 24h immediately preceding its
    # right edge, including the latest observation. No future/invalid source.
    rows = c.execute("""SELECT p.item_id,
        floor(extract(epoch FROM (%s::timestamptz-h.observed_at))/86400)::int AS bucket,
        percentile_disc(0.5) WITHIN GROUP (ORDER BY p.market) AS market
        FROM ah_prices p JOIN ah_snapshots h ON h.id=p.snapshot_id
        WHERE h.market=%s AND p.item_id=ANY(%s) AND p.market IS NOT NULL
          AND h.observed_at>%s - interval '168 hours' AND h.observed_at<=%s
          AND h.source_at BETWEEN h.observed_at-interval '2 hours' AND h.observed_at+interval '5 minutes'
        GROUP BY p.item_id,bucket""", (at,s.market,list(item_ids),at,at)).fetchall()
    result = {}
    for row in rows:
        result.setdefault(row["item_id"], [None]*7)[6-row["bucket"]] = row["market"]
    return result


def history(c,s,item_id,days):
    bucket="15 minutes" if days<=7 else "1 hour" if days<=90 else "1 day"
    return c.execute("""SELECT date_bin(%s::interval,h.observed_at,'2000-01-01'::timestamptz) AS at,
       percentile_disc(0.5) WITHIN GROUP(ORDER BY p.market) FILTER(WHERE p.market IS NOT NULL) AS market,
       min(p.minimum) AS minimum, round(avg(p.units))::bigint AS units
       FROM ah_prices p JOIN ah_snapshots h ON h.id=p.snapshot_id
       WHERE h.market=%s AND p.item_id=%s AND h.observed_at>=now()-(%s*interval '1 day')
       GROUP BY 1 ORDER BY 1""",(bucket,s.market,item_id,days)).fetchall()

def record_task(c,s,name,status,detail):
    c.execute("""INSERT INTO ah_tasks(market,name,last_attempt,last_success,status,detail)
       VALUES(%s,%s,now(),CASE WHEN %s='ok' THEN now() END,%s,%s)
       ON CONFLICT(market,name) DO UPDATE SET last_attempt=now(),
       last_success=COALESCE(excluded.last_success,ah_tasks.last_success),status=excluded.status,detail=excluded.detail""",
       (s.market,name,status,status,detail[:300]))

def due(s,name,minutes):
    with connect(s) as c:
        row=c.execute("SELECT last_attempt FROM ah_tasks WHERE market=%s AND name=%s",(s.market,name)).fetchone()
        return row is None or row["last_attempt"]<=now()-timedelta(minutes=minutes)

def spend(s):
    with connect(s) as c:
        row=c.execute("""INSERT INTO ah_ai_usage(day,calls) VALUES((now() AT TIME ZONE 'UTC')::date,1)
          ON CONFLICT(day) DO UPDATE SET calls=ah_ai_usage.calls+1 WHERE ah_ai_usage.calls<%s RETURNING calls""",
            (s.ai_daily_limit,)).fetchone()
        return bool(row)

def latest_analysis(c,s,kind,target):
    return c.execute("""SELECT * FROM ah_analyses WHERE market=%s AND kind=%s AND target=%s
      ORDER BY created_at DESC LIMIT 1""",(s.market,kind,target)).fetchone()

def analysis_exists(c,s,kind,target,sid):
    return c.execute("SELECT 1 FROM ah_analyses WHERE market=%s AND kind=%s AND target=%s AND snapshot_id=%s AND provider=%s AND model=%s",
                     (s.market,kind,target,sid,s.provider,s.model)).fetchone() is not None

def store_analysis(c,s,kind,target,sid,payload):
    c.execute("""INSERT INTO ah_analyses(market,kind,target,snapshot_id,provider,model,payload)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (s.market,kind,target,sid,s.provider,s.model,Jsonb(payload)))

def enqueue(c,s,item_id,sid):
    if analysis_exists(c,s,"item",str(item_id),sid):
        return False
    c.execute("""INSERT INTO ah_item_jobs(market,item_id,snapshot_id,provider,model) VALUES(%s,%s,%s,%s,%s)
         ON CONFLICT DO NOTHING""",(s.market,item_id,sid,s.provider,s.model))
    return True

def task_list(c,s):
    return c.execute("SELECT * FROM ah_tasks WHERE market=%s ORDER BY name",(s.market,)).fetchall()

def event_memory(c,s,event_type,ids):
    # Completed outcomes only, within the same market; include no-effect observations.
    rows=c.execute("""SELECT e.event_type,e.prediction,e.announced_at,ch.result,ch.ai_review,
        ch.review_provider,ch.review_model FROM ah_events e JOIN ah_event_checks ch ON e.id=ch.event_id
        WHERE e.market=%s AND e.event_type=%s AND ch.stage='effective_7d' AND ch.completed_at IS NOT NULL
        ORDER BY e.announced_at DESC LIMIT 60""",(s.market,event_type)).fetchall()
    requested=set(ids)
    rows=[r for r in rows if any(i.get("direction") in {"up","down","flat"} for i in r["result"]["items"])]
    ranked=sorted(rows,key=lambda r: len(requested & {i["item_id"] for i in r["prediction"]["items"]}),reverse=True)
    return ranked[:5]

def timing_profile(c,s,item_id):
    """Time-of-week medians require evidence from at least two local calendar weeks."""
    return c.execute("""WITH slots AS (
      SELECT p.market, h.observed_at AT TIME ZONE 'Europe/Berlin' AS local_time
      FROM ah_prices p JOIN ah_snapshots h ON h.id=p.snapshot_id
      WHERE h.market=%s AND p.item_id=%s AND p.market IS NOT NULL AND p.units>=10
        AND h.observed_at>=now()-interval '8 weeks'
        AND h.source_at BETWEEN h.observed_at-interval '2 hours' AND h.observed_at+interval '5 minutes'
    ) SELECT extract(isodow FROM local_time)::int AS weekday,
      (extract(hour FROM local_time)::int/4)*4 AS hour_from,
      percentile_disc(.5) WITHIN GROUP (ORDER BY market) AS median_price,
      count(*) AS samples,count(DISTINCT date_trunc('week',local_time)) AS weeks
      FROM slots GROUP BY 1,2 HAVING count(*)>=4 AND count(DISTINCT date_trunc('week',local_time))>=2
      ORDER BY median_price, samples DESC LIMIT 5""",(s.market,item_id)).fetchall()
