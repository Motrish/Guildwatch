"""Offline calendar projection on a disposable SQLite copy. No cutover."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def project(db):
    if db.in_transaction:
        raise ValueError("Expected idle database connection")
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_projection_v1 (
            realm TEXT NOT NULL, guild TEXT NOT NULL, event_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(realm,guild,event_id), UNIQUE(realm,guild,ordinal))""")
        db.execute("DELETE FROM calendar_projection_v1")
        count=0
        for realm,guild,payload in db.execute("SELECT realm,guild,payload FROM snapshots ORDER BY realm,guild"):
            data=json.loads(payload)
            events=data.get("events",[])
            if not isinstance(events,list):
                raise ValueError("Invalid events list")
            for ordinal,event in enumerate(events):
                eid=event["id"]
                if not isinstance(eid,str) or not eid:
                    raise ValueError("Invalid event identity")
                db.execute("INSERT INTO calendar_projection_v1 VALUES (?,?,?,?,?)",
                           (realm,guild,eid,ordinal,canonical(event)))
                count+=1
            reconstructed=[json.loads(r[0]) for r in db.execute(
                "SELECT payload FROM calendar_projection_v1 WHERE realm=? AND guild=? ORDER BY ordinal",(realm,guild))]
            if canonical(events)!=canonical(reconstructed):
                raise ValueError("Projection mismatch")
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("Integrity check failed")
        db.commit()
        return count
    except BaseException:
        db.rollback()
        raise

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    # Exclusive destination; never overwrite existing source or backup.
    if not args.source.is_file():
        parser.error("Source database missing")
    fd=args.destination.open("xb")
    fd.close()
    args.destination.chmod(0o600)
    try:
        with closing(sqlite3.connect(args.source.resolve().as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(args.destination)) as dst:
            src.backup(dst)
            count=project(dst)
        print(f"Projected {count} events into offline copy; source unchanged")
    except BaseException:
        args.destination.unlink(missing_ok=True)
        raise

if __name__=="__main__":
    main()
