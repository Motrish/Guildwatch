from database import execute_portable, execute_many, begin_raid_write, named_rows, raid_write_lock, table_exists, json_array_select, database_errors
from blizzard_config import configured_for, settings_for
"""Optional public Blizzard profile API, fixed endpoints, bounded responses and cache."""
import base64
import json
import logging
import os
import re
import threading
import time
from blizzard_config import settings, configured
from urllib.parse import quote, urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

SCHEMA="""CREATE TABLE IF NOT EXISTS armory_cache (
region TEXT NOT NULL, slug TEXT NOT NULL, fetched INTEGER NOT NULL,
payload TEXT NOT NULL, PRIMARY KEY(region,slug));
CREATE TABLE IF NOT EXISTS armory_attempt (region TEXT NOT NULL,slug TEXT NOT NULL,attempted INTEGER NOT NULL,PRIMARY KEY(region,slug));"""
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
log=logging.getLogger('gunicorn.error').getChild('armory')
_lock=threading.Lock()
_token=None
_opener=build_opener(NoRedirect())
def read_json(req):
    with _opener.open(req,timeout=4) as response:
        raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:raise ValueError("Armory response too large")
    result=json.loads(raw)
    if not isinstance(result,dict):raise ValueError("Invalid response")
    return result
def character_slug(name):
    if not isinstance(name,str) or not 1<=len(name)<=100:return ""
    slug=re.sub(r"\s+","-",name.strip().lower())
    return slug if slug and all(ch.isalpha() or ch=="-" for ch in slug) else ""
def credentials(config=None,force=False):
    global _token
    config=config or settings()
    client,secret=config["client"],config["secret"]
    if not client or not secret:return None
    now=time.monotonic()
    key=(client,secret)
    if not force and _token and _token[1]>now and _token[2]==key:return _token[0]
    basic=base64.b64encode((client+":"+secret).encode()).decode("ascii")
    result=read_json(Request("https://oauth.battle.net/token",data=b"grant_type=client_credentials",headers={"Authorization":"Basic "+basic,"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json"}))
    token=result["access_token"]
    if not isinstance(token,str) or not 1<=len(token)<=8192 or "\n" in token or "\r" in token:raise ValueError("Invalid OAuth token")
    _token=(token,now+max(0,min(int(result.get("expires_in",300)),86400)-60),key)
    return token
def character_matches(character,slug):
    if not isinstance(character,dict):return False
    name=character.get("name")
    surname=character.get("surname")
    # Forever has separate name/surname fields. Do not match on first name alone
    # when a surname is supplied. Continue to accept the original full-name shape.
    if isinstance(surname,str) and surname.strip():
        if not isinstance(name,str):return False
        return character_slug(name+" "+surname)==slug or (character_slug(name)==slug and slug.endswith("-"+character_slug(surname)))
    if character_slug(name)==slug:return True
    full=character.get("name_search")
    return isinstance(name,str) and isinstance(full,str) and character_slug(full)==slug and character_slug(full).startswith(character_slug(name)+"-")
