import os, sqlite3, datetime
from atexit import register
from pathlib import Path
from env_compat import setting
from flask import Flask, request, jsonify, render_template_string, abort

app = Flask(__name__)
from release_version import VERSION
app.jinja_env.globals['guildwatch_version'] = VERSION
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
if os.environ.get("GUILDWATCH_TRUSTED_HOSTS"):
    app.config["TRUSTED_HOSTS"]=os.environ["GUILDWATCH_TRUSTED_HOSTS"].split(",")
DB = Path(setting("GUILDWATCH_DB", "/data/calendar.db"))
from database import PostgreSQLBackend, application_backend, database_errors, database_unavailable_errors
_backend = application_backend(DB)
if isinstance(_backend, PostgreSQLBackend):
    from postgres_schema import initialize
    register(_backend.close)
    initialize(_backend)


def connect():
    return _backend.connect()


with connect() as db:
    if isinstance(db, sqlite3.Connection):
        db.execute("CREATE TABLE IF NOT EXISTS snapshots (realm TEXT, guild TEXT, exported INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(realm,guild))")

@app.get("/health")
def health():
    try:
        with connect() as db:
            for table in ("snapshots","guilds","guild_keys","discord_config","portal_config"):
                db.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone()
        return jsonify(status="ok", version=VERSION)
    except database_errors() as exc:
        app.logger.warning("Database health check failed (%s)", type(exc).__name__)
        return jsonify(status="unavailable"),503

# A request may fail before the endpoint while loading account/portal state.
# Do not render the normal portal error template: it also queries the database.
def unavailable(error):
    app.logger.warning("Database unavailable (%s)", type(error).__name__)
    return jsonify(status="unavailable"), 503


for error_type in database_unavailable_errors():
    app.register_error_handler(error_type, unavailable)


CLASS_COLORS = {"WARRIOR":"#C79C6E","PALADIN":"#F58CBA","HUNTER":"#ABD473","ROGUE":"#FFF569","PRIEST":"#FFFFFF","SHAMAN":"#0070DE","MAGE":"#69CCF0","WARLOCK":"#9482C9","DRUID":"#FF7D0A","DEATHKNIGHT":"#C41F3B","MONK":"#00FF96","DEMONHUNTER":"#A330C9","EVOKER":"#33937F"}
STATUS = {0:"Eingeladen",1:"Verfügbar",2:"Abgelehnt",3:"Bestätigt",4:"Nicht dabei",5:"Ersatzbank",6:"Angemeldet",7:"Nicht angemeldet",8:"Unsicher",9:"Verspätet"}
STATUS_ORDER = [3,6,1,9,8,5,0,7,2,4,-1]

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
    from flask import g, has_request_context
    from theme_config import accessible_class_color
    theme=getattr(g,"preferences",{}).get("theme","classic") if has_request_context() else "classic"
    return accessible_class_color(theme,CLASS_COLORS.get(value.upper(),"#a7b2c4") if isinstance(value,str) else "#a7b2c4")

@app.template_filter("signed_count")
def signed_count(event):
    return sum(p.get("status") in (1,3,6,9) for p in event.get("participants",[]))

@app.template_filter("stamp")
def stamp(ts):
    from localization import ui_language
    pattern="%Y-%m-%d %H:%M UTC" if ui_language()=="en" else "%d.%m.%Y %H:%M UTC"
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime(pattern)

from portal import install
from werkzeug.middleware.proxy_fix import ProxyFix
if setting('GUILDWATCH_TRUST_PROXY') == '1':
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_for=1)
create_setup_token = install(app, connect)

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
