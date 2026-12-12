import json
import re
import time
import os
import hashlib
import threading
from pathlib import Path
from urllib.request import Request, urlopen
from flask import abort, send_file, jsonify
from localization import data_language, wow

ITEMS_URL="https://umbralmarket.com/api/forever/v1/items?region=eu&set=B&faction=alliance&loc=de"
ICON_ROOT="https://wow.zamimg.com/images/wow/icons/large/"
CLASS_ICONS={c:"classicon_"+c.lower() for c in ("WARRIOR","PALADIN","HUNTER","ROGUE","PRIEST","SHAMAN","MAGE","WARLOCK","DRUID")}
PROF_ICONS={129:"spell_holy_sealofsacrifice",164:"trade_blacksmithing",165:"trade_leatherworking",171:"trade_alchemy",182:"trade_herbalism",185:"inv_misc_food_15",186:"trade_mining",197:"trade_tailoring",202:"trade_engineering",333:"trade_engraving",356:"trade_fishing",393:"inv_misc_pelt_wolf_01",633:"spell_nature_moonkey"}
FALLBACK="inv_misc_questionmark"
SAFE=re.compile(r"^[a-z0-9_]{1,100}$")
QUALITY={0:"#9d9d9d",1:"#ffffff",2:"#1eff00",3:"#0070dd",4:"#a335ee",5:"#ff8000",6:"#e6cc80",7:"#00ccff"}

def initialize(db):
    from recipe_assets import SCHEMA as RECIPE_SCHEMA
    db.executescript(RECIPE_SCHEMA)
    db.execute("CREATE TABLE IF NOT EXISTS item_tooltips (id INTEGER PRIMARY KEY, fetched INTEGER NOT NULL, payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS item_tooltips_en (id INTEGER PRIMARY KEY, fetched INTEGER NOT NULL, payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS item_catalog (id INTEGER PRIMARY KEY,name TEXT NOT NULL,english TEXT NOT NULL,icon TEXT NOT NULL,quality INTEGER NOT NULL)")
