"""Read-only public asset evidence; never a proof of semantic image identity."""
import hashlib
import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, UnidentifiedImageError
from local_assets import MAX_DOWNLOAD, _opener, allowed_source, named_icon_sources, VERIFIED_FOREVER_ART
from wow_assets import CLASS_ICONS, PROF_ICONS, ICON_ROOT, ITEMS_URL, clean_tooltip
from characters import SPEC_ICONS, ROLE_EMOJI_IDS
from armory_ui import SPEC_ART, TALENT_BACKGROUNDS, SPELL_ICON_NAMES, STAFF_ITEM_IDS, QUEST_SOURCE
from recipe_assets import CATALOG_URL, parse_catalog
from quest_tracker import TRACKER_ICONS, TALDRAMIR_MEDIA, VESSELS, LATER_STAGES, TRACKER_ITEM_ICON_NAMES
from local_assets import FOREVER_STAFF_ART, FOREVER_HOPE_ART, FOREVER_HEXXED_ART, FOREVER_COMMUNE_ART


def manifest():
    names = set(CLASS_ICONS.values()) | set(PROF_ICONS.values()) | set(SPEC_ICONS.values()) | set(TRACKER_ICONS) | set(SPELL_ICON_NAMES.values())
    backgrounds = set(TALENT_BACKGROUNDS.values())
    for entries in SPEC_ART.values():
        for _, art, icon in entries:
            names.add(icon)
            backgrounds.add(art)
    urls = {u for name in names for u in named_icon_sources(name)}
    urls.update("https://wow.zamimg.com/images/wow/talents/backgrounds/classic/%d.jpg" % art for art in backgrounds)
    urls.update(VERIFIED_FOREVER_ART)
    urls.update(f"https://cdn.discordapp.com/emojis/{i}.png?size=64" for i in ROLE_EMOJI_IDS.values())
    urls.update(f"https://cdn.discordapp.com/emojis/{i}.png?size=128" for i in ROLE_EMOJI_IDS.values())
    urls.update(u for name in TRACKER_ITEM_ICON_NAMES.values() for u in named_icon_sources(name))
    # Sample the regional alternatives already permitted by the runtime allowlist.
    urls.update(f"https://render.worldofwarcraft.com/{region}/icons/56/inv_staff_13.jpg"
                for region in ("forever-eu", "forever-us", "eu", "us"))
    urls.add(ICON_ROOT + "inv_misc_questionmark.jpg")
    return sorted(urls)


def tracker_items():
    items = {266153, 266436}
    items.update(i for kind, i in TALDRAMIR_MEDIA.values() if kind == "item")
    items.update(i for _, kind, i in LATER_STAGES if kind == "item")
    for _, vessel, _, _, letter, materials in VESSELS:
        items.update((vessel, letter))
        items.update(i for i, _, _ in materials)
    return sorted(items)


def read_public(url, limit, accept):
    with _opener.open(Request(url, headers={"User-Agent": "Guildwatch public asset audit", "Accept": accept}), timeout=5) as response:
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("response too large")
        return raw, response.status, response.headers.get_content_type()


def probe_image(url):
    result = {"url": url, "kind": "image", "checked_at": datetime.now(timezone.utc).isoformat()}
    if not allowed_source(url):
        return dict(result, status="rejected")
    try:
        raw, code, mime = read_public(url, MAX_DOWNLOAD, "image/png,image/jpeg,image/webp")
        result.update(http_status=code, content_type=mime)
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ("PNG", "JPEG", "WEBP") or not 1 <= im.width <= 4096 or not 1 <= im.height <= 4096 or im.width * im.height > 12000000:
                raise ValueError("invalid raster")
            im.load()
            pixels = im.convert("RGBA")
            result.update(status="raster", width=im.width, height=im.height,
                          sha256=hashlib.sha256(raw).hexdigest(),
                          pixel_sha256=hashlib.sha256(pixels.tobytes()).hexdigest(),
                          identity="unverified")
    except HTTPError as exc:
        result.update(status="http_error", http_status=exc.code)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        result.update(status="error", error=type(exc).__name__)
    return result


