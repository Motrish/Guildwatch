"""Immutable predictions and persistent event-study checkpoints."""
from datetime import timedelta
from psycopg.types.json import Jsonb
from .db import connect,now,event_memory
from .news import timestamp,reconcile_news
from .ai import ask,clean_text
from .statistics import change

TYPES={"raid","drop_rate","recipe","class_balance","consumable","content","other"}
STAGES_ANN={"announcement_before":-1,"announcement_1h":1,"announcement_6h":6,"announcement_24h":24}
STAGES_EFFECT={"effective_before":-1,"effective_1h":1,"effective_6h":6,"effective_24h":24,"effective_72h":72,"effective_7d":168}

def checkpoint_plan(announced,effective=None,confirmed=False):
    stages={k:announced+timedelta(hours=v) for k,v in STAGES_ANN.items()}
    if effective and confirmed:
        stages.update({k:effective+timedelta(hours=v) for k,v in STAGES_EFFECT.items()})
    return stages

def classify(raw,body,catalog):
    if raw.get("relevant") is not True:
        return None
    kind=raw.get("event_type")
    if kind not in TYPES or not isinstance(raw.get("items"),list):
        raise ValueError("Invalid event classification")
    ids=[]
    for item in raw["items"]:
        if type(item) is int and item in catalog and item not in ids:
            ids.append(item)
    if not ids:
        return None
    evidence=clean_text(raw.get("evidence"),1000)
    if not evidence or evidence not in body:
        raise ValueError("Event evidence not in source")
    effective=None
    confirmed=False
    if isinstance(raw.get("effective_at"),str) and raw.get("effective_at"):
        effective=timestamp(raw["effective_at"])
        # A proposed date is never an enacted change. Exact time must be supported by evidence.
        confirmed=raw.get("effective_confirmed") is True and effective<=now() and raw["effective_at"] in evidence
    return {"event_type":kind,"ids":ids[:30],"evidence":evidence,"effective_at":effective,"confirmed":confirmed}

