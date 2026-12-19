from database import execute_many, begin_raid_write
"""Presentation helpers and bounded, public game-data caches for the character view."""
import json, time, re, hmac, hashlib
from urllib.parse import urlsplit
from urllib.request import Request
from flask import abort, jsonify, url_for
from local_assets import local_asset_url, serve_candidates, named_icon_sources, FOREVER_STAFF_ART, FOREVER_HOPE_ART, FOREVER_HEXXED_ART, FOREVER_COMMUNE_ART
from armory import _opener, log
from armory_v2 import obj, arr, label, number, static_data, identity, STAT_LABELS

BASIC=("health","power","power_type","stamina","armor")
MELEE=("attack_power","melee_crit","melee_haste","melee_hit","expertise","armor_penetration","main_hand_dps","off_hand_dps")
CASTER=("spell_power","spell_crit","spell_haste","spell_hit","spell_penetration")
HEAL=("spell_healing","spell_crit","spell_haste","mana_regen","mana_regen_combat")
TANK=("defense","dodge","parry","block")
CLASS_STATS={
"WARRIOR":("strength","agility")+MELEE+TANK,
"ROGUE":("agility","strength")+MELEE,
"HUNTER":("agility","intellect","ranged_attack_power","ranged_crit","ranged_haste","ranged_hit","ranged_damage_min","ranged_damage_max"),
"MAGE":("intellect","spirit")+CASTER+("mana_regen",),
"WARLOCK":("intellect","spirit")+CASTER,
"PRIEST":("intellect","spirit")+HEAL+CASTER,
"SHAMAN":("intellect","spirit","strength","agility")+HEAL+CASTER+MELEE,
"PALADIN":("strength","intellect")+MELEE+HEAL+CASTER+TANK,
"DRUID":("intellect","spirit","agility","strength")+HEAL+CASTER+MELEE+TANK,
}
EXTRA_LABELS=dict(melee_haste="Nahkampftempo",spell_haste="Zaubertempo",ranged_haste="Fernkampftempo",expertise="Waffenkunde",armor_penetration="Rüstungsdurchschlag",main_hand_dps="Haupthand DPS",off_hand_dps="Nebenhand DPS",ranged_attack_power="Fernkampfangriffskraft",ranged_damage_min="Fernkampfschaden min.",ranged_damage_max="Fernkampfschaden max.",dodge="Ausweichen",parry="Parieren",block="Blocken",spell_penetration="Zauberdurchschlag",power_type="Ressourcentyp")
def compact_stat(value):
    if not isinstance(value,str):return ""
    pairs=dict(re.findall(r"([a-z_]+): ([+-]?\d+(?:\.\d+)?)",value))
    for k in ("effective","value","total","percent","percentage","rating"):
        if k in pairs:
            s=pairs[k]
            if k in ("percent","percentage"):s+=" %"
            return s
    return value
def filter_stats(rows,cls,role="",spec=""):
    allowed=list(dict.fromkeys(BASIC+CLASS_STATS.get(cls,())))
    # Hybrid classes get the appropriate role emphasis where explicit role/spec metadata exists.
    spec=(spec or "").casefold()
    healer=role=="H" or any(v in spec for v in ("restoration","wiederherstellung","heilig","holy","discipline","disziplin"))
    melee=any(v in spec for v in ("enhancement","verstärkung","retribution","vergeltung","feral","wildheit"))
    if cls in ("SHAMAN","PALADIN","DRUID","PRIEST") and healer:allowed=list(dict.fromkeys(BASIC+("intellect","spirit")+HEAL+("spell_power",)))
    elif cls in ("SHAMAN","PALADIN","DRUID") and melee:allowed=list(dict.fromkeys(BASIC+("strength","agility")+MELEE))
    elif cls in ("PALADIN","DRUID") and role=="T":allowed=list(dict.fromkeys(BASIC+("strength","agility")+TANK+MELEE))
    reverse={v:k for k,v in STAT_LABELS.items()}
    result=[]
    for r in rows or []:
        key=r.get("key") or reverse.get(r.get("name")) or ("power_type" if r.get("name")=="Ressourcentyp" else str(r.get("name","")).lower().replace(" ","_"))
        if key in allowed and r.get("value") not in ("",None):
            result.append(dict(key=key,name=EXTRA_LABELS.get(key,STAT_LABELS.get(key,r["name"])),value=compact_stat(r["value"])))
    return sorted(result,key=lambda r:allowed.index(r["key"]))
