from database import execute_portable, execute_many, begin_raid_write, named_rows, raid_write_lock, table_exists, json_array_select, database_errors
"""Join learned Blizzard recipes to Forever's public recipe and product catalog."""
import json
import time
from collections import defaultdict
from urllib.request import Request, urlopen
from localization import data_language

CATALOG_URL="https://umbralmarket.com/api/forever/v1/recipes?loc=de"
PROFESSIONS={
    129:("first-aid","Erste Hilfe","First Aid"),164:("blacksmithing","Schmiedekunst","Blacksmithing"),
    165:("leatherworking","Lederverarbeitung","Leatherworking"),171:("alchemy","Alchimie","Alchemy"),
    182:("herbalism","Kräuterkunde","Herbalism"),185:("cooking","Kochkunst","Cooking"),
    186:("mining","Bergbau","Mining"),197:("tailoring","Schneiderei","Tailoring"),
    202:("engineering","Ingenieurskunst","Engineering"),333:("enchanting","Verzauberkunst","Enchanting"),
    356:("fishing","Angeln","Fishing"),393:("skinning","Kürschnerei","Skinning"),
    633:("lockpicking","Schlossknacken","Lockpicking"),
}
SCHEMA="""
CREATE TABLE IF NOT EXISTS recipe_game_catalog (
    recipe_id INTEGER NOT NULL, spell_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
    profession TEXT NOT NULL, name TEXT NOT NULL, english TEXT NOT NULL,
    PRIMARY KEY(recipe_id,spell_id,item_id,profession)
);
CREATE INDEX IF NOT EXISTS recipe_game_product ON recipe_game_catalog(item_id);
CREATE TABLE IF NOT EXISTS recipe_product_attempt(item_id INTEGER PRIMARY KEY,attempted INTEGER NOT NULL);
"""
def positive_id(value):
    return value if type(value) is int and 0<value<=2147483647 else 0

def clean_name(value):
    return value.strip()[:300] if isinstance(value,str) and not any(ord(c)<32 for c in value) else ""

def profession_name(pid,fallback="",language=None):
    info=PROFESSIONS.get(pid)
    return info[2 if (language or data_language())=="en" else 1] if info else fallback

def parse_catalog(data):
    records=data.get("recipes") if isinstance(data,dict) else None
    if not isinstance(records,list) or not 0<len(records)<=30000:raise ValueError("Invalid recipe catalog")
    result=[]
    for r in records:
        if not isinstance(r,dict):continue
        recipe,spell,item=(positive_id(r.get(k)) for k in ("recipe","spell","product"))
        name,english,prof=(clean_name(r.get(k)) for k in ("name","name_en","profession"))
        if (recipe or spell) and name and prof:result.append((recipe,spell,item,prof,name,english))
    if not result:raise ValueError("Empty recipe catalog")
    return result

