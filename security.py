import time
from flask import abort
SCHEMA="""
CREATE TABLE IF NOT EXISTS web_sessions (digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,expires INTEGER NOT NULL,verified INTEGER NOT NULL,credential TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS web_sessions_user ON web_sessions(user_id);
CREATE TABLE IF NOT EXISTS security_audit (id INTEGER PRIMARY KEY,stamp INTEGER NOT NULL,actor INTEGER,action TEXT NOT NULL,guild_id TEXT);
CREATE TABLE IF NOT EXISTS upload_budget (bucket TEXT PRIMARY KEY,day INTEGER NOT NULL,bytes INTEGER NOT NULL);
"""
def audit(db,actor,action,gid=None):
    db.execute("INSERT INTO security_audit(stamp,actor,action,guild_id) VALUES (?,?,?,?)",(int(time.time()),actor,action,gid))
    db.execute("DELETE FROM security_audit WHERE stamp<? OR id<(SELECT max(id)-100000 FROM security_audit)",(int(time.time())-90*86400,))
def charge(db,bucket,amount,maximum):
    day=int(time.time())//86400
    row=db.execute("SELECT day,bytes FROM upload_budget WHERE bucket=?",(bucket,)).fetchone()
    used=row[1] if row and row[0]==day else 0
    if used+amount>maximum:abort(429,"Upload-Limit erreicht.")
    db.execute("INSERT INTO upload_budget VALUES (?,?,?) ON CONFLICT(bucket) DO UPDATE SET day=excluded.day,bytes=excluded.bytes",(bucket,day,used+amount))
    db.execute("DELETE FROM upload_budget WHERE day<?",(day-1,))
def quota(db,gid,limit=16*1024*1024):
    total=db.execute("""SELECT
       coalesce((SELECT sum(length(CAST(s.payload AS BLOB))) FROM snapshots s JOIN guilds g ON s.realm=g.realm AND s.guild=g.name WHERE g.id=?),0)
       +coalesce((SELECT length(CAST(payload AS BLOB)) FROM ginvite_rosters WHERE guild_id=?),0)
       +coalesce((SELECT sum(length(CAST(payload AS BLOB))) FROM ginvite_crafters WHERE guild_id=?),0)
       +coalesce((SELECT sum(length(CAST(payload AS BLOB))) FROM guild_view_data WHERE guild_id=?),0)""",(gid,gid,gid,gid)).fetchone()[0]
    count=db.execute("SELECT count(*) FROM ginvite_crafters WHERE guild_id=?",(gid,)).fetchone()[0]
    if total>limit or count>5000:abort(413,"Gilden-Speicherlimit erreicht.")