# Classic reputation parent groups, based on faction IDs, not guessed translated names.
REPUTATION_GROUPS={
"Hauptstädte – Allianz":{47,54,69,72,930},
"Hauptstädte – Horde":{68,76,81,530,911},
"Dampfdruckkartell (Steamwheedle)":{21,369,470,577},
"Schlachtfelder":{509,510,730,729,890,889},
"Raid- und Endgamefraktionen":{270,529,576,589,609,749,809,910},
}
def reputation_groups(rows):
    groups={}
    for r in rows or []:
        gid=r.get("id")
        group=next((k for k,ids in REPUTATION_GROUPS.items() if type(gid) is int and gid in ids),"Weitere Fraktionen")
        # Old cache rows lacked faction IDs; recognize only explicit known labels.
        if group=="Weitere Fraktionen":
            name=str(r.get("name","")).casefold()
            group=next((k for k,terms in {
                "Hauptstädte – Allianz":("stormwind","sturmwind","ironforge","eisenschmiede","darnassus","gnomeregan","exodar"),
                "Hauptstädte – Horde":("orgrimmar","thunder bluff","donnerfels","undercity","unterstadt","darkspear","dunkelspeer","silvermoon","silbermond"),
                "Dampfdruckkartell (Steamwheedle)":("booty bay","beutebucht","ratchet","ratschet","gadgetzan","everlook","ewige warte"),
            }.items() if name in terms),group)
        groups.setdefault(group,[]).append(r)
    return [(g,sorted(groups[g],key=lambda r:r["name"].casefold())) for g in (*REPUTATION_GROUPS,"Weitere Fraktionen") if g in groups]
def merge_professions(professions,q="",resolver=None):
    from recipe_assets import learned_recipes, profession_name
    result = {}
    q = q.casefold()
    for profession in professions:
        name = profession_name(profession.get("id"),profession["name"],resolver.language) if resolver else profession["name"]
        key = profession.get("id") or name.casefold()
        entry = result.setdefault(key,dict(id=profession["id"],name=name,skill=None,maximum=None,
                                           sources=["Blizzard"],recipes=[]))
        skill, maximum = profession.get("skill"), profession.get("maximum")
        if (maximum or 0, skill or 0) > (entry["maximum"] or 0, entry["skill"] or 0):
            entry.update(skill=skill,maximum=maximum)
        seen = {recipe["name"] for recipe in entry["recipes"]}
        for recipe,rid in learned_recipes(profession):
            info=resolver.resolve(profession,recipe,rid) if resolver else dict(name=recipe)
            if info["name"] not in seen and (not q or all(word in (info["name"]+" "+info.get("aliases","")+" "+name).casefold() for word in q.split())):
                entry["recipes"].append(dict(info,source="Blizzard"))
                seen.add(info["name"])
    for entry in result.values():
        entry["count"] = len(entry["recipes"])
    return sorted(result.values(),key=lambda entry:entry["name"].casefold())

def group_guild_recipes(recipes,overview,profession="",filtered=False):
    """Use the same profession-group model as the character view."""
    groups={}
    for entry in overview:
        if profession and str(entry["id"])!=profession:continue
        groups[entry["id"]]=dict(id=entry["id"],name=entry["name"],recipes=[],people=entry["people"],skill=None,maximum=None)
    for recipe in recipes:
        pid=recipe["professionId"]
        entry=groups.setdefault(pid,dict(id=pid,name=recipe["profession"],recipes=[],people=[],skill=None,maximum=None))
        entry["recipes"].append(recipe)
    result=[]
    for entry in groups.values():
        entry["count"]=len(entry["recipes"])
        if entry["count"] or not filtered:result.append(entry)
    return sorted(result,key=lambda p:p["name"].casefold())

