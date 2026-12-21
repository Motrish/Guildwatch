from database import begin_raid_write, raid_write_lock, json_array_select
from blizzard_config import configured_for, settings_for
"""Bounded, opt-in Forever profile sections. No arbitrary upstream links are followed."""
import json, time, os, re, math
from functools import lru_cache
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request
from urllib.error import HTTPError
from http.client import HTTPSConnection, HTTPException
from blizzard_config import configured
from armory import credentials, read_json, character_slug, character_matches, log
from localization import wow_locale, locale_key, region_locale
import character_history

SECTIONS={"statistics":"Werte","specializations":"Spezialisierungen","professions":"Berufe","reputations":"Ruf","pvp-summary":"PvP","quests":"Quests","quests/completed":"Abgeschlossene Quests","character-media":"Charakterbild"}
def identity(realm,name):
    parts=realm.split(":")
    region=parts[1].lower() if len(parts)==4 and parts[0]=="Forever" else ""
    slug=character_slug(name)
    return (region,slug) if region in ("eu","us") and slug else None
def obj(x):return x if isinstance(x,dict) else {}
def arr(x,n=3000):return x[:n] if isinstance(x,list) else []
def label(x):
    if isinstance(x,str):return x[:300]
    if isinstance(x,dict):
        from localization import data_language
        langs=("en_US","de_DE") if data_language()=="en" else ("de_DE","en_US")
        if isinstance(x.get("name"),dict):
            value=label(x["name"])
            if value:return value
        for k in ("name",*langs,"type"):
            if isinstance(x.get(k),str):return x[k][:300]
    return ""
def positive_talent_id(x):
    return x if type(x) is int and 0<x<=2147483647 else 0
def talent_rank(x):
    return x if type(x) is int and 0<=x<=100 else None
def number(x):
    return x if type(x) in (int,float) and math.isfinite(x) and abs(x)<=10**15 else None
def media_url(value,region):
    if not isinstance(value,str) or len(value)>512 or region not in ("eu","us"):return ""
    match=re.fullmatch(r"(?:https://)?render\.worldofwarcraft\.com(/forever-"+region+r"/character/[0-9]+/[0-9]+-(?:avatar|avatar-sd|inset|main|main-raw|main-sd-raw)\.(?:png|jpg|jpeg|webp))",value)
    return "https://render.worldofwarcraft.com"+match.group(1) if match else ""
STAT_LABELS=dict(health="Lebenspunkte",power="Ressource",strength="Stärke",agility="Beweglichkeit",intellect="Intelligenz",stamina="Ausdauer",spirit="Willenskraft",spell_healing="Zauberheilung",spell_power="Zauberschaden",armor="Rüstung",defense="Verteidigung",attack_power="Angriffskraft",mana_regen="Manaregeneration",mana_regen_combat="Manaregeneration im Kampf",spell_crit="Zauberkritisch",melee_crit="Nahkampfkritisch",ranged_crit="Fernkampfkritisch",spell_hit="Zaubertreffer",melee_hit="Nahkampftreffer",ranged_hit="Fernkampftreffer",fire_resistance="Feuerwiderstand",nature_resistance="Naturwiderstand",frost_resistance="Frostwiderstand",shadow_resistance="Schattenwiderstand",arcane_resistance="Arkanwiderstand")
def stat_value(v):
    if number(v) is not None:return str(round(v,2))
    if isinstance(v,dict):
        return " · ".join(k+": "+str(round(v[k],2)) for k in ("effective","base","rating","rating_bonus","value","total","bonus","percent","percentage") if number(v.get(k)) is not None)
    return ""
def names(values):
    result=[]
    for v in arr(values):
        if isinstance(v,str) and v.strip():result.append(v.strip()[:300]);continue
        if type(v) is int and v>0:result.append("#"+str(v));continue
        d=obj(v); name=label(d.get("name")) or next((label(d.get(k)) for k in ("achievement","quest","mount","pet","toy","species","recipe","spell") if label(d.get(k))),"")
        if not name and type(d.get("id")) is int:name="#"+str(d["id"])
        if name:result.append(name)
    return result