def refresh_catalog(connect):
    now=int(time.time())
    with connect() as db:
        begin_raid_write(db)
        row=execute_portable(db,"SELECT value FROM portal_config WHERE name='recipe_game_catalog_attempt'").fetchone()
        if row and now-int(row[0])<3600:return
        execute_portable(db,"INSERT INTO portal_config VALUES ('recipe_game_catalog_attempt',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(now),))
    try:
        with urlopen(Request(CATALOG_URL,headers={"User-Agent":"Guildwatch recipe catalog","Accept":"application/json"}),timeout=8) as response:
            raw=response.read(12*1024*1024+1)
        if len(raw)>12*1024*1024:raise ValueError("Catalog too large")
        records=parse_catalog(json.loads(raw))
        with connect() as db:
            execute_portable(db,"DELETE FROM recipe_game_catalog")
            execute_many(db,"INSERT INTO recipe_game_catalog VALUES (?,?,?,?,?,?) ON CONFLICT(recipe_id,spell_id,item_id,profession) DO UPDATE SET name=excluded.name,english=excluded.english",records)
    except (OSError,ValueError,TypeError,KeyError):return

def refresh_recipe_products(connect,limit=2):
    """Fill products missing from the auction house catalog, in bounded batches."""
    from wow_assets import fetch_item_tooltip, SAFE, QUALITY
    from public_catalog_cache import advance_item_generation
    now=int(time.time())
    with connect() as db:
        if not table_exists(db,"recipe_game_catalog"):return
        begin_raid_write(db)
        rows=execute_portable(db,"""SELECT DISTINCT r.item_id FROM recipe_game_catalog r
            LEFT JOIN item_catalog i ON i.id=r.item_id
            LEFT JOIN recipe_product_attempt a ON a.item_id=r.item_id
            WHERE r.item_id>0 AND (i.id IS NULL OR i.english='')
            AND (a.attempted IS NULL OR a.attempted<?)
            ORDER BY r.item_id LIMIT ?""",(now-86400,limit)).fetchall()
        execute_many(db,"INSERT INTO recipe_product_attempt VALUES (?,?) ON CONFLICT(item_id) DO UPDATE SET attempted=excluded.attempted",[(r[0],now) for r in rows])
    for (item_id,) in rows:
        try:
            de=fetch_item_tooltip(item_id,"de")
            en=fetch_item_tooltip(item_id,"en")
            icon=de.get("icon") or en.get("icon")
            if not icon or not SAFE.fullmatch(icon) or de["quality"] not in QUALITY:continue
            with connect() as db:
                execute_portable(db,"INSERT INTO item_catalog VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,english=excluded.english,icon=excluded.icon,quality=excluded.quality",
                           (item_id,de["name"],en["name"],icon,de["quality"]))
                advance_item_generation(db)
                for table,data in (("item_tooltips",de),("item_tooltips_en",en)):
                    execute_portable(db,"INSERT INTO "+table+" VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",(item_id,now,json.dumps(data,ensure_ascii=False)))
        except (OSError,ValueError,TypeError,KeyError):continue

class RecipeResolver:
    def __init__(self,catalog,items,language="de"):
        self.language=language
        self.items=items
        self.ids=defaultdict(set)
        self.names=defaultdict(set)
        for row in catalog:
            row=tuple(row)
            recipe,spell,item,prof,name,english=row
            if recipe:self.ids[recipe].add(row)
            product=items.get(item,{})
            for alias in {name,english,product.get("name",""),product.get("english","")}:
                if alias:self.names[(prof,alias.casefold())].add(row)

    def resolve(self,profession,name,recipe_id=0):
        pid=profession.get("id")
        key=PROFESSIONS.get(pid,("",))[0]
        if recipe_id:
            candidates=self.ids.get(recipe_id,set())
            if key:candidates={r for r in candidates if r[3]==key}
        else:candidates=self.names.get((key,name.casefold()),set())
        match=next(iter(candidates)) if len(candidates)==1 else None
        rid,spell,item,_,de,en=match or (recipe_id,0,0,key,name,"")
        meta=self.items.get(item,{})
        recipe_name=(en or de) if self.language=="en" else de
        item_name=(meta.get("english") or en or meta.get("name")) if self.language=="en" else meta.get("name")
        display=item_name or recipe_name or name
        return dict(name=display,recipeName=recipe_name or name,english=en,recipeId=rid,
                    spellId=spell,itemId=item,icon=meta.get("icon",""),quality=meta.get("quality"),
                    itemName=meta.get("name",""),itemEnglish=meta.get("english",""),
                    profession=profession_name(pid,profession.get("name",""),self.language),professionId=pid,
                    aliases=" ".join(filter(None,(name,de,en,meta.get("name"),meta.get("english"),str(rid or ""),str(spell or ""),str(item or "")))))

def load_resolver(connect,language=None):
    with connect() as db:
        catalog=execute_portable(db,"SELECT recipe_id,spell_id,item_id,profession,name,english FROM recipe_game_catalog").fetchall()
        items={i:dict(name=name,english=en,icon=icon,quality=q) for i,name,en,icon,q in execute_portable(db,"""SELECT id,name,english,icon,quality FROM item_catalog
            WHERE id IN (SELECT item_id FROM recipe_game_catalog)""")}
    return RecipeResolver(catalog,items,language or data_language())

def learned_recipes(profession):
    ids=profession.get("recipe_ids",{})
    for name in profession.get("recipes",[]):
        if not isinstance(name,str):continue
        rid=positive_id(ids.get(name)) if isinstance(ids,dict) else 0
        if not rid and name.startswith("#") and name[1:].isdigit():
            rid=positive_id(int(name[1:]))
        yield name,rid
