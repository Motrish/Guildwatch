from database import named_rows, begin_consistent_read
import rank_permissions
"""Private verified-character wishlists; no inferred BiS rankings."""
import json
import time
from flask import abort,g,redirect,render_template,request,url_for
from bnet_auth import character_overview
from characters import SELECTABLE_SPECS
from localization import item_catalog_row
from security import audit

SLOTS=("HEAD","NECK","SHOULDER","BACK","CHEST","WRIST","HANDS","WAIST","LEGS","FEET","FINGER","TRINKET","MAIN_HAND","OFF_HAND","RANGED","OTHER")
STATUSES={"wanted":"Offen","acquired":"Erhalten","ignored":"Zurückgestellt"}

def allowed_character(db,gid,uid,name):
    if db.execute("SELECT 1 FROM disabled_modules WHERE guild_id=%s AND module='wishlist'",(gid,)).fetchone():abort(404)
    return next((p for p in character_overview(db,uid,gid) if p["eligible"] and p["guild_id"]==gid and p["name"].casefold()==name.casefold()),None)

def catalog(db,q):
    if not q:return []
    named_rows(db)
    if q.isdecimal():
        if len(q)>10:return []
        records=db.execute("SELECT * FROM item_catalog WHERE id=%s",(int(q),))
    else:
        term="%"+q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
        records=db.execute("SELECT * FROM item_catalog WHERE lower(name) LIKE lower(%s) ESCAPE '\\' OR lower(english) LIKE lower(%s) ESCAPE '\\' ORDER BY name,id LIMIT 50",(term,term))
    return [item_catalog_row(row) for row in records]

def install(bp,connect,write_user,session_record):
    @bp.route("/guild/<gid>/wishlist/<path:name>",methods=["GET","POST"])
    @bp.route("/guild/wishlist/<path:name>",methods=["GET","POST"])
    def wishlist_page(name,gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        if not g.user or g.site_id!=gid or len(name)>200:abort(404)
        with connect() as db:
            if request.method=="POST":
                user=write_user(db)
            else:
                begin_consistent_read(db)
                user=session_record(db)
            if not user:abort(403)
            named_rows(db)
            site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
            if not site or site[0]!=gid:abort(404)
            # Personal wishes are not shared guild loot; the character grant
            # gates the character-scoped UI, and verified ownership is mandatory.
            if rank_permissions.allows(db,gid,user["id"],"characters_read") is False:abort(404)
            if rank_permissions.revision(db,gid) and not rank_permissions.verified_character(db,gid,user["id"],name.casefold()):abort(404)
            p=allowed_character(db,gid,user["id"],name)
            if not p:abort(404)
            obj=db.execute("SELECT * FROM guilds WHERE id=%s AND approved=1",(gid,)).fetchone()
            if not obj:abort(404)
            opts={key:spec["label"] for key,spec in SELECTABLE_SPECS.items() if spec["class_token"]==p["classToken"]}
            spec=(request.form if request.method=="POST" else request.args).get("spec") or p.get("main_spec") or next(iter(opts),"")
            if spec not in opts:abort(400)
            scope=(user["id"],gid,p["region"],p["character_id"],spec)
            if request.method=="POST":
                action=request.form.get("action")
                raw=request.form.get("item_id","")
                if not raw.isascii() or not raw.isdecimal() or len(raw)>10 or not 0<int(raw)<=2147483647:abort(400)
                item=int(raw)
                if action=="delete":
                    db.execute("DELETE FROM character_wishlist WHERE user_id=%s AND guild_id=%s AND region=%s AND character_id=%s AND spec=%s AND item_id=%s",(*scope,item))
                elif action=="save":
                    slot=request.form.get("slot","")
                    priority=request.form.get("priority","")
                    status=request.form.get("status","wanted")
                    note=request.form.get("note","").strip()
                    source=request.form.get("source","").strip()
                    if slot not in SLOTS or priority not in ("1","2","3","4","5") or status not in STATUSES or len(note)>500 or len(source)>250:abort(400)
                    exists=db.execute("SELECT 1 FROM character_wishlist WHERE user_id=%s AND guild_id=%s AND region=%s AND character_id=%s AND spec=%s AND item_id=%s",(*scope,item)).fetchone()
                    if not exists and not db.execute("SELECT 1 FROM item_catalog WHERE id=%s",(item,)).fetchone():abort(400)
                    if not exists and db.execute("SELECT count(*) FROM character_wishlist WHERE user_id=%s",(user["id"],)).fetchone()[0]>=500:abort(429)
                    db.execute("""INSERT INTO character_wishlist VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT(user_id,guild_id,region,character_id,spec,item_id) DO UPDATE SET
                        slot=excluded.slot,priority=excluded.priority,note=excluded.note,source=excluded.source,status=excluded.status,updated=excluded.updated""",
                        (*scope,item,slot,int(priority),note,source,status,int(time.time())))
                else:abort(400)
                audit(db,user["id"],"wishlist."+action,gid)
                return redirect(url_for("portal.wishlist_page",gid=gid,name=p["name"],spec=spec),code=303)
            wishes=[dict(row) for row in db.execute("""SELECT w.*,c.name,c.english,c.icon,c.quality FROM character_wishlist w
                LEFT JOIN item_catalog c ON c.id=w.item_id
                WHERE w.user_id=%s AND w.guild_id=%s AND w.region=%s AND w.character_id=%s AND w.spec=%s
                ORDER BY w.priority,w.slot,w.item_id""",scope)]
            from armory_v2 import identity
            key=identity(obj["realm"],p["name"])
            sample=db.execute("SELECT fetched,payload FROM armory_cache WHERE region=%s AND slug=%s",key).fetchone() if key else None
            observed={i["id"] for i in json.loads(sample["payload"])} if sample else set()
            q=request.args.get("q","").strip()[:100]
            return render_template("portal.html",view="wishlist",guild=obj,person=p,wish_spec=spec,wish_options=opts,
                wish_rows=[item_catalog_row(w) for w in wishes],wish_hits=catalog(db,q),wish_q=q,wish_slots=SLOTS,wish_status=STATUSES,
                wish_observed=observed,wish_stamp=sample["fetched"] if sample else 0)