def clean(section,data,slug,region):
    if not isinstance(data,dict):raise ValueError("Invalid response")
    if "character" in data and not character_matches(data["character"],slug):raise ValueError("Character mismatch")
    if section=="character-media":
        assets={v.get("key"):media_url(v.get("value"),region) for v in arr(data.get("assets"),10) if isinstance(v,dict) and isinstance(v.get("key"),str)}
        render=assets.get("main-raw") or assets.get("main-sd-raw") or assets.get("main") or assets.get("inset") or ""
        avatar=assets.get("avatar") or assets.get("avatar-sd") or ""
        if not render and not avatar:raise ValueError("No usable character media URL")
        return {"render":render,"avatar":avatar,"fallbacks":list(dict.fromkeys(v for v in (assets.get("main-sd-raw"),assets.get("main"),assets.get("inset"),avatar) if v and v!=render))}
    if section=="statistics":
        return {"rows":[{"key":k,"name":STAT_LABELS.get(k,k.replace("_"," ").capitalize()),"value":stat_value(v)} for k,v in data.items() if not k.startswith("_") and k!="character" and stat_value(v)]+([{"key":"power_type","name":"Ressourcentyp","value":label(data.get("power_type"))}] if label(data.get("power_type")) else [])}
    if section=="reputations":
        result=[]
        for v in arr(data.get("reputations"),300):
            d=obj(v);s=obj(d.get("standing"));name=label(d.get("faction"))
            if not name:continue
            val=number(s.get("value"));maximum=number(s.get("max"));minimum=number(s.get("min")) or 0
            pct=round(max(0,min(100,100*(val-minimum)/(maximum-minimum)))) if val is not None and maximum is not None and maximum>minimum else None
            result.append(dict(id=obj(d.get("faction")).get("id"),name=name,standing=label(s.get("name")),value=val,maximum=maximum,percent=pct))
        return {"reputations":result}
    if section=="specializations":
        groups=[]
        for v in arr(data.get("specialization_groups"),4):
            d=obj(v);trees=[]
            for t in arr(d.get("specializations") or d.get("talent_trees"),12):
                tr=obj(t);talents=[]
                for a in arr(tr.get("talents") or tr.get("selected_talents"),200):
                    a=obj(a);tip=obj(a.get("tooltip"))
                    talent=obj(a.get("talent")) or obj(tip.get("talent"))
                    spell=obj(a.get("spell_tooltip")) or obj(tip.get("spell_tooltip"))
                    name=label(talent) or label(spell.get("spell")) or label(a.get("name"))
                    tid=positive_talent_id(talent.get("id"))
                    node_id=positive_talent_id(a.get("node_id") or obj(a.get("node")).get("id"))
                    if not name and tid:name="#"+str(tid)
                    if name or tid or node_id:
                        talents.append(dict(id=tid,node_id=node_id,spell_id=positive_talent_id(obj(spell.get("spell")).get("id")),name=name,description=label(spell.get("description")),rank=talent_rank(a.get("rank",a.get("talent_rank"))),row=number(a.get("row")),column=number(a.get("column"))))
                points=talent_rank(tr.get("spent_points",tr.get("points_spent")))
                trees.append(dict(spec_id=positive_talent_id(obj(tr.get("specialization")).get("id")),name=label(tr.get("specialization_name")) or label(tr.get("specialization")) or label(tr.get("talent_tree")) or label(tr.get("name")) or "Talentgruppe",points=points,talents=talents))
            groups.append(dict(active=d.get("is_active") is True,name=label(d.get("name")),slot=len(groups)+1,trees=trees))
        return {"groups":groups,"layout_version":3}
    if section=="professions":
        if not any(isinstance(data.get(key),list) for key in ("primaries","secondaries")):
            raise ValueError("Unexpected profession response")
        result=[]
        for v in arr(data.get("primaries"),20)+arr(data.get("secondaries"),20):
            d=obj(v);p=obj(d.get("profession"));name=label(p)
            if not name:continue
            tiers=arr(d.get("tiers"),30) or [d]
            for t in tiers:
                t=obj(t);raw_recipes=t.get("known_recipes") or t.get("recipes")
                recipes=names(raw_recipes)
                from recipe_assets import positive_id
                recipe_ids={}
                for raw in arr(raw_recipes):
                    d=obj(raw); nested=obj(d.get("recipe"))
                    rid=positive_id(raw if type(raw) is int else nested.get("id") or d.get("id"))
                    labels=names([raw])
                    if rid and labels:recipe_ids[labels[0]]=rid
                result.append(dict(id=p.get("id") if type(p.get("id")) is int else 0,name=name,tier=label(t.get("tier")),skill=number(t.get("skill_points",t.get("skill"))),maximum=number(t.get("max_skill_points",t.get("max_skill"))),recipes=recipes,recipe_ids=recipe_ids))
        return {"professions":result}
    if section=="quests":
        from armory_ui import quest_records
        return {"active":names(data.get("in_progress")),"completed":names(data.get("completed")),"active_records":quest_records(data.get("in_progress")),"active_count":len(data["in_progress"]) if isinstance(data.get("in_progress"),list) else None,"completed_count":len(data["completed"]) if isinstance(data.get("completed"),list) else None}
    if section=="quests/completed":
        values=data.get("quests")
        if not isinstance(values,list):raise ValueError("Completed quests missing")
        from armory_ui import quest_records
        return {"total":len(values),"names":names(values),"records":quest_records(values)}
    if section=="achievements":
        return {"total":number(data.get("total_quantity")),"points":number(data.get("total_points")),"names":names([v for v in arr(data.get("achievements")) if obj(v).get("completed_timestamp")])}
    if section.startswith("collections/"):
        key=section.split("/")[1];values=arr(data.get(key))
        return {"total":len(values),"names":names(values)}
    if section=="pvp-summary":
        rank=obj(data.get("pvp_rank"));rank_id=rank.get("rank") if type(rank.get("rank")) is int else rank.get("id")
        if type(data.get("pvp_rank")) is int:rank_id=data["pvp_rank"]
        rows=[]
        for k,title in (("honorable_kills","Ehrenhafte Siege"),("honor","Ehre"),("honor_level","Ehrenstufe"),("pvp_rank","PvP-Rang")):
            value=data.get(k);display=stat_value(value) or label(value)
            if k=="honorable_kills" and isinstance(value,dict):
                for key,caption in (("lifetime","Ehrenhafte Siege gesamt"),("today","Heute"),("yesterday","Gestern"),("this_week","Diese Woche"),("last_week","Letzte Woche")):
                    if number(value.get(key)) is not None:rows.append(dict(name=caption,value=str(value[key])))
            if display:rows.append(dict(name=title,value=display))
        maps=[]
        for v in arr(data.get("pvp_map_statistics"),100):
            d=obj(v);stats=obj(d.get("match_statistics"));name=label(d.get("pvp_map")) or label(d.get("map"))
            if name:maps.append(dict(name=name,value=stat_value(stats),stats=[dict(name=caption,value=stats[k]) for k,caption in (("played","Gespielt"),("won","Gewonnen"),("lost","Verloren"),("draw","Unentschieden")) if number(stats.get(k)) is not None]))
        return dict(rows=rows,rank=rank_id if type(rank_id) is int and 1<=rank_id<=14 else 0,rank_name=label(rank.get("title")) or label(rank),maps=maps)
    raise ValueError("Unknown section")
