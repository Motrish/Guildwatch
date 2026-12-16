"""Read-only public asset probe. Run from repository root with requirements installed.
No credentials, deployment, external redirects or private account data.
"""
import ast
import concurrent.futures
import hashlib
import io
import json
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import characters
import quest_tracker as qt
import local_assets as la
from PIL import Image

def literal(file,name):
    for node in ast.parse(Path(file).read_text()).body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(name)

def probe(url,kind="image"):
    started=time.monotonic()
    out=dict(url=url,kind=kind)
    try:
        if kind=="image" and not la.allowed_source(url):raise ValueError("outside image allowlist")
        request=Request(url,headers={"User-Agent":"Guildwatch asset cache","Accept":"image/png,image/jpeg,image/webp" if kind=="image" else "application/json"})
        with la._opener.open(request,timeout=4 if kind=="image" else 10) as response:
            out.update(status=response.status,content_type=response.headers.get("Content-Type",""))
            maximum=la.MAX_DOWNLOAD if kind=="image" else 24*1024*1024
            raw=response.read(maximum+1)
        if len(raw)>maximum:raise ValueError("oversized")
        out["bytes"]=len(raw)
        if kind=="image":
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ("PNG","JPEG","WEBP") or not 1<=im.width<=4096 or not 1<=im.height<=4096 or im.width*im.height>12000000:raise ValueError("invalid raster")
                im.load()
                out.update(format=im.format,size=list(im.size),sha256=hashlib.sha256(raw).hexdigest(),pixel_sha256=hashlib.sha256(im.convert("RGB").tobytes()).hexdigest())
                buf=io.BytesIO()
                im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB").save(buf,format="PNG")
                if len(buf.getvalue())>la.MAX_IMAGE:raise ValueError("decoded raster too large")
        else:
            data=json.loads(raw)
            out["shape"]=type(data).__name__
            if isinstance(data,dict):
                out["keys"]=list(data)[:25]
                if isinstance(data.get("rows"),list):out["rows"]=len(data["rows"])
                if type(data.get("id")) is int:out["id"]=data["id"]
                if isinstance(data.get("icon"),str):out["icon"]=data["icon"]
            return out|{"ok":True,"ms":round((time.monotonic()-started)*1000)},data
        out["ok"]=True
    except HTTPError as e:
        out.update(status=e.code,ok=False,error="HTTPError")
    except Exception as e:
        out.update(ok=False,error=type(e).__name__,detail=str(e)[:160])
    out["ms"]=round((time.monotonic()-started)*1000)
    return out,None

named={"classicon_"+c.lower() for c in characters.CLASSES}|set(characters.SPEC_ICONS.values())|set(literal("wow_assets.py","PROF_ICONS").values())|set(qt.TRACKER_ICONS)|set(literal("armory_ui.py","SPELL_ICON_NAMES").values())
art=literal("armory_ui.py","SPEC_ART")
background_ids=set(literal("armory_ui.py","TALENT_BACKGROUNDS").values())
for entries in art.values():
    for _,number,icon in entries:
        named.add(icon);background_ids.add(number)
media=set(qt.TALDRAMIR_MEDIA.values())|{("item",266153),("item",266436)}
media.update((kind,id) for _,kind,id in qt.LATER_STAGES)
for _,id,_,_,letter,materials in qt.VESSELS:
    media.update((("item",id),("item",letter)))
    media.update(("item",mid) for mid,_,_ in materials)
ids=sorted(id for kind,id in media if kind=="item")
catalog_result,catalog=probe(literal("wow_assets.py","ITEMS_URL"),"json")
metadata=[catalog_result]
item_icons={}
if isinstance(catalog,dict) and isinstance(catalog.get("fields"),list):
    fields=catalog["fields"]
    if "id" in fields and "icon" in fields:
        i,j=fields.index("id"),fields.index("icon")
        for r in catalog.get("rows",[]):
            if isinstance(r,list) and len(r)>max(i,j) and r[i] in ids and isinstance(r[j],str):
                item_icons[r[i]]=r[j].lower()
missing=[id for id in ids if not la.named_icon_sources(item_icons.get(id))]
for id in missing:
    result,data=probe(f"https://umbralmarket.com/api/forever/v1/item/{id}/tooltip?loc=en","json")
    metadata.append(result)
    if isinstance(data,dict) and data.get("id")==id and isinstance(data.get("icon"),str):
        item_icons[id]=data["icon"].lower()
    time.sleep(.15)
for url in (literal("recipe_assets.py","CATALOG_URL"),literal("armory_ui.py","QUEST_SOURCE")):
    result,_=probe(url,"json")
    metadata.append(result)
named.update(name for name in item_icons.values() if la.named_icon_sources(name))
urls={url for name in named for url in la.named_icon_sources(name)}
urls.update(f"https://wow.zamimg.com/images/wow/talents/backgrounds/classic/{n}.jpg" for n in background_ids)
urls.update(la.VERIFIED_FOREVER_ART)
# Additional exact candidates discovered from the published item/spell pages.
# These are NOT production-approved yet; inspect them with a separate exact
# probe allowlist and do not weaken the application's URL validation.
new_fixed={"https://assets.wow-forever.gg/icons/5931420.png",
           "https://assets.wow-forever.gg/icons/1408837.png"}
la.VERIFIED_FOREVER_ART=la.VERIFIED_FOREVER_ART|new_fixed
urls.update(new_fixed)
for name in named:
    if la.named_icon_sources(name):
        urls.update(f"https://render.worldofwarcraft.com/{region}/icons/56/{name}.jpg" for region in ("eu","us"))
urls.update(f"https://cdn.discordapp.com/emojis/{id}.png?size=64" for id in characters.ROLE_EMOJI_IDS.values())
# Fixed unknown-questionmark control, not an original image.
urls.add("https://wow.zamimg.com/images/wow/icons/large/inv_misc_questionmark.jpg")
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    results=list(pool.map(lambda url:probe(url)[0],sorted(urls)))
by_url={r["url"]:r for r in results}
control=by_url.get("https://wow.zamimg.com/images/wow/icons/large/inv_misc_questionmark.jpg",{}).get("pixel_sha256")
for row in results:
    if control and row.get("pixel_sha256")==control:row["questionmark_match"]=True
coverage={name:any(by_url[url].get("ok") and not by_url[url].get("questionmark_match") for url in la.named_icon_sources(name)) for name in sorted(named) if la.named_icon_sources(name)}
items={str(id):dict(icon=item_icons.get(id),named_ok=coverage.get(item_icons.get(id),False),fixed_fallback=(la.FOREVER_STAFF_ART if id in (266151,266152,266153) else la.FOREVER_HOPE_ART if id==271789 else None)) for id in ids}
for item in items.values():
    item["public_raster_available"]=item["named_ok"] or bool(item["fixed_fallback"] and by_url[item["fixed_fallback"]].get("ok"))
report=dict(commit="34a9e14d58a1051063f77a4a17821384e4a2e155",named_count=len(coverage),named_available=sum(coverage.values()),missing_named=[k for k,v in coverage.items() if not v],background_count=len(background_ids),images=results,metadata=metadata,tracker_items=items,tracker_spells=sorted(id for kind,id in media if kind=="spell"),limits=["No authenticated Blizzard API or real character/account images; catalog asset coverage outside tracker items requires live inventory; identical questionmark control is not proof of semantic correctness."])
Path("asset-audit-report.json").write_text(json.dumps(report,indent=2))
for row in metadata+results:print("PROBE "+json.dumps(row),flush=True)
print("SUMMARY "+json.dumps({k:v for k,v in report.items() if k not in ("images","metadata")}),flush=True)
