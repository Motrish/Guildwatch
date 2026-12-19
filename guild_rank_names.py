"""Guild-scoped display names for authoritative numeric roster ranks."""
import json
import time
from database import begin_raid_write


def valid_rank(value):
    return type(value) is int and 0 <= value <= 100

def names(db, gid):
    return dict(db.execute("SELECT rank,name FROM guild_rank_names WHERE guild_id=%s", (gid,)))

def revision(db, gid):
    row = db.execute("SELECT revision FROM guild_rank_name_revisions WHERE guild_id=%s", (gid,)).fetchone()
    return row[0] if row else 0

def known_ranks(db, gid):
    # Keep configured names even when the last character of a rank leaves.
    ranks = set(names(db, gid))
    now = int(time.time())
    row = db.execute("SELECT payload FROM bnet_rosters WHERE guild_id=%s AND enabled=1 AND fetched>%s AND fetched<=%s", (gid,now-43200,now)).fetchone()
    if row:
        try:
            people = json.loads(row[0])
        except (ValueError,TypeError):
            people = None
        if isinstance(people,list):
            ranks.update(p["rank"] for p in people if isinstance(p,dict) and valid_rank(p.get("rank")))
    return sorted(ranks)

def save(db, gid, expected, values):
    """Call inside a PostgreSQL write transaction after authorization."""
    begin_raid_write(db)
    if revision(db,gid) != expected:
        raise RuntimeError("stale revision")
    if set(values) != set(known_ranks(db,gid)):
        raise ValueError("rank set changed")
    for rank, name in values.items():
        if not valid_rank(rank) or not isinstance(name,str) or len(name)>80 or any(ord(c)<32 or ord(c)==127 for c in name):
            raise ValueError("invalid rank name")
    for rank, name in values.items():
        name=name.strip()
        if name:
            db.execute("INSERT INTO guild_rank_names VALUES (%s,%s,%s) ON CONFLICT(guild_id,rank) DO UPDATE SET name=excluded.name",(gid,rank,name))
        else:
            db.execute("DELETE FROM guild_rank_names WHERE guild_id=%s AND rank=%s",(gid,rank))
    db.execute("INSERT INTO guild_rank_name_revisions VALUES (%s,1) ON CONFLICT(guild_id) DO UPDATE SET revision=guild_rank_name_revisions.revision+1",(gid,))
