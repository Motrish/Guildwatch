from database import execute_portable, execute_many, begin_raid_write, named_rows, raid_write_lock, table_exists, json_array_select, database_errors
"""Read-only comparison of retained Armory observations, not loot events."""
import json
import os
import time

SCHEMA="""
CREATE TABLE IF NOT EXISTS armory_stat_samples(
 region TEXT NOT NULL,slug TEXT NOT NULL,fetched INTEGER NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(region,slug,fetched)
);
CREATE INDEX IF NOT EXISTS armory_stat_samples_fetched ON armory_stat_samples(fetched);
"""
def bounded(name,default,low,high):
    try:return max(low,min(high,int(os.environ.get(name,str(default)))))
    except ValueError:return default

def limits():
    return (bounded("GUILDWATCH_HISTORY_DAYS",90,7,365),
            bounded("GUILDWATCH_HISTORY_GEAR_ROWS",20000,1000,100000),
            bounded("GUILDWATCH_HISTORY_STAT_ROWS",10000,1000,100000))

def record_stats(db,region,slug,stamp,rows):
    if not rows:return
    raid_write_lock(db)
    payload=json.dumps(rows,ensure_ascii=False,allow_nan=False)
    if len(payload.encode())>256*1024:return
    execute_portable(db,"INSERT INTO armory_stat_samples VALUES (?,?,?,?) ON CONFLICT(region,slug,fetched) DO NOTHING",(region,slug,stamp,payload))
    days,_,maximum=limits()
    execute_portable(db,"DELETE FROM armory_stat_samples WHERE fetched<?",(int(time.time())-days*86400,))
    execute_portable(db,"DELETE FROM armory_stat_samples WHERE (region,slug,fetched) IN (SELECT region,slug,fetched FROM armory_stat_samples ORDER BY fetched DESC,region,slug,fetched LIMIT 2147483647 OFFSET ?)",(maximum,))

def observations(db,key,kind):
    # Literal table identifiers only. Legacy daily rows have no exact timestamp.
    if kind=="gear":table,legacy="armory_gear_samples","armory_history"
    elif kind=="stats":table,legacy="armory_stat_samples","armory_stat_history"
    else:raise ValueError("unknown history")
    days,_,_=limits()
    since=int(time.time())-days*86400
    rows=execute_portable(db,f"""SELECT fetched,payload,0 FROM {table} WHERE region=? AND slug=? AND fetched>=?
      UNION ALL SELECT day*86400,payload,1 FROM {legacy} WHERE region=? AND slug=? AND day>=?
      AND day<COALESCE((SELECT min(fetched)/86400 FROM {table} WHERE region=? AND slug=?),9999999)
      ORDER BY 1 DESC LIMIT 200""",(*key,since,*key,since//86400,*key)).fetchall()
    return [(stamp,json.loads(payload),bool(legacy)) for stamp,payload,legacy in reversed(rows)]

def gear_changes(rows):
    result=[];prev={};seen=set();last=None
    for stamp,items,legacy in rows:
        current={i.get("slotType") or i.get("slot"):i for i in items if i.get("slotType") or i.get("slot")}
        ids={i["id"] for i in current.values()}
        changes=[]
        for slot in sorted(set(current)|set(prev)):
            before,after=prev.get(slot),current.get(slot)
            if before and after and before["id"]==after["id"]:continue
            if last is None:kind="baseline"
            elif not after:kind="absent"
            elif after["id"] in seen:kind="known"
            else:kind="new"
            changes.append(dict(slot=slot,before=before,after=after,kind=kind))
        result.append(dict(stamp=stamp,legacy=legacy,initial=last is None,gap=bool(last is not None and stamp-last>86400),changes=changes))
        prev=current;seen.update(ids);last=stamp
    return list(reversed(result))

def stat_changes(rows):
    result=[];prev={};last=None
    for stamp,values,legacy in rows:
        current={i.get("key") or i["name"]:i for i in values if i.get("name")}
        values=[dict(name=i["name"],value=i["value"],previous=prev.get(k,{}).get("value")) for k,i in current.items()]
        result.append(dict(stamp=stamp,legacy=legacy,gap=bool(last is not None and stamp-last>86400),rows=values))
        prev=current;last=stamp
    return list(reversed(result))

def compare(connect,realm,name):
    from armory_v2 import identity
    key=identity(realm,name)
    if not key:return [],[]
    with connect() as db:
        return gear_changes(observations(db,key,"gear")),stat_changes(observations(db,key,"stats"))
