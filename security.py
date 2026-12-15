import time
import sqlite3
from database import execute_portable
from flask import abort
SCHEMA="""
CREATE TABLE IF NOT EXISTS web_sessions (digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,expires INTEGER NOT NULL,verified INTEGER NOT NULL,credential TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS web_sessions_user ON web_sessions(user_id);
CREATE TABLE IF NOT EXISTS security_audit (id INTEGER PRIMARY KEY,stamp INTEGER NOT NULL,actor INTEGER,action TEXT NOT NULL,guild_id TEXT);
"""
def audit(db,actor,action,gid=None):
    execute_portable(db,"INSERT INTO security_audit(stamp,actor,action,guild_id) VALUES (?,?,?,?)",(int(time.time()),actor,action,gid))
    execute_portable(db,"DELETE FROM security_audit WHERE stamp<? OR id<(SELECT max(id)-100000 FROM security_audit)",(int(time.time())-90*86400,))
def quota(db,gid,limit=16*1024*1024):
    size = "length(CAST(s.payload AS BLOB))" if isinstance(db, sqlite3.Connection) else "octet_length(s.payload)"
    total = execute_portable(db, f"""SELECT COALESCE(SUM({size}),0)
        FROM snapshots s JOIN guilds g ON s.realm=g.realm AND s.guild=g.name WHERE g.id=?""",(gid,)).fetchone()[0]
    if total > limit:
        abort(413,"Gilden-Speicherlimit erreicht.")