def clean_equipment(data,slug):
    character=data.get("character")
    if not character_matches(character,slug):raise ValueError("Character mismatch")
    values=data.get("equipped_items")
    if not isinstance(values,list) or len(values)>40:raise ValueError("Invalid equipment")
    result=[]
    qualities={"POOR":0,"COMMON":1,"UNCOMMON":2,"RARE":3,"EPIC":4,"LEGENDARY":5,"ARTIFACT":6,"HEIRLOOM":7}
    for v in values:
        if not isinstance(v,dict):continue
        item=v.get("item")
        if not isinstance(item,dict) or type(item.get("id")) is not int or not 0<item["id"]<=2147483647:continue
        name=v.get("name")
        if not isinstance(name,str) or not 0<len(name)<=300:continue
        slot=v.get("slot") if isinstance(v.get("slot"),dict) else {}
        quality=v.get("quality") if isinstance(v.get("quality"),dict) else {}
        level=v.get("level") if isinstance(v.get("level"),dict) else {}
        label=slot.get("name") or slot.get("type") or "–"
        q=quality.get("type")
        n=level.get("value")
        lines=[]
        def add(text):
            if isinstance(text,str) and text and len(lines)<60:lines.append(text[:500])
        for k in ("binding","inventory_type","item_subclass"):
            if isinstance(v.get(k),dict):add(v[k].get("name"))
        for k in ("armor","weapon","shield_block","durability","transmog"):
            d=v.get(k)
            if isinstance(d,dict):
                add(d.get("display_string"))
                if isinstance(d.get("display"),dict):add(d["display"].get("display_string"))
                for key in ("damage","attack_speed","dps"):
                    if isinstance(d.get(key),dict):add(d[key].get("display_string"))
        for s in v.get("stats",[])[:40] if isinstance(v.get("stats"),list) else []:
            if isinstance(s,dict) and isinstance(s.get("display"),dict):add(s["display"].get("display_string"))
        for s in v.get("enchantments",[])[:20] if isinstance(v.get("enchantments"),list) else []:
            if isinstance(s,dict):add(s.get("display_string") or s.get("name"))
        for s in v.get("spells",[])[:20] if isinstance(v.get("spells"),list) else []:
            if isinstance(s,dict):add(s.get("description"))
        sets=[v["set"]] if isinstance(v.get("set"),dict) else []
        if not sets:
            for s in data.get("equipped_item_sets",[])[:20] if isinstance(data.get("equipped_item_sets"),list) else []:
                if not isinstance(s,dict) or not isinstance(s.get("items"),list):continue
                if any(isinstance(i,dict) and isinstance(i.get("item"),dict) and i["item"].get("id")==item["id"] for i in s["items"][:40]):sets.append(s)
        for s in sets:
            add(s.get("display_string"))
            if isinstance(s.get("item_set"),dict):add(s["item_set"].get("name"))
            for effect in s.get("effects",[])[:20] if isinstance(s.get("effects"),list) else []:
                if isinstance(effect,dict):
                    status="Aktiv: " if effect.get("is_active") is True else "Inaktiv: " if effect.get("is_active") is False else ""
                    desc=effect.get("display_string")
                    if isinstance(desc,str):add(status+desc)
        result.append(dict(id=item["id"],name=name,slot=str(label)[:60],slotType=str(slot.get("type",""))[:40],quality=qualities.get(q,1) if isinstance(q,str) else 1,level=n if type(n) is int and 0<n<10000 else 0,tooltip=lines))
    return result