def profile_section_url(region,slug,section,locale):
    """Fixed Blizzard origins, a single encoded character segment and enumerated paths."""
    if region=="eu":
        base="https://eu.api.blizzard.com/profile/wow/character/"
        namespace="profile-forever-eu"
    elif region=="us":
        base="https://us.api.blizzard.com/profile/wow/character/"
        namespace="profile-forever-us"
    else:
        raise ValueError("Invalid profile region")
    # Translate each permitted selector to a literal endpoint, never concatenate the caller selector.
    if section=="statistics":
        endpoint="statistics"
    elif section=="specializations":
        endpoint="specializations"
    elif section=="professions":
        endpoint="professions"
    elif section=="reputations":
        endpoint="reputations"
    elif section=="pvp-summary":
        endpoint="pvp-summary"
    elif section=="quests":
        endpoint="quests"
    elif section=="quests/completed":
        endpoint="quests/completed"
    elif section=="character-media":
        endpoint="character-media"
    else:
        raise ValueError("Invalid profile section")
    if not slug or character_slug(slug)!=slug:
        raise ValueError("Invalid profile path")
    if endpoint=="character-media":
        locale="de_DE" if region=="eu" else "en_US"
    if locale not in ("de_DE","en_US"):
        raise ValueError("Invalid profile locale")
    return base+quote(slug,safe="")+"/"+endpoint+"?"+urlencode({"namespace":namespace,"locale":locale})

def read_profile_section(region,slug,section,locale,token):
    """Send only an origin-form request to a literal TLS authority; never follow redirects."""
    url=profile_section_url(region,slug,section,locale)
    parts=urlsplit(url)
    if region=="eu":
        connection=HTTPSConnection("eu.api.blizzard.com",timeout=4)
    elif region=="us":
        connection=HTTPSConnection("us.api.blizzard.com",timeout=4)
    else:
        raise ValueError("Invalid profile region")
    try:
        # Validated path is encoded as a single character segment; query is encoded separately.
        connection.request("GET",parts.path+"?"+parts.query,headers={
            "Authorization":"Bearer "+token,"Accept":"application/json"})
        response=connection.getresponse()
        if response.status!=200:
            raise HTTPError(url,response.status,"Profile request failed",None,None)
        raw=response.read(1024*1024+1)
        if len(raw)>1024*1024:
            raise ValueError("Armory response too large")
        data=json.loads(raw)
        if not isinstance(data,dict):
            raise ValueError("Invalid response")
        return data
    finally:
        connection.close()