def quest_records(values):
    out=[]
    for v in arr(values,10000):
        d=obj(v);quest=obj(d.get("quest")) or d
        qid=v if type(v) is int else quest.get("id")
        if type(qid) is not int or not 0<qid<=2147483647:continue
        name=label(quest.get("name")) or label(quest.get("title")) or "#"+str(qid)
        zone=label(quest.get("zone")) or label(quest.get("category"))
        out.append(dict(id=qid,name=name,zone=zone,level=number(quest.get("level")),status=label(d.get("status"))))
    return out
QUEST_SOURCE="https://gblaku.github.io/wow-forever-kb/api/quests.json"
def refresh_quest_catalog(connect,testing):
    if testing:return
    now=int(time.time())
    with connect() as db:
        begin_raid_write(db)
        row=db.execute("SELECT value FROM portal_config WHERE name='quest_catalog_attempt'").fetchone()
        if row and now-int(row[0])<86400:return
        db.execute("INSERT INTO portal_config VALUES ('quest_catalog_attempt',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(now),))
    try:
        with _opener.open(Request(QUEST_SOURCE,headers={"Accept":"application/json","User-Agent":"Guildwatch"}),timeout=5) as response:
            raw=response.read(12*1024*1024+1)
        if len(raw)>12*1024*1024:raise ValueError("Quest catalog too large")
        values=json.loads(raw)
        if not isinstance(values,list) or len(values)>20000:raise ValueError("Invalid catalog")
        rows=[]
        for q in values:
            q=obj(q);qid=q.get("id")
            if type(qid) is not int or not 0<qid<=2147483647:continue
            zone=label(q.get("zone"));name=label(q.get("name")) or label(q.get("title"))
            if not name:continue
            lines=[]
            for key,caption in (("quest_giver","Questgeber"),("giver","Questgeber"),("faction","Fraktion"),("required_level","Benötigte Stufe"),("description","Beschreibung"),("objectives","Ziele")):
                val=q.get(key)
                if isinstance(val,str):lines.append(caption+": "+val[:1000])
                elif type(val) is int:lines.append(caption+": "+str(val))
            lv=number(q.get("level",q.get("quest_level")))
            rows.append((qid,name,zone,lv,json.dumps(lines,ensure_ascii=False)))
        if not rows:raise ValueError("Empty catalog")
        with connect() as db:
            db.execute("DELETE FROM armory_quest_catalog")
            execute_many(db,"INSERT INTO armory_quest_catalog VALUES (%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET name=excluded.name,zone=excluded.zone,level=excluded.level,details=excluded.details",rows)
    except (OSError,ValueError,TypeError,KeyError,OverflowError) as exc:log.warning("Quest catalog unavailable (%s)",type(exc).__name__)
def grouped_quests(connect,records,testing):
    from worker_service import worker_mode
    if worker_mode() == "embedded":
        refresh_quest_catalog(connect,testing)
    result={}
    with connect() as db:
        for record in records or []:
            if not isinstance(record,dict):continue
            q=dict(record);qid=q.get("id")
            row=db.execute("SELECT name,zone,level,details FROM armory_quest_catalog WHERE id=%s",(qid,)).fetchone()
            if row:
                if q["name"].startswith("#"):q["name"]=row[0]
                q["zone"]=q.get("zone") or row[1]
                if q.get("level") is None:q["level"]=row[2]
                q["details"]=json.loads(row[3])
            result.setdefault(q.get("zone") or "Zone unbekannt",[]).append(q)
    return [(zone,sorted(qs,key=lambda q:q["name"].casefold())) for zone,qs in sorted(result.items(),key=lambda z:(z[0]=="Zone unbekannt",z[0].casefold()))]

def icon_url(raw):
    if not isinstance(raw,str) or len(raw)>512:return ""
    if raw.startswith("render.worldofwarcraft.com/"):raw="https://"+raw
    try:p=urlsplit(raw)
    except ValueError:return ""
    if p.scheme!="https" or p.netloc!="render.worldofwarcraft.com" or p.query or p.fragment:return ""
    if not re.fullmatch(r"/(?:forever(?:-(?:eu|us))?|eu|us)/icons/(?:18|36|56|64|128)/[a-zA-Z0-9_-]{1,120}\.(?:jpg|jpeg|png|webp)",p.path):return ""
    return raw
# Exact texture names from Forever spell records (not illustrative icons).
SPELL_ICON_NAMES={1279507:"ability_druid_focusedgrowth",1282595:"trade_engineering",1296149:"spell_frost_wisp"}
STAFF_ITEM_IDS=frozenset((266151,266152,266153))

def real_icon_url(value):
    url=icon_url(value)
    if not url:return ""
    stem=urlsplit(url).path.rsplit("/",1)[-1].rsplit(".",1)[0].lower()
    return "" if stem in ("inv_misc_questionmark","questionmark") else url

def clean_icon(data):
    for asset in arr(data.get("assets"),10):
        if obj(asset).get("key") in ("icon","icon-56","icon-raw"):
            value=real_icon_url(asset.get("value"))
            if value:return {"url":value}
    raise ValueError("No valid media URL")
def clean_quest_detail(data):
    # Only game-data text; never HTML or links supplied by an upstream.
    lines=[]
    for key in ("description","log_description","objectives","objective_text"):
        value=data.get(key)
        if isinstance(value,str) and value:lines.append(value[:2000])
        elif isinstance(value,list):
            for v in value[:20]:
                s=label(obj(v).get("description")) or label(v)
                if s:lines.append(s)
        elif isinstance(value,dict):
            s=label(value.get("description")) or label(value)
            if s:lines.append(s)
    return {"name":label(data.get("title")) or label(data.get("name")),"lines":lines[:24],"zone":label(data.get("category"))}
TALENT_BACKGROUNDS={71:161,72:164,73:163,65:382,66:383,70:381,253:361,254:363,255:362,259:182,260:181,261:183,256:201,257:202,258:203,262:261,263:263,264:262,62:81,63:41,64:61,265:302,266:303,267:301,102:283,103:281,104:281,105:282}
def talent_background(spec):
    n=TALENT_BACKGROUNDS.get(spec) if type(spec) is int else None
    return f"https://wow.zamimg.com/images/wow/talents/backgrounds/classic/{n}.jpg" if n else ""
# Forever uses its own specialization IDs. Resolve art by class and localized tree name.
SPEC_ART = {
    "WARRIOR":[("arms|waffen",161,"ability_warrior_savageblow"),("fury|furor",164,"ability_warrior_innerrage"),("protection|schutz",163,"ability_warrior_defensivestance")],
    "PALADIN":[("holy|heilig",382,"spell_holy_holybolt"),("protection|schutz",383,"spell_holy_devotionaura"),("retribution|vergeltung",381,"spell_holy_auraoflight")],
    "HUNTER":[("beast mastery|tierherrschaft",361,"ability_hunter_beasttaming"),("marksmanship|treffsicherheit",363,"ability_marksmanship"),("survival|überleben",362,"ability_hunter_swiftstrike")],
    "ROGUE":[("assassination|meucheln",182,"ability_rogue_eviscerate"),("combat|kampf|outlaw",181,"ability_backstab"),("subtlety|täuschung",183,"ability_stealth")],
    "PRIEST":[("discipline|disziplin",201,"spell_holy_wordfortitude"),("holy|heilig",202,"spell_holy_guardianspirit"),("shadow|schatten",203,"spell_shadow_shadowwordpain")],
    "SHAMAN":[("elemental combat|elemental|elementarkampf|elementar",261,"spell_nature_lightning"),("enhancement|verstärkung",263,"spell_nature_lightningshield"),("restoration|wiederherstellung",262,"spell_nature_magicimmunity")],
    "MAGE":[("arcane|arkan",81,"spell_holy_magicalsentry"),("fire|feuer",41,"spell_fire_firebolt02"),("frost",61,"spell_frost_frostbolt02")],
    "WARLOCK":[("affliction|gebrechen",302,"spell_shadow_deathcoil"),("demonology|dämonologie",303,"spell_shadow_metamorphosis"),("destruction|zerstörung",301,"spell_shadow_rainoffire")],
    "DRUID":[("balance|gleichgewicht",283,"spell_nature_starfall"),("feral combat|feral|wildheit|wilder kampf",281,"ability_racial_bearform"),("restoration|wiederherstellung",282,"spell_nature_healingtouch")],
}
def talent_art(tree,class_token):
    name=str(tree.get("name","")).casefold().strip()
    for aliases,art,icon in SPEC_ART.get(str(class_token).upper(),[]):
        if name in aliases.split("|"):
            return dict(background=f"https://wow.zamimg.com/images/wow/talents/backgrounds/classic/{art}.jpg",icon=f"https://wow.zamimg.com/images/wow/icons/large/{icon}.jpg")
    return dict(background=talent_background(tree.get("spec_id")),icon="")

def install_ui_assets(app,connect):
    app.add_template_filter(lambda spec:local_asset_url(talent_background(spec)),"talent_background")
    def local_talent_art(tree,cls):
        return {key:local_asset_url(value) for key,value in talent_art(tree,cls).items()}
    app.add_template_filter(local_talent_art,"talent_art")
    def signature(region,kind,id):
        secret=app.secret_key.encode() if isinstance(app.secret_key,str) else app.secret_key
        return hmac.new(secret,f"armory-asset-v1:{region}:{kind}:{id}".encode(),hashlib.sha256).hexdigest()
    def asset_url(realm,kind,id):
        parts=realm.split(":")
        if len(parts)!=4 or parts[1] not in ("EU","US") or kind not in ("item","spell","quest") or type(id) is not int or not 0<id<=2147483647:return ""
        region=parts[1].lower()
        return url_for("armory_ui_asset",region=region,kind=kind,id=id,sig=signature(region,kind,id))
    @app.context_processor
    def armory_ui_context():return dict(armory_asset_url=asset_url)
    @app.get("/assets/armory/<region>/<kind>/<int:id>/<sig>")
    def armory_ui_asset(region,kind,id,sig):
        if region not in ("eu","us") or kind not in ("item","spell","quest") or not 0<id<=2147483647 or len(sig)!=64 or not sig.isascii() or not hmac.compare_digest(sig,signature(region,kind,id)):abort(404)
        key=f"ui-{kind}-{id}"
        parser=clean_quest_detail if kind=="quest" else clean_icon
        path=f"/data/wow/quest/{id}" if kind=="quest" else f"/data/wow/media/{kind}/{id}"
        data=static_data(connect,region,key,path,parser,app.testing,budget_prefix="armory-ui-budget",maximum=60)
        if kind=="quest":return jsonify(data or dict(name="",lines=[],zone=""))
        candidates=[]
        primary=real_icon_url(data.get("url")) if isinstance(data,dict) else ""
        if primary:candidates.append(primary)
        if kind=="item":
            # Never mistake a generic question-mark catalog entry for original art.
            if id in STAFF_ITEM_IDS:candidates.append(FOREVER_STAFF_ART)
            if id==271789:candidates.append(FOREVER_HOPE_ART)
            if id==266143:candidates.append(FOREVER_HEXXED_ART)
            # Known tracker quest items need not occur in the auction catalog.
            # Prioritize the audited exact item mapping before unrelated stale
            # or malformed metadata can exhaust the four-source budget.
            from quest_tracker import TRACKER_ITEM_ICON_NAMES
            candidates.extend(named_icon_sources(TRACKER_ITEM_ICON_NAMES.get(id)))
            with connect() as db:
                row=db.execute("SELECT icon FROM item_catalog WHERE id=%s",(id,)).fetchone()
                names=[row[0]] if row else []
                for table in ("item_tooltips","item_tooltips_en"):
                    cached=db.execute("SELECT payload FROM "+table+" WHERE id=%s",(id,)).fetchone()
                    if cached:
                        try:
                            value=json.loads(cached[0])
                            if isinstance(value,dict) and value.get("id")==id:names.append(value.get("icon"))
                        except (ValueError,TypeError):pass
            for name in names:candidates.extend(named_icon_sources(name))
        elif id in SPELL_ICON_NAMES:
            if id==1279507:candidates.append(FOREVER_COMMUNE_ART)
            candidates.extend(named_icon_sources(SPELL_ICON_NAMES[id]))
        if primary:
            # Try the exact filename on the existing alternate CDN for named
            # textures only, not a guessed mapping for numeric file IDs.
            name=urlsplit(primary).path.rsplit("/",1)[-1].rsplit(".",1)[0].lower()
            if not name.isdecimal():candidates.extend(named_icon_sources(name))
        return serve_candidates(app,candidates)