def equipment(connect,realm,name,class_token="",testing=False,*,background=False):
    parts=realm.split(":")
    region=parts[1].lower() if len(parts)==4 and parts[0]=="Forever" else ""
    slug=character_slug(name)
    if region not in ("eu","us") or not slug:
        if not testing:log.warning("Armory skipped: unsupported realm identity or invalid character name")
        return dict(items=[],stamp=0,url="",message="Arsenal nicht verfügbar: Realm-Identität oder Name fehlt.")
    from localization import wow_locale, locale_key, region_locale
    locale=wow_locale(region)
    cache_slug=locale_key(slug,region,locale)
    url="https://worldofwarcraft.blizzard.com/"+("en-us" if locale=="en_US" else "de-de")+"/forever/"+region+"/armory/character/"+quote(slug,safe="")
    result=dict(items=[],stamp=0,url=url,message="Blizzard-Arsenal derzeit nicht verfügbar.")
    now=int(time.time())
    def cached():
        with connect() as db:
            row=execute_portable(db,"SELECT fetched,payload FROM armory_cache WHERE region=? AND slug=?",(region,cache_slug)).fetchone()
            if not row:return None
            return row[0],json.loads(row[1])
    old=cached()
    if not testing and not configured_for(connect):
        if not testing:log.warning("Armory skipped: Blizzard client credentials missing")
        result["message"]="Blizzard-API noch nicht eingerichtet."
        return result
    if not testing and (not old or now-old[0]>21600 or any("tooltip" not in i for i in old[1])):
        if _lock.acquire(blocking=False):
            try:
                allowed=False
                # Reserve refresh in shared SQLite before networking, at most 12/minute across workers.
                with connect() as db:
                    begin_raid_write(db)
                    minute=now//60
                    key="armory-budget:"+str(minute)
                    count=execute_portable(db,"SELECT value FROM portal_config WHERE name=?",(key,)).fetchone()
                    recent=execute_portable(db,"SELECT attempted FROM armory_attempt WHERE region=? AND slug=?",(region,cache_slug)).fetchone()
                    existing=execute_portable(db,"SELECT fetched,payload FROM armory_cache WHERE region=? AND slug=?",(region,cache_slug)).fetchone()
                    limit=8 if background else 12
                    if (not count or int(count[0])<limit) and (not recent or now-recent[0]>=900) and (not existing or now-existing[0]>21600 or any("tooltip" not in i for i in json.loads(existing[1]))):
                        allowed=True
                        execute_portable(db,"DELETE FROM portal_config WHERE name LIKE ? AND name<>?",("armory-budget:%",key,))
                        execute_portable(db,"INSERT INTO portal_config VALUES (?, '1') ON CONFLICT(name) DO UPDATE SET value=CAST(CAST(portal_config.value AS BIGINT)+1 AS TEXT)",(key,))
                        execute_portable(db,"INSERT INTO armory_attempt VALUES (?,?,?) ON CONFLICT(region,slug) DO UPDATE SET attempted=excluded.attempted",(region,cache_slug,now))
                        execute_portable(db,"DELETE FROM armory_attempt WHERE attempted<?",(now-7*86400,))
                        execute_portable(db,"DELETE FROM armory_attempt WHERE (region,slug) IN (SELECT region,slug FROM armory_attempt ORDER BY attempted DESC,region,slug LIMIT 2147483647 OFFSET 10000)")
                if allowed:
                    stage="OAuth"
                    try:
                        token=credentials(settings_for(connect))
                        if token:
                            stage="equipment"
                            endpoint=f"https://{region}.api.blizzard.com/profile/wow/character/{quote(slug,safe='')}/equipment?"+urlencode({"namespace":"profile-forever-"+region,"locale":locale})
                            data=read_json(Request(endpoint,headers={"Authorization":"Bearer "+token,"Accept":"application/json"}))
                            stage="validation"
                            values=clean_equipment(data,slug)
                            if not values:log.warning("Armory returned no usable items (region=%s)",region)
                            if values:
                                from armory_v2 import record_equipment
                                with connect() as db:
                                    if locale==region_locale(region):
                                        if old and not execute_portable(db,"SELECT 1 FROM armory_gear_samples WHERE region=? AND slug=? LIMIT 1",(region,slug)).fetchone():
                                            record_equipment(db,region,slug,*old)
                                        record_equipment(db,region,slug,now,values)
                                    execute_portable(db,"INSERT INTO armory_cache VALUES (?,?,?,?) ON CONFLICT(region,slug) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",(region,cache_slug,now,json.dumps(values,ensure_ascii=False)))
                                    execute_portable(db,"DELETE FROM armory_cache WHERE fetched<?",(now-7*86400,))
                                    execute_portable(db,"DELETE FROM armory_cache WHERE (region,slug) IN (SELECT region,slug FROM armory_cache ORDER BY fetched DESC,region,slug LIMIT 2147483647 OFFSET 10000)")
                                log.info("Armory equipment cached (region=%s, items=%d)",region,len(values))
                    except HTTPError as exc:
                        log.warning("Armory %s HTTP %s (region=%s)",stage,exc.code,region)
                        if stage=="OAuth":result["message"]="Blizzard-Anmeldung fehlgeschlagen. API-Konfiguration prüfen."
                        elif exc.code==404:result["message"]="Blizzard hat für diesen Charakter keine Ausrüstung geliefert (404)."
                        else:result["message"]="Blizzard-Ausrüstung momentan nicht abrufbar."
                    except (URLError,OSError) as exc:
                        log.warning("Armory %s connection failed (%s, region=%s)",stage,type(exc).__name__,region)
                    except (ValueError,TypeError,KeyError,OverflowError) as exc:
                        # Never log upstream payloads, response bodies, authorization headers or URLs.
                        log.warning("Armory %s rejected response (%s, region=%s)",stage,type(exc).__name__,region)
                        if stage=="validation":result["message"]="Blizzard-Antwort konnte nicht eindeutig zugeordnet oder verarbeitet werden."
            finally:_lock.release()
    old=cached()
    if old and now-old[0]<=7*86400:
        result["stamp"]=old[0]
        with connect() as db:
            for v in old[1]:
                item=execute_portable(db,"SELECT icon FROM item_catalog WHERE id=?",(v["id"],)).fetchone()
                v["icon"]=item[0] if item and item[0] else "inv_misc_questionmark"
        result["items"]=old[1]
    return result