def section_data(connect,realm,name,section,testing=False,*,background=False):
    key=identity(realm,name)
    if not key or section not in SECTIONS:return None
    region,slug=key;now=int(time.time())
    locale=wow_locale(region)
    cache_section=locale_key(section,region,locale) if section!="character-media" else section
    args=(region,slug,cache_section)
    with connect() as db:
        row=db.execute("SELECT fetched,payload FROM armory_sections WHERE region=%s AND slug=%s AND section=%s",args).fetchone()
    if row and now-row[0]<21600:
        cached=json.loads(row[1])
        current=(section!="character-media" or ((cached.get("render") or cached.get("avatar")) and "fallbacks" in cached)) and (section!="quests" or "active_records" in cached) and (section!="quests/completed" or "records" in cached) and (section!="pvp-summary" or "rank" in cached) and (section!="specializations" or cached.get("layout_version")==3)
        if current or testing:return dict(stamp=row[0],data=cached)
    if testing or not configured_for(connect):
        if section=="professions" and cache_section!=section:
            with connect() as db:
                fallback=db.execute("SELECT fetched,payload FROM armory_sections WHERE region=%s AND slug=%s AND section=%s",(region,slug,section)).fetchone()
            if fallback and now-fallback[0]<7*86400:return dict(stamp=fallback[0],data=json.loads(fallback[1]),fallback_locale=True)
        return None
    with connect() as db:
        begin_raid_write(db)
        budget="armory-budget:"+str(now//60)
        count=db.execute("SELECT value FROM portal_config WHERE name=%s",(budget,)).fetchone()
        attempt=db.execute("SELECT attempted FROM armory_section_attempt WHERE region=%s AND slug=%s AND section=%s",args).fetchone()
        limit = 8 if background else 12
        allowed=(not count or int(count[0])<limit) and (not attempt or now-attempt[0]>=900)
        if allowed:
            db.execute("DELETE FROM portal_config WHERE name LIKE %s AND name<>%s",("armory-budget:%",budget,))
            db.execute("INSERT INTO portal_config VALUES (%s, '1') ON CONFLICT(name) DO UPDATE SET value=CAST(CAST(portal_config.value AS BIGINT)+1 AS TEXT)",(budget,))
            db.execute("INSERT INTO armory_section_attempt VALUES (%s,%s,%s,%s) ON CONFLICT(region,slug,section) DO UPDATE SET attempted=excluded.attempted",(*args,now))
            db.execute("DELETE FROM armory_section_attempt WHERE attempted<%s",(now-7*86400,))
            db.execute("DELETE FROM armory_section_attempt WHERE (region,slug,section) IN (SELECT region,slug,section FROM armory_section_attempt ORDER BY attempted DESC,region,slug,section LIMIT 2147483647 OFFSET 20000)")
    if allowed:
        profile_request=False
        try:
            token=credentials(settings_for(connect))
            if token:
                profile_request=True
                raw=read_profile_section(region,slug,section,locale,token)
                profile_request=False
                data=clean(section,raw,slug,region)
                payload=json.dumps(data,ensure_ascii=False,allow_nan=False)
                if len(payload.encode())>256*1024:raise ValueError("Section too large")
                with connect() as db:
                    if section=="professions":
                        from recipe_activity import record_snapshot
                        record_snapshot(db,region,slug,now,raw)
                    db.execute("INSERT INTO armory_sections VALUES (%s,%s,%s,%s,%s) ON CONFLICT(region,slug,section) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",(*args,now,payload))
                    if section=="statistics" and locale==region_locale(region):
                        character_history.record_stats(db,region,slug,now,data.get("rows",[]))
                    db.execute("DELETE FROM armory_sections WHERE fetched<%s",(now-7*86400,))
                    db.execute("""DELETE FROM armory_sections WHERE (region,slug,section) IN (SELECT region,slug,section FROM armory_sections WHERE (section='professions' OR section LIKE %s)=%s
                        ORDER BY fetched DESC,region,slug,section LIMIT 2147483647 OFFSET 5000)""", ("professions:%",section=="professions"))
                return dict(stamp=now,data=data)
        except (OSError,HTTPException,ValueError,TypeError,KeyError,OverflowError) as exc:
            if profile_request and isinstance(exc,HTTPError) and exc.code==404:
                with connect() as db:
                    db.execute("UPDATE armory_section_attempt SET attempted=%s WHERE region=%s AND slug=%s AND section=%s AND attempted=%s",(now+21600-900,*args,now))
            log.warning("Armory section %s failed (%s, HTTP %s)",section,type(exc).__name__,exc.code if isinstance(exc,HTTPError) else "-")
    if row and now-row[0]<7*86400:return dict(stamp=row[0],data=json.loads(row[1]))
    if section=="professions" and cache_section!=section:
        with connect() as db:
            fallback=db.execute("SELECT fetched,payload FROM armory_sections WHERE region=%s AND slug=%s AND section=%s",(region,slug,section)).fetchone()
        if fallback and now-fallback[0]<7*86400:return dict(stamp=fallback[0],data=json.loads(fallback[1]),fallback_locale=True)
    return None
def record_equipment(db,region,slug,stamp,items):
    """Keep distinct successful equipment states so same-day changes stay visible."""
    raid_write_lock(db)
    payload = json.dumps([
        dict(slot=i.get("slot",""),slotType=i.get("slotType",""),id=i["id"],
             name=i["name"],quality=i.get("quality",1),level=i.get("level",0))
        for i in items
    ],ensure_ascii=False)
    previous = db.execute("""SELECT payload FROM armory_gear_samples
        WHERE region=%s AND slug=%s ORDER BY fetched DESC LIMIT 1""",(region,slug)).fetchone()
    if not previous or payload != previous[0]:
        db.execute("INSERT INTO armory_gear_samples VALUES (%s,%s,%s,%s) ON CONFLICT(region,slug,fetched) DO NOTHING",(region,slug,stamp,payload))
    days,maximum,_=character_history.limits()
    db.execute("DELETE FROM armory_gear_samples WHERE fetched<%s",(int(time.time())-days*86400,))
    db.execute("""DELETE FROM armory_gear_samples WHERE (region,slug,fetched) IN (SELECT region,slug,fetched FROM armory_gear_samples ORDER BY fetched DESC,region,slug,fetched LIMIT 2147483647 OFFSET %s)""",(maximum,))


def guild_equipment_changes(connect,realm,roster,*,include_legacy=True):
    """Compare consecutive known states. A first observation cannot prove a change."""
    from wow_assets import FALLBACK

    people = {key[1]: player for player in roster if (key := identity(realm,player["name"]))}
    if not people:
        return []
    region = identity(realm,next(iter(people.values()))["name"])[0]
    since = int(time.time())-90*86400
    with connect() as db:
        records = db.execute("""
            WITH members(slug) AS ("""+json_array_select(db)+""")
            SELECT s.slug,s.fetched,s.payload FROM members m JOIN armory_gear_samples s USING(slug)
            WHERE s.region=%s AND s.fetched>=%s
            UNION ALL
            SELECT h.slug,h.day*86400,h.payload FROM members m JOIN armory_history h USING(slug)
            WHERE h.region=%s AND h.day*86400>=%s AND %s
            AND h.day<COALESCE((SELECT MIN(s.fetched)/86400 FROM armory_gear_samples s
                               WHERE s.region=h.region AND s.slug=h.slug),9999999)
            ORDER BY 1,2
        """,(json.dumps(list(people)),region,since,region,since,include_legacy)).fetchall()
        catalog = {item:(name,icon,quality) for item,name,icon,quality in db.execute(
            "SELECT id,name,icon,quality FROM item_catalog")}
    result = []
    previously_seen = set()
    previous_slots = {}
    previous_slug = None
    for slug,stamp,payload in records:
        current = json.loads(payload)
        current_items = {i["id"] for i in current}
        if slug != previous_slug:
            previously_seen = set()
        else:
            added = current_items - previously_seen
            person = people[slug]
            for item in current:
                if item["id"] not in added:
                    continue
                added.remove(item["id"])
                name,icon,quality = catalog.get(item["id"],(item["name"],FALLBACK,0))
                quality = item.get("quality",quality)
                if quality >= 4:
                    prior = previous_slots.get(item.get("slotType")) or previous_slots.get(item.get("slot"))
                    result.append(dict(character=person["name"],classToken=person.get("classToken",""),
                                       itemId=item["id"],itemName=item.get("name") or name,quality=quality,
                                       icon=icon or FALLBACK,timestamp=stamp,detail=item.get("slot",""),
                                       previous=prior["name"] if prior else "",source="armory"))
        previously_seen.update(current_items)
        previous_slots = {slot: item for item in current for slot in (item.get("slotType"),item.get("slot")) if slot}
        previous_slug = slug
    return result


def history(connect,realm,name,gear):
    key=identity(realm,name)
    if not key:return []
    from localization import region_locale
    now=int(time.time());stamp=gear.get("stamp",0) if wow_locale(key[0])==region_locale(key[0]) else 0
    with connect() as db:
        if gear.get("items") and now-86400<stamp<=now:
            payload=json.dumps([dict(slot=i.get("slot"),id=i["id"],name=i["name"],level=i.get("level",0)) for i in gear["items"]],ensure_ascii=False)
            db.execute("INSERT INTO armory_history VALUES (%s,%s,%s,%s) ON CONFLICT(region,slug,day) DO UPDATE SET payload=excluded.payload",(*key,stamp//86400,payload))
            db.execute("DELETE FROM armory_history WHERE day<%s",(now//86400-90,))
            db.execute("DELETE FROM armory_history WHERE (region,slug,day) IN (SELECT region,slug,day FROM armory_history ORDER BY day DESC,region,slug,day LIMIT 2147483647 OFFSET 10000)")
        records=db.execute("SELECT day,payload FROM armory_history WHERE region=%s AND slug=%s ORDER BY day DESC LIMIT 90",key).fetchall()
    result=[]
    for idx,(day,payload) in enumerate(records):
        current=json.loads(payload)
        prev={i["slot"]:i["id"] for i in json.loads(records[idx+1][1])} if idx+1<len(records) else None
        changes=[i for i in current if prev is None or prev.get(i["slot"])!=i["id"]]
        result.append(dict(stamp=day*86400,changes=changes,initial=prev is None))
    return result

def static_data(connect,region,key,path,parser,testing,budget_prefix="armory-budget",maximum=12):
    localized=path.startswith(("/data/wow/talent-tree/","/data/wow/playable-class/","/data/wow/playable-specialization/"))
    locale=wow_locale(region) if localized else ("de_DE" if region=="eu" else "en_US")
    if localized:key=locale_key(key,region,locale)
    now=int(time.time())
    with connect() as db:
        row=db.execute("SELECT fetched,payload FROM armory_static WHERE region=%s AND key=%s",(region,key)).fetchone()
        if row and now-row[0]<86400:return json.loads(row[1])
    if testing or not configured_for(connect):return json.loads(row[1]) if row else None
    with connect() as db:
        begin_raid_write(db)
        budget=budget_prefix+":"+str(now//60)
        count=db.execute("SELECT value FROM portal_config WHERE name=%s",(budget,)).fetchone()
        attempt=db.execute("SELECT attempted FROM armory_section_attempt WHERE region=%s AND slug='@static' AND section=%s",(region,key)).fetchone()
        if (count and int(count[0])>=maximum) or (attempt and now-attempt[0]<900):return json.loads(row[1]) if row else None
        db.execute("DELETE FROM portal_config WHERE name LIKE %s AND name<>%s",(budget_prefix+":%",budget))
        db.execute("INSERT INTO portal_config VALUES (%s, '1') ON CONFLICT(name) DO UPDATE SET value=CAST(CAST(portal_config.value AS BIGINT)+1 AS TEXT)",(budget,))
        db.execute("INSERT INTO armory_section_attempt VALUES (%s,'@static',%s,%s) ON CONFLICT(region,slug,section) DO UPDATE SET attempted=excluded.attempted",(region,key,now))
        db.execute("DELETE FROM armory_section_attempt WHERE attempted<%s",(now-7*86400,))
        db.execute("DELETE FROM armory_section_attempt WHERE (region,slug,section) IN (SELECT region,slug,section FROM armory_section_attempt ORDER BY attempted DESC,region,slug,section LIMIT 2147483647 OFFSET 30000)")
    try:
        token=credentials(settings_for(connect))
        data=parser(read_json(Request(f"https://{region}.api.blizzard.com"+path+"?"+urlencode({"namespace":"static-forever-"+region,"locale":locale}),headers={"Authorization":"Bearer "+token,"Accept":"application/json"})))
        if not data:raise ValueError("Empty static data")
        payload=json.dumps(data,ensure_ascii=False,allow_nan=False)
        if len(payload.encode())>256*1024:raise ValueError("Static data too large")
        with connect() as db:
            db.execute("INSERT INTO armory_static VALUES (%s,%s,%s,%s) ON CONFLICT(region,key) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",(region,key,now,payload))
            db.execute("DELETE FROM armory_static WHERE fetched<%s",(now-7*86400,))
            db.execute("DELETE FROM armory_static WHERE (region,key) IN (SELECT region,key FROM armory_static ORDER BY fetched DESC,region,key LIMIT 2147483647 OFFSET 20000)")
            db.execute("DELETE FROM armory_section_attempt WHERE attempted<%s",(now-7*86400,))
            db.execute("DELETE FROM armory_section_attempt WHERE (region,slug,section) IN (SELECT region,slug,section FROM armory_section_attempt ORDER BY attempted DESC,region,slug,section LIMIT 2147483647 OFFSET 30000)")
        return data
    except (OSError,ValueError,TypeError,KeyError,OverflowError) as exc:log.warning("Armory talent layout unavailable (%s)",type(exc).__name__)
    return json.loads(row[1]) if row and now-row[0]<7*86400 else None
def tree_index(raw):
    out={}
    for v in arr(raw.get("spec_talent_trees"),100):
        href=obj(obj(v).get("key")).get("href","")
        # Extract numeric IDs only; never request a supplied URL.
        match=re.search(r"/talent-tree/([0-9]{1,8})/playable-specialization/([0-9]{1,8})(?:[?]|$)",href) if isinstance(href,str) else None
        if match:out[match[2]]=int(match[1])
    return out
def tree_nodes(raw):
    """Retain the real trait node IDs, rank variants and prerequisite links."""
    result=[]
    for v in arr(raw.get("spec_talent_nodes"),200):
        d=obj(v);ranks=arr(d.get("ranks"),20)
        row,col=d.get("display_row"),d.get("display_col")
        if type(row) is not int or type(col) is not int or not 0<=row<=1000 or not 0<=col<=1000:continue
        variants=[]
        for i,rank in enumerate(ranks):
            rank=obj(rank)
            tips=[obj(rank.get("tooltip")) or rank]+[obj(t) for t in arr(rank.get("choice_of_tooltips") or rank.get("choices"),8)]
            for tip in tips:
                talent=obj(tip.get("talent"));spell=obj(tip.get("spell_tooltip"))
                tid=positive_talent_id(talent.get("id"))
                name=label(talent) or label(spell.get("spell"))
                if not name or not tid:continue
                variants.append(dict(id=tid,rank=talent_rank(rank.get("rank")) or i+1,spell_id=positive_talent_id(obj(spell.get("spell")).get("id")),name=name,description=label(spell.get("description"))))
        if not variants:continue
        first=variants[0]
        result.append(dict(id=first["id"],node_id=positive_talent_id(d.get("id")),spell_id=first["spell_id"],row=row,column=col,name=first["name"],max_rank=max(v["rank"] for v in variants),description=first["description"],variants=variants,locked_by=[x for x in arr(d.get("locked_by"),100) if positive_talent_id(x)],unlocks=[x for x in arr(d.get("unlocks"),100) if positive_talent_id(x)]))
    if result:
        # Forever positions can be relative to the full class canvas, not to
        # an individual four-column tree. Preserve gaps within each tree.
        cols=sorted({n["column"] for n in result})
        lo,hi=cols[0],cols[-1]
        if hi-lo<=3:
            offset=(lo-1)//4*4 if lo>0 else -1
            if hi-offset>4 or lo-offset<1:offset=lo-1
            for n in result:n["column"]-=offset
        elif len(cols)<=4:
            mapping={c:i+1 for i,c in enumerate(cols)}
            for n in result:n["column"]=mapping[n["column"]]
        else:
            # Preserve the data rather than drop nodes. Wider grids are explicit.
            for n in result:n["column"]-=lo-1
        rows=sorted({n["row"] for n in result})
        if rows[-1]-rows[0]>20:
            mapping={r:i+1 for i,r in enumerate(rows)}
            for n in result:n["row"]=mapping[n["row"]]
        elif rows[0]==0 or rows[-1]>20:
            for n in result:n["row"]-=rows[0]-1
    return result

def layout_talent_tree(tree,nodes):
    chosen={t["id"]:t for t in tree.get("talents",[]) if t.get("id")}
    chosen_nodes={t["node_id"]:t for t in tree.get("talents",[]) if t.get("node_id")}
    used=set()
    placed=[]
    talents=tree.get("talents",[])
    from collections import Counter
    spell_counts=Counter()
    name_counts=Counter()
    for node in nodes:
        variants=node.get("variants") or [node]
        spell_counts.update({v["spell_id"] for v in variants if v.get("spell_id")})
        name_counts.update({str(v["name"]).casefold() for v in variants if v.get("name")})
    direct_ids={v["id"] for node in nodes for v in (node.get("variants") or [node])}
    direct_nodes={node.get("node_id") for node in nodes if node.get("node_id")}
    unmatched=[t for t in talents if t.get("id") not in direct_ids and t.get("node_id") not in direct_nodes]
    def unique_match(n,variants):
        spells={v.get("spell_id") for v in variants if v.get("spell_id") and spell_counts[v["spell_id"]]==1}
        matches=[t for t in unmatched if t.get("spell_id") in spells and t.get("id") not in used]
        if len(matches)==1:return matches[0]
        names={str(v["name"]).casefold() for v in variants if v.get("name") and name_counts[str(v["name"]).casefold()]==1}
        matches=[t for t in unmatched if str(t.get("name","")).casefold() in names and t.get("id") not in used]
        return matches[0] if len(matches)==1 else None
    for n in nodes:
        variants=n.get("variants") or [n]
        known=[chosen[v["id"]] for v in variants if v["id"] in chosen]
        if n.get("node_id") in chosen_nodes:known.append(chosen_nodes[n["node_id"]])
        if not known:
            match=unique_match(n,variants)
            if match:known.append(match)
        learned=max(known,key=lambda t:t.get("rank") or 0) if known else {}
        rank=learned.get("rank") or 0
        used.update(t.get("id") for t in known)
        variant=next((v for v in variants if v.get("id")==learned.get("id") and v.get("rank")==rank),None) or next((v for v in variants if v.get("rank")==rank),None) or variants[0]
        node=dict(n,rank=rank,name=learned.get("name") or variant.get("name") or n["name"],spell_id=learned.get("spell_id") or variant.get("spell_id"),description=learned.get("description") or variant.get("description",""))
        placed.append(node)
    if not placed:return
    tree["nodes"]=placed
    tree["columns"]=max(4,max(n["column"] for n in placed))
    tree["rows"]=max(7,max(n["row"] for n in placed))
    by_node={n["node_id"]:n for n in placed if n.get("node_id")}
    pairs={(before,n["node_id"]) for n in placed if n.get("node_id") for before in n.get("locked_by",[])}
    pairs.update((n["node_id"],after) for n in placed if n.get("node_id") for after in n.get("unlocks",[]))
    edges=[]
    for source,target in sorted(pairs):
        s,t=by_node.get(source),by_node.get(target)
        if not s or not t or source==target or t["row"]<=s["row"]:continue
        x1,y1=s["column"]*100-50,s["row"]*100-17
        x2,y2=t["column"]*100-50,t["row"]*100-88
        mid=(y1+y2)/2
        points=f"{x1},{y1} {x1},{mid} {x2},{mid} {x2},{y2}"
        head=f"{x2-8},{y2-9} {x2},{y2} {x2+8},{y2-9}"
        edges.append(dict(points=points,head=head,active=s["rank"]>=s["max_rank"] and t["rank"]>0))
    tree["edges"]=edges
    tree["unplaced"]=[t for t in tree.get("talents",[]) if t.get("rank") and t.get("id") not in used]

def playable_specs(raw):
    result=[]
    for item in arr(raw.get("specializations") or raw.get("playable_specializations"),100):
        spec=obj(item);sid=positive_talent_id(spec.get("id"));name=label(spec)
        if sid and name:result.append(dict(id=sid,name=name))
    return result

def complete_class_trees(groups,class_token,metadata,language):
    from characters import TREE_NAMES,named_tree
    names=TREE_NAMES.get(class_token,[])
    if not names:return
    discovered={}
    for group in groups:
        for tree in group.get("trees",[]):
            key=named_tree(class_token,tree.get("name"))
            if key and tree.get("spec_id"):discovered[key]=tree["spec_id"]
    for spec in metadata or []:
        key=named_tree(class_token,spec["name"])
        if key:discovered.setdefault(key,spec["id"])
    for group in groups:
        existing={}
        extras=[]
        for tree in group.get("trees",[]):
            key=named_tree(class_token,tree.get("name")) or next((k for k,sid in discovered.items() if sid==tree.get("spec_id")),"")
            if key and key not in existing:existing[key]=tree
            else:extras.append(tree)
        ordered=[]
        for key,de,en in names:
            tree=existing.get(key) or dict(spec_id=discovered.get(key),name=en if language=="en" else de,points=0,talents=[])
            tree["tree_key"]=key
            if not tree.get("spec_id"):tree["spec_id"]=discovered.get(key)
            ordered.append(tree)
        group["trees"]=ordered+extras

def attach_layouts(connect,realm,name,detail,testing,class_token="",preferences=None):
    key=identity(realm,name)
    if not key or not detail:return
    from characters import CLASS_IDS, spec_tree
    from localization import data_language
    region=key[0]
    groups=detail["data"].get("groups",[])
    index=static_data(connect,region,"tree-index-v3","/data/wow/talent-tree/index",tree_index,testing)
    cls=CLASS_IDS.get(class_token)
    metadata=static_data(connect,region,"class-specs-v1-"+str(cls),f"/data/wow/playable-class/{cls}",playable_specs,testing) if cls else []
    # Some class documents omit specialization links. Use the global spec
    # index only for names unique across classes, not ambiguous Holy/Protection.
    if cls and len(metadata or [])<3:
        from characters import TREE_NAMES,named_tree
        all_specs=static_data(connect,region,"all-specs-v1","/data/wow/playable-specialization/index",playable_specs,testing) or []
        metadata=list(metadata or [])
        known={named_tree(class_token,s["name"]) for s in metadata}
        known.update(named_tree(class_token,t.get("name")) for g in groups for t in g.get("trees",[]) if t.get("spec_id"))
        def spec_class(raw):
            cid=positive_talent_id(obj(raw.get("playable_class") or raw.get("class")).get("id"))
            return dict(class_id=cid) if cid else None
        for spec in all_specs:
            tree=named_tree(class_token,spec["name"])
            if not tree or tree in known:continue
            if sum(bool(named_tree(c,spec["name"])) for c in TREE_NAMES)>1:
                sid=spec["id"]
                info=static_data(connect,region,"spec-class-v1-"+str(sid),f"/data/wow/playable-specialization/{sid}",spec_class,testing)
                if not info or info.get("class_id")!=cls:continue
            metadata.append(spec)
            known.add(tree)
    complete_class_trees(groups,class_token,metadata,data_language())
    loaded={}
    for slot,group in enumerate(groups,1):
        group["slot"]=slot
        for tree in group["trees"]:
            if tree.get("points") is None:tree["points"]=sum(t.get("rank") or 0 for t in tree.get("talents",[]))
            spec=tree.get("spec_id")
            if not index or type(spec) is not int or str(spec) not in index:continue
            if spec not in loaded:
                tid=index[str(spec)]
                loaded[spec]=static_data(connect,region,"tree-v4-"+str(spec),f"/data/wow/talent-tree/{tid}/playable-specialization/{spec}",tree_nodes,testing)
            nodes=loaded[spec]
            if nodes:layout_talent_tree(tree,nodes)
        group["points"]=sum(t.get("points") or 0 for t in group["trees"])
    prefs=preferences or {}
    slot=prefs.get("main_slot",0)
    if slot not in (1,2) and len(groups)>=2:
        main,off=spec_tree(prefs.get("main_spec","")),spec_tree(prefs.get("off_spec",""))
        def score(g):
            points={t.get("tree_key"):t.get("points") or 0 for t in g["trees"]}
            return points.get(main,0)-points.get(off,0) if main!=off else 0
        if main or off:slot=2 if score(groups[1])>score(groups[0]) else 1
    if slot==2 and len(groups)>=2:groups[0],groups[1]=groups[1],groups[0]
    for i,group in enumerate(groups):
        group["preferred_spec"]=prefs.get("main_spec" if i==0 else "off_spec","")

def record_stats(connect,realm,name,detail):
    key=identity(realm,name)
    if not key or not detail or wow_locale(key[0])!=region_locale(key[0]):return
    now=int(time.time());stamp=detail["stamp"]
    if not now-86400<stamp<=now:return
    payload=json.dumps(detail["data"].get("rows",[]),ensure_ascii=False)
    with connect() as db:
        character_history.record_stats(db,*key,stamp,detail["data"].get("rows",[]))
        db.execute("INSERT INTO armory_stat_history VALUES (%s,%s,%s,%s) ON CONFLICT(region,slug,day) DO UPDATE SET payload=excluded.payload",(*key,stamp//86400,payload))
        db.execute("DELETE FROM armory_stat_history WHERE day<%s",(now//86400-90,))
        db.execute("DELETE FROM armory_stat_history WHERE (region,slug,day) IN (SELECT region,slug,day FROM armory_stat_history ORDER BY day DESC,region,slug,day LIMIT 2147483647 OFFSET 10000)")
def stat_history(connect,realm,name):
    key=identity(realm,name)
    if not key:return []
    with connect() as db:records=db.execute("SELECT day,payload FROM armory_stat_history WHERE region=%s AND slug=%s ORDER BY day DESC LIMIT 90",key).fetchall()
    return [dict(stamp=day*86400,rows=json.loads(payload)) for day,payload in records]
def cached_guild_professions(connect, realm, characters):
    """Return one entry per roster character with valid cached profession data."""
    keys = {key: p for p in characters if (key := identity(realm,p["name"]))}
    if not keys:
        return []
    with connect() as db:
        # All identities are derived from the same realm. Do not fetch
        # cached payloads for characters outside the current roster.
        region = next(iter(keys))[0]
        slugs = sorted(slug for _,slug in keys)
        profiles = db.execute("""SELECT region,slug,payload FROM armory_sections
            WHERE section='professions' AND region=%s AND slug=ANY(%s) AND fetched>%s""",
            (region,slugs,int(time.time())-7*86400))
        return [
            dict(name=keys[(region,slug)]["name"],classToken=keys[(region,slug)].get("classToken",""),
                 professions=json.loads(payload).get("professions",[]))
            for region,slug,payload in profiles if (region,slug) in keys
        ]


def search_guild_recipes(profiles,q="",profession="",character="",limit=500,resolver=None):
    from recipe_assets import learned_recipes
    result = {}
    words, character = q.casefold().split(), character.casefold()
    # Many guild members know the same recipe; resolve it once per search,
    # including the terms that still need to match the crafter's name.
    @lru_cache(maxsize=4096)
    def search_entry(profession_id,profession_name,recipe,rid):
        info=resolver.resolve(dict(id=profession_id,name=profession_name),recipe,rid) if resolver else dict(name=recipe,profession=profession_name)
        haystack=" ".join((info["name"],info.get("aliases",""),info.get("profession",""))).casefold()
        return info,tuple(word for word in words if word not in haystack)

    for player in profiles:
        name = player["name"]
        folded_name = name.casefold()
        if character and character not in folded_name:
            continue
        for prof in player["professions"]:
            if profession and str(prof.get("id")) != profession:
                continue
            for recipe,rid in learned_recipes(prof):
                info,remaining=search_entry(prof.get("id"),prof["name"],recipe,rid)
                if remaining and not all(word in folded_name for word in remaining):
                    continue
                key=(prof.get("id") or prof["name"],info.get("recipeId") or info.get("spellId") or info["name"].casefold())
                if len(result) >= limit and key not in result:
                    continue
                entry=result.setdefault(key,dict(info,crafters={}))
                if len(entry["crafters"]) < 100:
                    entry["crafters"][name] = dict(name=name,classToken=player["classToken"])
    return sorted(
        (dict(entry,crafters=list(entry["crafters"].values())) for entry in result.values()),
        key=lambda r:(r["profession"],r["name"].casefold()),
    )

LEFT=("HEAD","NECK","SHOULDER","BACK","CHEST","SHIRT","TABARD","WRIST")
RIGHT=("HANDS","WAIST","LEGS","FEET","FINGER_1","FINGER_2","TRINKET_1","TRINKET_2")
WEAPON=("MAIN_HAND","OFF_HAND","RANGED")
def equipment_layout(items):
    left=[];right=[];weapons=[];unknown=[]
    for i in items:
        slot=i.get("slotType","")
        if slot in LEFT:left.append(i)
        elif slot in RIGHT:right.append(i)
        elif slot in WEAPON:weapons.append(i)
        else:unknown.append(i)
    for group,order in ((left,LEFT),(right,RIGHT),(weapons,WEAPON)):group.sort(key=lambda i:order.index(i["slotType"]))
    for i in unknown:(left if len(left)<=len(right) else right).append(i)
    return dict(left=left,right=right,weapons=weapons)