def process_news(s,catalog):
    if not s.ai_enabled:
        return
    with connect(s) as c:
        reconcile_news(c)
        posts=c.execute("""SELECT n.*,d.novel_body,d.relations FROM ah_news n JOIN ah_news_deltas d USING(source_key,revision) WHERE NOT EXISTS(SELECT 1 FROM ah_news_reviews r
            WHERE r.market=%s AND r.source_key=n.source_key AND r.revision=n.revision)
            ORDER BY n.observed_at,n.published_at,n.source_key,n.revision LIMIT 3""",(s.market,)).fetchall()
    for post in posts:
        stripped={k:post[k] for k in ("title","body","url","published_at")}
        stripped["body"]=post["novel_body"]
        if not stripped["body"].strip():
            with connect(s) as c:
                c.execute("INSERT INTO ah_news_reviews(market,source_key,revision,payload) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                          (s.market,post["source_key"],post["revision"],Jsonb({"relevant":False,"duplicate":True,"relations":post["relations"]})))
            continue
        task=("Classify only the new statements against the catalog; previously published lines were removed.  Return {relevant:boolean,event_type:'raid'|'drop_rate'|'recipe'|"
              "'class_balance'|'consumable'|'content'|'other',items:[integer],evidence:string,effective_at:string|null,"
              "effective_confirmed:boolean}. Evidence must be exact substring of article. "
              "effective_at must be explicit ISO UTC date AND time; null for date-only, speculative or unknown. "
              "effective_confirmed true only when the text explicitly confirms the exact change has gone live at that time. "
              "Ignore unconfirmed player comments. Do not invent dates.")
        raw=ask(s,task,{"article":stripped,"catalog":[{"id":i,"name":v["name"],"name_de":v.get("name_de")} for i,v in catalog.items()]})
        spec=classify(raw,stripped["body"],catalog)
        if spec is None:
            with connect(s) as c:
                c.execute("INSERT INTO ah_news_reviews(market,source_key,revision,payload) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                          (s.market,post["source_key"],post["revision"],Jsonb({"relevant":False})))
            continue
        with connect(s) as c:
            memory=event_memory(c,s,spec["event_type"],spec["ids"])
            historical={i:window(c,s,i,post["published_at"],before=True) for i in spec["ids"]}
        answer=ask(s,"Predict direction, not certainty. Return {summary:string,items:[{item_id:integer,direction:'up'|'down'|'flat'|'unknown',percent:number|null,reason:string}]}. "
                   "Use only known IDs. Do not report a number without enough evidence. Similar events include no-effect observations.",
                   {"article":stripped,"historical_market":historical,"related_completed_events":memory,
                    "event_type":spec["event_type"],"item_ids":spec["ids"]})
        if not isinstance(answer.get("items"),list):
            raise ValueError("Missing event predictions")
        items=[]
        seen=set()
        for item in answer["items"]:
            ident=item.get("item_id")
            if type(ident) is not int or ident not in spec["ids"] or ident in seen:
                continue
            direction=item.get("direction")
            if direction not in {"up","down","flat","unknown"}:
                direction="unknown"
            percent=item.get("percent")
            if type(percent) not in {int,float} or not -100<=percent<=1000 or not historical[ident]["samples"]:
                percent=None
            items.append({"item_id":ident,"direction":direction,"percent":percent,"reason":clean_text(item.get("reason"),600)})
            seen.add(ident)
        for ident in spec["ids"]:
            if ident not in seen:
                items.append({"item_id":ident,"direction":"unknown","percent":None,"reason":"Keine belastbare Prognose"})
        pred={"summary":clean_text(answer.get("summary")),"items":items,"evidence":spec["evidence"],"similar_events":len(memory),
              "prediction_delayed":post["published_at"]<now()-timedelta(hours=1)}
        with connect(s) as c:
            event=c.execute("""INSERT INTO ah_events(market,source_key,revision,topic,event_type,announced_at,effective_at,effective_confirmed,prediction,provider,model)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                (s.market,post["source_key"],post["revision"],post["topic"],spec["event_type"],post["published_at"],spec["effective_at"],spec["confirmed"],Jsonb(pred),s.provider,s.model)).fetchone()
            if event:
                for stage,due_at in checkpoint_plan(post["published_at"],spec["effective_at"],spec["confirmed"]).items():
                    c.execute("INSERT INTO ah_event_checks(event_id,stage,due_at) VALUES(%s,%s,%s)",(event["id"],stage,due_at))
            c.execute("INSERT INTO ah_news_reviews(market,source_key,revision,payload) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                      (s.market,post["source_key"],post["revision"],Jsonb({"relevant":True,"event_type":spec["event_type"]})))

def window(c,s,item_id,anchor,before=False,not_before=None):
    # All windows terminate at the historical checkpoint. No look-ahead; no future samples.
    hours=24 if before else 3
    return c.execute("""SELECT count(p.market) AS samples,
        percentile_disc(0.5) WITHIN GROUP(ORDER BY p.market) FILTER(WHERE p.market IS NOT NULL) AS price,
        round(avg(p.units))::bigint AS units
        FROM ah_prices p JOIN ah_snapshots h ON h.id=p.snapshot_id WHERE h.market=%s AND p.item_id=%s
        AND h.observed_at >= GREATEST(%s-(%s*interval '1 hour'),COALESCE(%s::timestamptz,'-infinity'::timestamptz)) AND h.observed_at<%s
        AND h.source_at BETWEEN h.observed_at-interval '2 hours' AND h.observed_at+interval '5 minutes'""",
        (s.market,item_id,anchor,hours,not_before,anchor)).fetchone()

def compute_check(c,s,event):
    stage=event["stage"]
    effective=stage.startswith("effective")
    anchor=event["effective_at"] if effective else event["announced_at"]
    results=[]
    for item in event["prediction"]["items"]:
        ident=item["item_id"]
        # Pre-activation is distinct from pre-announcement; retain both reference windows.
        baseline=window(c,s,ident,anchor,before=True)
        before_post=window(c,s,ident,event["announced_at"],before=True)
        current=window(c,s,ident,event["due_at"],before=False,not_before=None if stage.endswith("before") else anchor)
        delta=change(current["price"],baseline["price"]) if min(current["samples"],baseline["samples"])>=2 else None
        total_delta=change(current["price"],before_post["price"]) if min(current["samples"],before_post["samples"])>=2 else None
        if total_delta is None or stage.endswith("before"):
            outcome="unknown"
        else:
            outcome="up" if total_delta>3 else "down" if total_delta<-3 else "flat"
        results.append({"item_id":ident,"baseline":baseline,"before_announcement":before_post,"observed":current,
                        "change_from_stage_baseline":delta,"change_from_announcement":total_delta,
                        "direction":outcome,"predicted_direction":item["direction"],
                        "correct_direction":None if outcome=="unknown" or item["direction"]=="unknown" or event["prediction"].get("prediction_delayed") else outcome==item["direction"],
                        "forecast_error_pp":None if total_delta is None or item["percent"] is None or stage.endswith("before") or event["prediction"].get("prediction_delayed") else round(total_delta-item["percent"],2)})
    return {"items":results,"stage":stage,"caveat":"Angebotspreise, keine Verkäufe. Zeitliche Korrelation ist kein Kausalitätsnachweis."}

def process_checks(s):
    with connect(s) as c:
        checks=c.execute("""SELECT e.*,ch.stage,ch.due_at FROM ah_event_checks ch JOIN ah_events e ON e.id=ch.event_id
            WHERE e.market=%s AND ch.completed_at IS NULL AND ch.due_at<=now() ORDER BY ch.due_at LIMIT 30""",(s.market,)).fetchall()
        for event in checks:
            result=compute_check(c,s,event)
            c.execute("UPDATE ah_event_checks SET result=%s,completed_at=now() WHERE event_id=%s AND stage=%s AND completed_at IS NULL",
                      (Jsonb(result),event["id"],event["stage"]))
    if not s.ai_enabled:
        return
    with connect(s) as c:
        reviews=c.execute("""SELECT e.id,e.prediction,ch.stage,ch.result FROM ah_events e JOIN ah_event_checks ch ON e.id=ch.event_id
           WHERE e.market=%s AND ch.completed_at IS NOT NULL AND ch.ai_review IS NULL ORDER BY ch.due_at LIMIT 3""",(s.market,)).fetchall()
    for entry in reviews:
        reply=ask(s,"Return {summary:string,lesson:string}; compare original prediction with measured results, identify missing data and possible confounders. Do not assert causality.",entry)
        review={"summary":clean_text(reply.get("summary")),"lesson":clean_text(reply.get("lesson"))}
        with connect(s) as c:
            c.execute("UPDATE ah_event_checks SET ai_review=%s,review_provider=%s,review_model=%s WHERE event_id=%s AND stage=%s AND ai_review IS NULL",
                      (Jsonb(review),s.provider,s.model,entry["id"],entry["stage"]))
