"""Guild-scoped display names for authoritative numeric roster ranks."""
import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_rank_names (
    guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
    rank INTEGER NOT NULL CHECK(rank BETWEEN 0 AND 100),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 80),
    PRIMARY KEY(guild_id,rank)
);
CREATE TABLE IF NOT EXISTS guild_rank_name_revisions (
    guild_id TEXT PRIMARY KEY REFERENCES guilds(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1)
);
"""

def valid_rank(value):
    return type(value) is int and 0 <= value <= 100

def names(db, gid):
    return dict(db.execute("SELECT rank,name FROM guild_rank_names WHERE guild_id=?", (gid,)))

def revision(db, gid):
    row = db.execute("SELECT revision FROM guild_rank_name_revisions WHERE guild_id=?", (gid,)).fetchone()
    return row[0] if row else 0

def known_ranks(db, gid):
    # Keep configured names even when the last character of a rank leaves.
    ranks = set(names(db, gid))
    row = db.execute("SELECT payload FROM bnet_rosters WHERE guild_id=? AND enabled=1 AND fetched>?", (gid,int(time.time())-43200)).fetchone()
    if row:
        ranks.update(p["rank"] for p in json.loads(row[0]) if isinstance(p,dict) and valid_rank(p.get("rank")))
    return sorted(ranks)

def save(db, gid, expected, values):
    """Call inside an IMMEDIATE transaction after authorization."""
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
            db.execute("INSERT INTO guild_rank_names VALUES (?,?,?) ON CONFLICT(guild_id,rank) DO UPDATE SET name=excluded.name",(gid,rank,name))
        else:
            db.execute("DELETE FROM guild_rank_names WHERE guild_id=? AND rank=?",(gid,rank))
    db.execute("INSERT INTO guild_rank_name_revisions VALUES (?,1) ON CONFLICT(guild_id) DO UPDATE SET revision=revision+1",(gid,))
