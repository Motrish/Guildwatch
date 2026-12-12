import os, json, sqlite3, hmac, time, datetime
from pathlib import Path
from flask import Flask, request, jsonify, render_template_string, abort

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
if os.environ.get("GUILDWATCH_TRUSTED_HOSTS"):
    app.config["TRUSTED_HOSTS"]=os.environ["GUILDWATCH_TRUSTED_HOSTS"].split(",")
DB = Path(os.environ.get("GUILDSYNC_DB", "/data/calendar.db"))
DB.parent.mkdir(parents=True, exist_ok=True)
class ClosingConnection(sqlite3.Connection):
    def __exit__(self,exc_type,exc_value,traceback):
        try:return super().__exit__(exc_type,exc_value,traceback)
        finally:self.close()
def connect():
    db = sqlite3.connect(DB, timeout=15,factory=ClosingConnection)
    db.execute("PRAGMA foreign_keys=ON")
    return db
with connect() as db:
    db.execute("CREATE TABLE IF NOT EXISTS snapshots (realm TEXT, guild TEXT, exported INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(realm,guild))")

def valid(data):
    if not isinstance(data, dict) or data.get("schemaVersion") != 1:
        return False
    if not all(isinstance(data.get(k), str) and 0 < len(data[k]) <= 200 for k in ("realm", "guild")):
        return False
    from portal import REGIONS, RULESETS, FACTIONS
    for field,allowed in (("region",REGIONS),("ruleset",RULESETS),("faction",FACTIONS)):
        if field in data and (not isinstance(data[field],str) or data[field] not in allowed+("",)):return False
    ts = data.get("exportedAt")
    if type(ts) is not int or ts < 0 or ts > time.time() + 86400:
        return False
    if "guildMembers" in data:
        members=data["guildMembers"]
        if not isinstance(members,list) or len(members)>5000:return False
        member_names=set()
        from characters import CLASSES
        for p in members:
            if not isinstance(p,dict) or not isinstance(p.get("name"),str) or not 0<len(p["name"])<=200 or any(ord(ch)<32 for ch in p["name"]) or p["name"].casefold() in member_names:return False
            if type(p.get("level")) is not int or not 1<=p["level"]<=100:return False
            if not isinstance(p.get("classToken"),str) or p["classToken"] not in CLASSES:return False
            member_names.add(p["name"].casefold())
    events = data.get("events")
    if not isinstance(events, list) or len(events) > 5000:
        return False
    ids = set()
    for e in events:
        if not isinstance(e, dict):
            return False
        for k, limit in (("id",500),("title",500),("startTime",40)):
            if not isinstance(e.get(k), str) or not 0 < len(e[k]) <= limit:
                return False
        if e["id"] in ids:
            return False
        ids.add(e["id"])
        try:
            dt = datetime.datetime.strptime(e["startTime"], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return False
        if not 1901<=dt.year<=9998:return False
        if any(not isinstance(e.get(k,""),str) or len(e.get(k,"")) > 10000 for k in ("description","eventType","inviteStatus")):
            return False
        if "participantsComplete" in e and type(e["participantsComplete"]) is not bool:
            return False
        if "participants" in e:
            roster = e["participants"]
            if not isinstance(roster, list) or len(roster) > 1000:
                return False
            for p in roster:
                if not isinstance(p, dict) or not isinstance(p.get("name"), str) or not 0 < len(p["name"]) <= 200:
                    return False
                if any(not isinstance(p.get(k,""),str) or len(p.get(k,"")) > 100 for k in ("class","className")):
                    return False
                if type(p.get("status")) is not int or not -1<=p["status"]<=8 or type(p.get("level")) is not int or not 0<=p["level"]<=100:
                    return False
    return True

@app.get("/health")
def health():
    try:
        with connect() as db:
            for table in ("snapshots","guilds","guild_keys","discord_config","portal_config"):
                db.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone()
        return jsonify(status="ok")
    except sqlite3.Error:
        app.logger.exception("Database health check failed")
        return jsonify(status="unavailable"),503

CLASS_COLORS = {"WARRIOR":"#C79C6E","PALADIN":"#F58CBA","HUNTER":"#ABD473","ROGUE":"#FFF569","PRIEST":"#FFFFFF","SHAMAN":"#0070DE","MAGE":"#69CCF0","WARLOCK":"#9482C9","DRUID":"#FF7D0A","DEATHKNIGHT":"#C41F3B","MONK":"#00FF96","DEMONHUNTER":"#A330C9","EVOKER":"#33937F"}
STATUS = {0:"Eingeladen",1:"Verfügbar",2:"Abgelehnt",3:"Bestätigt",4:"Nicht dabei",5:"Ersatzbank",6:"Angemeldet",7:"Nicht angemeldet",8:"Unsicher"}
STATUS_ORDER = [3,6,1,8,5,0,7,2,4,-1]

@app.template_filter("invite_label")
def invite_label(value):
    return STATUS.get(value,"Unbekannt") if type(value) is int else "Unbekannt"

@app.template_filter("roster_groups")
def roster_groups(event):
    roster = event.get("participants", [])
    groups = {}
    for p in roster:
        status = p.get("status",-1)
        if status not in STATUS:
            status = -1
        groups.setdefault(status, []).append(p)
    return [(s, STATUS.get(s,"Unbekannt"), sorted(groups[s],key=lambda p:p["name"].casefold())) for s in STATUS_ORDER if s in groups]

@app.template_filter("class_color")
def class_color(value):
    return CLASS_COLORS.get(value.upper(), "#a7b2c4") if isinstance(value,str) else "#a7b2c4"

@app.template_filter("signed_count")
def signed_count(event):
    return sum(p.get("status") in (1,3,6) for p in event.get("participants",[]))

@app.template_filter("stamp")
def stamp(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%d.%m.%Y %H:%M UTC")

from portal import install
from werkzeug.middleware.proxy_fix import ProxyFix
if os.environ.get('GUILDSYNC_TRUST_PROXY') == '1':
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_for=1)
create_setup_token = install(app, connect, valid)

if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['setup-token']:
        create_setup_token()
    elif len(sys.argv)==3 and sys.argv[1]=="bnet-recovery":
        from bnet_auth import create_recovery_token
        print("One-time Battle.net recovery code (15 minutes):",create_recovery_token(connect,sys.argv[2]))
    elif not sys.argv[1:]:
        app.run(host='127.0.0.1', port=8080)
    else:
        raise SystemExit("Usage: python app.py [setup-token | bnet-recovery USERNAME]")