def refresh_items(connect):
    now=int(time.time())
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT value FROM portal_config WHERE name='item_catalog_attempt'").fetchone()
        if row and now-int(row[0])<86400: return
        db.execute("INSERT INTO portal_config VALUES ('item_catalog_attempt',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(now),))
    try:
        req=Request(ITEMS_URL,headers={"User-Agent":"Guildsync/0.4 item catalog","Accept":"application/json"})
        with urlopen(req,timeout=8) as response: raw=response.read(24*1024*1024+1)
        if len(raw)>24*1024*1024:return
        data=json.loads(raw); fields=data["fields"]
        if not isinstance(fields,list) or not isinstance(data["rows"],list):return
        idx={k:fields.index(k) for k in ("id","name","icon","q")}
        en=fields.index("name_en") if "name_en" in fields else None
        values={}
        for r in data["rows"]:
            if not isinstance(r,list) or len(r)<=max(idx.values()):continue
            i,n,icon,q=(r[idx[k]] for k in ("id","name","icon","q"))
            if type(i) is not int or not 0<i<=2147483647 or not isinstance(n,str) or not 0<len(n)<=300 or not isinstance(icon,str) or not SAFE.fullmatch(icon.lower()) or type(q) is not int or q not in QUALITY:continue
            english=r[en] if en is not None and en<len(r) and isinstance(r[en],str) else ""
            values.setdefault(i,(i,n,english[:300],icon.lower(),q))
        if not values:return
        with connect() as db:
            db.executemany("INSERT INTO item_catalog VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,english=excluded.english,icon=excluded.icon,quality=excluded.quality",values.values())
    except (OSError,ValueError,TypeError,KeyError,IndexError):return

def clean_tooltip(data,item_id):
    """Only plain text and known color keys from the documented Forever API."""
    if not isinstance(data,dict) or data.get("id")!=item_id or not isinstance(data.get("name"),str) or not data["name"].strip():
        raise ValueError("Invalid tooltip")
    def clean(value,limit):
        return "".join(ch for ch in value if ch=="\\n" or ord(ch)>=32)[:limit] if isinstance(value,str) else ""
    lines=[]
    source=data.get("lines",[])
    if not isinstance(source,list):raise ValueError("Invalid tooltip lines")
    for line in source[:100]:
        if not isinstance(line,dict):continue
        color=line.get("c","")
        kind=line.get("k","")
        lines.append(dict(t=clean(line.get("t"),1000),r=clean(line.get("r"),300),c=color if color in ("y","g","gr","r","b") else "",k=kind if kind in ("sp","hr","money","desc","set") else ""))
    notes=data.get("notes",[])
    if not isinstance(notes,list):notes=[]
    return dict(id=item_id,name=clean(data["name"],300),icon=data["icon"].lower() if isinstance(data.get("icon"),str) and SAFE.fullmatch(data["icon"].lower()) else "",quality=data.get("q") if type(data.get("q")) is int and data["q"] in QUALITY else 1,lines=lines,notes=[clean(x,300) for x in notes[:8] if isinstance(x,str)])

def fetch_item_tooltip(item_id,language):
    if type(item_id) is not int or not 0<item_id<=2147483647 or language not in ("de","en"):raise ValueError("Invalid item request")
    url=f"https://umbralmarket.com/api/forever/v1/item/{item_id}/tooltip?loc={language}"
    with urlopen(Request(url,headers={"User-Agent":"Guildwatch tooltip","Accept":"application/json"}),timeout=5) as response:
        raw=response.read(256*1024+1)
    if len(raw)>256*1024:raise ValueError("Tooltip too large")
    return clean_tooltip(json.loads(raw),item_id)

def install_assets(app,connect):
    versions={}
    for filename in ("portal.css","wow-tooltips.css","wow-tooltips.js","guild-views.js","recipe-search.js","profile-menu.js","passkeys.js"):
        try:versions[filename]=hashlib.sha256((Path(app.static_folder)/filename).read_bytes()).hexdigest()[:12]
        except OSError:versions[filename]="missing"
    @app.context_processor
    def static_versions():
        return dict(asset_version=lambda filename:versions.get(filename,"1"))

    # One upstream request at a time per worker, known catalog IDs only.
    fetch_lock=threading.Lock()
    icon_lock=threading.Lock()
    failed_icons={}
    @app.get("/assets/wow/item/<int:item_id>/tooltip")
    def wow_item_tooltip(item_id):
        if not 0<item_id<=2147483647:abort(404)
        language=data_language()
        table="item_tooltips_en" if language=="en" else "item_tooltips"
        with connect() as db:
            item=db.execute("SELECT COALESCE(NULLIF(english,''),name),quality FROM item_catalog WHERE id=?" if language=="en" else "SELECT name,quality FROM item_catalog WHERE id=?",(item_id,)).fetchone()
            if not item:
                item=db.execute("SELECT COALESCE(NULLIF(english,''),name),1 FROM recipe_game_catalog WHERE item_id=? LIMIT 1" if language=="en" else "SELECT name,1 FROM recipe_game_catalog WHERE item_id=? LIMIT 1",(item_id,)).fetchone()
            cached=db.execute("SELECT fetched,payload FROM "+table+" WHERE id=?",(item_id,)).fetchone()
        if not item:abort(404)
        now=int(time.time())
        previous=json.loads(cached[1]) if cached else None
        if cached and now-cached[0]<(86400 if previous.get("lines") else 300):
            return jsonify(previous)
        fallback=dict(id=item_id,name=item[0],quality=item[1],lines=[],notes=[],unavailable=True)
        if app.testing or not fetch_lock.acquire(blocking=False):
            return jsonify(previous or fallback)
        try:
            try:
                value=fetch_item_tooltip(item_id,language)
                if not value["lines"]:value["unavailable"]=True
            except (OSError,ValueError,TypeError,KeyError):
                value=previous or fallback
            with connect() as db:
                db.execute("INSERT INTO "+table+" VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",(item_id,now,json.dumps(value,ensure_ascii=False)))
            return jsonify(value)
        finally:fetch_lock.release()

    cache=Path(os.environ.get("GUILDSYNC_DB","/data/calendar.db")).parent/"wow-icons"
    @app.get("/assets/wow/<name>.jpg")
    def wow_icon(name):
        if not SAFE.fullmatch(name):abort(404)
        with connect() as db:
            from characters import SPEC_ICONS
            known=name in set(CLASS_ICONS.values())|set(SPEC_ICONS.values())|set(PROF_ICONS.values())|{FALLBACK} or db.execute("SELECT 1 FROM item_catalog WHERE icon=? LIMIT 1",(name,)).fetchone()
        if not known:abort(404)
        file=cache/(name+".jpg")
        if file.is_file():return send_file(file,mimetype="image/jpeg",max_age=86400)
        if not app.testing and time.monotonic()>=failed_icons.get(name,0) and icon_lock.acquire(blocking=False):
            # Keep at most one synchronous upstream icon fetch per worker.
            try:
                with urlopen(Request(ICON_ROOT+name+".jpg",headers={"User-Agent":"Guildsync/0.4"}),timeout=4) as response: raw=response.read(256*1024+1)
                if 4<=len(raw)<=256*1024 and raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9"):
                    cache.mkdir(parents=True,exist_ok=True)
                    import tempfile
                    with tempfile.NamedTemporaryFile(dir=cache,delete=False) as t:
                        t.write(raw); temp=t.name
                    os.replace(temp,file)
                    return send_file(file,mimetype="image/jpeg",max_age=86400)
            except OSError:pass
            finally:
                now=time.monotonic()
                if len(failed_icons)>=2048:failed_icons.clear()
                if not file.is_file():failed_icons[name]=now+300
                icon_lock.release()
        # Do not let a transient busy worker permanently hide a valid known icon.
        if not app.testing and name!=FALLBACK and name not in failed_icons:
            from flask import redirect
            return redirect(ICON_ROOT+name+".jpg")
        return app.send_static_file("icon-fallback.svg")
    @app.template_filter("class_icon")
    def class_icon(value):
        return CLASS_ICONS.get(str(value).upper(),FALLBACK)
    @app.template_filter("class_label")
    def class_label(value):
        return wow({"WARRIOR":"Krieger","PALADIN":"Paladin","HUNTER":"Jäger","ROGUE":"Schurke","PRIEST":"Priester","SHAMAN":"Schamane","MAGE":"Magier","WARLOCK":"Hexenmeister","DRUID":"Druide"}.get(str(value).upper(),""))
    @app.template_filter("profession_icon")
    def profession_icon(value):
        return PROF_ICONS.get(value,FALLBACK)
    @app.template_filter("quality_color")
    def quality_color(value):
        return QUALITY.get(value,QUALITY[1])