def probe_metadata(item_id=None):
    url = ITEMS_URL if item_id is None else f"https://umbralmarket.com/api/forever/v1/item/{item_id}/tooltip?loc=en"
    result = {"url": url, "kind": "catalog" if item_id is None else "tooltip", "checked_at": datetime.now(timezone.utc).isoformat()}
    if item_id is not None:
        result["item_id"] = item_id
    try:
        raw, code, mime = read_public(url, 24*1024*1024 if item_id is None else 256*1024, "application/json")
        result.update(http_status=code, content_type=mime)
        data = json.loads(raw)
        if item_id is None:
            if not isinstance(data["fields"], list) or not {"id","name","icon","q"}.issubset(data["fields"]) or not isinstance(data["rows"], list):
                raise ValueError("catalog shape")
            result.update(status="metadata", rows=len(data["rows"]))
        else:
            clean = clean_tooltip(data, item_id)
            result.update(status="metadata", item_id=item_id, name=clean["name"], icon=clean["icon"])
    except HTTPError as exc:
        result.update(status="http_error", http_status=exc.code)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result.update(status="error", error=type(exc).__name__)
    return result


def probe_aux_catalog(kind):
    # Fixed public URLs only; the report never follows provider redirects.
    url = {"recipes": CATALOG_URL, "quests": QUEST_SOURCE}[kind]
    result = {"url": url, "kind": kind, "checked_at": datetime.now(timezone.utc).isoformat()}
    try:
        raw, code, mime = read_public(url, 12*1024*1024, "application/json")
        result.update(http_status=code, content_type=mime)
        data = json.loads(raw)
        if kind == "recipes":
            count = len(parse_catalog(data))
        else:
            if not isinstance(data, list) or not 0 < len(data) <= 20000:
                raise ValueError("quest catalog shape")
            count = sum(isinstance(row, dict) and type(row.get("id")) is int
                        and row["id"] > 0 and bool(row.get("name") or row.get("title")) for row in data)
            if not count:
                raise ValueError("no named quests")
        result.update(status="metadata", rows=count)
    except HTTPError as exc:
        result.update(status="http_error", http_status=exc.code)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result.update(status="error", error=type(exc).__name__)
    return result


def tracker_media_evidence(metadata, images):
    """Report exact configured references, not guesses about image identity."""
    tooltips = {r["item_id"]: r for r in metadata if "item_id" in r}
    raster = {r["url"]: r for r in images}
    fixed = {("item", i): FOREVER_STAFF_ART for i in STAFF_ITEM_IDS}
    fixed.update({("item", 271789): FOREVER_HOPE_ART,
                  ("item", 266143): FOREVER_HEXXED_ART,
                  ("spell", 1279507): FOREVER_COMMUNE_ART})
    media = {("item", i) for i in tracker_items()} | {("spell", i) for i in SPELL_ICON_NAMES}
    result = []
    for kind, i in sorted(media):
        expected = (TRACKER_ITEM_ICON_NAMES if kind == "item" else SPELL_ICON_NAMES).get(i)
        observed = tooltips.get(i, {}) if kind == "item" else {}
        linked = fixed.get((kind, i))
        candidates = ([linked] if linked else []) + list(named_icon_sources(expected))
        # A question-mark control or unprobed source does not establish availability.
        available = [u for u in candidates if raster.get(u, {}).get("status") == "raster"
                     and raster[u].get("identity") != "matches_questionmark_reference"]
        if kind == "spell":
            evidence = "documented_spell_reference"
        elif observed.get("status") != "metadata":
            evidence = "metadata_unavailable"
        elif expected and expected == observed.get("icon"):
            evidence = "metadata_match"
        elif expected and observed.get("icon"):
            evidence = "metadata_mismatch"
        elif linked:
            evidence = "fixed_reference_metadata_missing"
        else:
            evidence = "metadata_unavailable"
        result.append(dict(kind=kind, id=i, expected_icon=expected, observed_icon=observed.get("icon"),
                           fixed_reference=linked, evidence=evidence, sources=candidates,
                           available_sources=available, semantic_identity="unverified"))
    return result


def main():
    with ThreadPoolExecutor(max_workers=4) as pool:
        metadata = list(pool.map(probe_metadata, [None, *tracker_items()]))
        metadata.extend(pool.map(probe_aux_catalog, ("recipes", "quests")))
        urls = set(manifest())
        urls.update(u for row in metadata for u in named_icon_sources(row.get("icon")))
        images = list(pool.map(probe_image, sorted(urls)))
    placeholder = next((row for row in images if row["url"] == ICON_ROOT+"inv_misc_questionmark.jpg"), {})
    for row in images:
        if row.get("pixel_sha256") and row["pixel_sha256"] == placeholder.get("pixel_sha256"):
            row["identity"] = "matches_questionmark_reference"
    print(json.dumps({"scope": "public sources only; authenticated and visual verification pending",
                      "metadata": metadata, "images": images,
                      "tracker_media": tracker_media_evidence(metadata, images)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
