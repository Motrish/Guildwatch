"""Synthetic SQLite workload; never opens an existing database."""
import argparse
import concurrent.futures
import json
import platform
import sqlite3
import statistics
import tempfile
import time
from contextlib import closing
from pathlib import Path

def summarize(samples):
    ordered=sorted(samples)
    return {"count":len(ordered),"p50_ms":round(statistics.median(ordered),3),
            "p95_ms":round(ordered[max(0,(95*len(ordered)+99)//100-1)],3)}

def run(members=500, events=100, operations=100, wal=False):
    if not 1<=members<=5000 or not 1<=events<=500 or not 1<=operations<=10000:
        raise ValueError("Synthetic workload out of range")
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"benchmark.db"
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode="+("WAL" if wal else "DELETE"))
            db.executescript("""
            CREATE TABLE event_signups(guild_id TEXT,event_id TEXT,user_id INTEGER,
              character_key TEXT,name TEXT,role TEXT,status INTEGER,spec TEXT,
              PRIMARY KEY(guild_id,event_id,user_id));
            CREATE TABLE cache(id INTEGER PRIMARY KEY,payload TEXT);
            CREATE TABLE history(user_id INTEGER,stamp INTEGER,payload TEXT,PRIMARY KEY(user_id,stamp));
            """)
            db.executemany("INSERT INTO event_signups VALUES ('g',?,?,?,?,?,?,?)",
                ((str(e),u,str(u),"Fixture","D",6,"") for e in range(events) for u in range(min(members,40))))
            db.executemany("INSERT INTO cache VALUES (?,?)",((u,"x"*2048) for u in range(members)))
            db.executemany("INSERT INTO history VALUES (?,?,?)",((u,s,"x"*512) for u in range(members) for s in range(90)))
            db.commit()
        def worker(kind):
            samples=[]
            with closing(sqlite3.connect(path,timeout=15)) as db:
                for i in range(operations):
                    start=time.perf_counter()
                    if kind=="read":
                        db.execute("SELECT * FROM event_signups WHERE guild_id=? AND event_id=?",("g",str(i%events))).fetchall()
                    elif kind=="cache":
                        db.execute("SELECT payload FROM cache WHERE id=?",(i%members,)).fetchone()
                        db.execute("SELECT payload FROM history WHERE user_id=? ORDER BY stamp DESC LIMIT 10",(i%members,)).fetchall()
                    else:
                        with db:
                            db.execute("BEGIN IMMEDIATE")
                            db.execute("UPDATE event_signups SET status=? WHERE guild_id=? AND event_id=? AND user_id=?",(6 if i%2 else 5,"g",str(i%events),i%min(members,40)))
                    samples.append((time.perf_counter()-start)*1000)
            return kind,samples
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            batches=list(pool.map(worker,["read","cache","web-write","bot-write"]))
        backup=Path(tmp)/"backup.db"
        restored=Path(tmp)/"restored.db"
        def copy(src,dst):
            start=time.perf_counter()
            with closing(sqlite3.connect(src)) as a, closing(sqlite3.connect(dst)) as b:
                a.backup(b)
                assert b.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            return round((time.perf_counter()-start)*1000,3)
        backup_ms=copy(path,backup)
        restore_ms=copy(backup,restored)
        return {"platform":platform.platform(),"processor":platform.processor(),"sqlite":sqlite3.sqlite_version,
                "members":members,"events":events,"operations_per_worker":operations,"journal":"WAL" if wal else "DELETE",
                "database_bytes":path.stat().st_size,"backup_ms":backup_ms,"restore_ms":restore_ms,
                "workloads":{kind:summarize(samples) for kind,samples in batches}}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--members",type=int,default=500)
    p.add_argument("--events",type=int,default=100)
    p.add_argument("--operations",type=int,default=100)
    p.add_argument("--wal",action="store_true")
    args=p.parse_args()
    print(json.dumps(run(args.members,args.events,args.operations,args.wal),indent=2))
