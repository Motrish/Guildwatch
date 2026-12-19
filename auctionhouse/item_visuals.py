"""Validated item media: pinned Forever icon identities and optional Blizzard media."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

MEDIA_HOSTS=("render.worldofwarcraft.com",)  # Keep the existing server-side CDN allowlist.
CATEGORY_REPRESENTATIVES={"Flasks":13510,"Elixirs":13454,"Potions":13444,"Weapon buffs":12404,"Food":18254,"Materials":13468,"Enchanting":14344,"Other":20520}
WOWHEAD_ICON_HOST="wow.zamimg.com"
# Source: official Forever (dataEnv=16) tooltip responses, by exact item ID.
# The additional 4496 entry is the real bag icon for the two reset controls.
FOREVER_ICONS=json.loads((Path(__file__).parent/"data"/"forever_icons.json").read_text(encoding="utf-8"))["items"]

def forever_icon_url(item_id):
    metadata=FOREVER_ICONS.get(str(item_id),{})
    filename=metadata.get("icon")
    if not isinstance(filename,str) or not re.fullmatch(r"[a-z0-9_-]{1,128}",filename):
        return None
    return f"https://{WOWHEAD_ICON_HOST}/images/wow/icons/large/{filename}.jpg"


# Shared with the signed local asset proxy: never accept a URL the renderer
# cannot serve. Forever uses its own path prefix on the existing render CDN.
BLIZZARD_ICON_PATH = r"/(?:(?:forever(?:-(?:eu|us))?|eu|us)/)?icons/(?:18|36|56|64|128)/[a-zA-Z0-9_-]{1,120}\.(?:jpg|jpeg|png|webp)"


def safe_icon_url(value):
    if (not isinstance(value,str) or not 1<=len(value)<=512
            or any(not 33<=ord(c)<=126 for c in value) or "?" in value or "#" in value):
        return None
    try:
        url=urlsplit(value)
        if url.scheme=="https" and url.netloc in MEDIA_HOSTS and re.fullmatch(BLIZZARD_ICON_PATH,url.path):
            return value
    except ValueError:
        pass
    return None

def localized_text(value,locale):
    if isinstance(value,dict):
        value=value.get(locale)
    return value.strip()[:1200] if isinstance(value,str) and value.strip() else None

def tooltip_metadata(doc,locale):
    preview=doc.get("preview_item")
    preview=preview if isinstance(preview,dict) else {}
    def named(value):
        return localized_text(value.get("name"),locale) if isinstance(value,dict) else localized_text(value,locale)
    lines=[]
    def add(value):
        text=localized_text(value,locale)
        if text and text not in lines:
            lines.append(text)
    add(preview.get("description"));add(doc.get("description"))
    spells=preview.get("spells",[])
    for spell in spells[:8] if isinstance(spells,list) else []:
        if isinstance(spell,dict): add(spell.get("description"))
    requirements=preview.get("requirements")
    if isinstance(requirements,dict):
        level=requirements.get("level")
        if isinstance(level,dict): add(level.get("display_string"))
    return {"quality": named(preview.get("quality") or doc.get("quality")),"lines":lines[:10]}

def representative_rows(rows):
    result={}
    for row in rows:
        cat=row["category"]
        previous=result.get(cat)
        if previous is None or (row.get("icon_url") and (not previous.get("icon_url") or row["item_id"]==CATEGORY_REPRESENTATIVES.get(cat))):
            result[cat]=row
    return result
