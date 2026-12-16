"""Read-only bounded disaster recovery status, containing no private paths or keys."""
import json
import os
import stat
import time

PATH="/run/guildwatch-backup-status/dr.json"
MAX_AGE=20*60
STATES={"disabled","not_run","running","ok","failed","overdue","stale","timer_inactive","invalid","monitor_stale","not_configured"}
ERRORS={"","configuration","capture","unstable","transfer","retrieve","verify","rehearse","cleanup","interrupted"}


def blank():
    return dict(schema=1,checked_at=0,health="disabled",error="",attempt_at=0,
                created=0,verified=0,archive_bytes=0,assets=0,tables=0,duration_ms=0)


def valid(data,now):
    if (not isinstance(data,dict) or set(data)!=set(blank())
            or type(data["schema"]) is not int or data["schema"]!=1
            or not isinstance(data["health"],str) or data["health"] not in STATES-{"monitor_stale","not_configured"}
            or not isinstance(data["error"],str) or data["error"] not in ERRORS):
        return False
    limits=dict(checked_at=now+60,attempt_at=data["checked_at"],created=data["checked_at"],
                verified=data["checked_at"],archive_bytes=8*1024**3,assets=100000,tables=1000000,duration_ms=86400000)
    if any(type(data[k]) is not int for k in limits):
        return False
    if not all(0<=data[k]<=v for k,v in limits.items()) or not data["checked_at"]:
        return False
    if not data["created"]<=data["verified"] or not (bool(data["verified"])==bool(data["created"])==bool(data["archive_bytes"])==bool(data["tables"])):
        return False
    if not data["verified"] and (data["assets"] or data["duration_ms"]):
        return False
    return data["health"]!="ok" or bool(data["verified"] and not data["error"])


def unique(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError
        out[k]=v
    return out


def read_dr_status(now=None,path=None):
    now=int(time.time()) if now is None else now
    result=blank()
    try:
        fd=os.open(path or PATH,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_mode&0o022 or info.st_size>4096:
                raise ValueError
            raw=f.read(4097)
        if len(raw)>4096:
            raise ValueError
        data=json.loads(raw,object_pairs_hook=unique)
        if not valid(data,now):
            raise ValueError
    except FileNotFoundError:
        result["health"]="not_configured"
        return result
    except (OSError,ValueError,TypeError,RecursionError):
        result["health"]="invalid"
        return result
    if now-data["checked_at"]>MAX_AGE:
        data["health"]="monitor_stale"
    elif data["health"]=="ok" and now-data["created"]>8*86400:
        data["health"]="stale"
    return data
