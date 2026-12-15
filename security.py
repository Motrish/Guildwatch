import time
from flask import abort
def audit(db,actor,action,gid=None):
    db.execute("INSERT INTO security_audit(stamp,actor,action,guild_id) VALUES (%s,%s,%s,%s)",(int(time.time()),actor,action,gid))
    db.execute("DELETE FROM security_audit WHERE stamp<%s OR id<(SELECT max(id)-100000 FROM security_audit)",(int(time.time())-90*86400,))
def quota(db,gid,limit=16*1024*1024):
    size = "octet_length(s.payload)"
    total = db.execute(f"""SELECT COALESCE(SUM({size}),0)
        FROM snapshots s JOIN guilds g ON s.realm=g.realm AND s.guild=g.name WHERE g.id=%s""",(gid,)).fetchone()[0]
    if total > limit:
        abort(413,"Gilden-Speicherlimit erreicht.")
