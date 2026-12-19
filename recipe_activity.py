"""Conservative, locale-independent recipe learning observations.

The source allowlist is separate from the general recipe/product catalog.
Blizzard profession API recipe IDs are not necessarily crafting spell IDs.
"""
import json
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from recipe_assets import PROFESSIONS, positive_id

SOURCE_KINDS = frozenset({"raid_drop", "dungeon_drop", "world_drop", "reputation", "quest"})
CATALOG_PATH = Path(__file__).with_name("recipe_endgame_catalog.json")

@lru_cache(maxsize=1)
def load_catalog(path=CATALOG_PATH):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("game") != "forever" or not positive_id(data.get("version")):
        raise ValueError("Invalid Forever endgame recipe catalog")
    entries = {}
    item_ids = set()
    recipe_ids = set()
    for entry in data["recipes"]:
        spell = positive_id(entry.get("spell_id"))
        item = positive_id(entry.get("item_id"))
        pid = positive_id(entry.get("profession_id"))
        rid = positive_id(entry.get("recipe_id"))
        product = entry.get("product_id")
        # Direct enchants have no produced item; the public cache normalizes null to zero.
        has_product = bool(positive_id(product)) or ("product_id" in entry and product is None and pid == 333)
        if (not spell or not item or not pid or spell in entries or item in item_ids
                or not rid or rid in recipe_ids or not has_product
                or not positive_id(entry.get("skill"))
                or PROFESSIONS.get(pid, ("",))[0] != entry.get("profession")
                or entry.get("source_kind") not in SOURCE_KINDS
                or not entry.get("source") or not entry.get("name")
                or not isinstance(entry.get("evidence"), list)
                or not all(isinstance(url, str) and url.startswith("https://") for url in entry["evidence"])
                or len(set(entry["evidence"])) < 2):
            raise ValueError("Unverified or duplicate endgame recipe")
        entries[spell] = entry
        item_ids.add(item)
        recipe_ids.add(rid)
    return entries

def catalog_mapping(rows, entries):
    """Match only exact, unique recipe ID + crafting spell + product + profession tuples."""
    by_spell = defaultdict(set)
    by_id = defaultdict(set)
    for rid, spell, item, prof in rows:
        if positive_id(rid):
            by_id[rid].add((spell, item, prof))
            if positive_id(spell):
                by_spell[spell].add((rid, item, prof))
    result = {}
    for spell, entry in entries.items():
        matches = by_spell[spell]
        if len(matches) != 1:
            continue
        rid, item, prof = next(iter(matches))
        if ((rid, item, prof) != (entry["recipe_id"], entry["product_id"] or 0, entry["profession"])
                or by_id[rid] != {(spell, item, prof)}):
            continue
        result[(entry["profession_id"], rid)] = entry
    return result

def current_mapping(db):
    entries = load_catalog()
    return catalog_mapping(db.execute(
        """SELECT recipe_id,spell_id,item_id,profession FROM recipe_game_catalog
           WHERE spell_id=ANY(%s) OR recipe_id=ANY(%s)""",
        (list(entries), [entry["recipe_id"] for entry in entries.values()])
    ).fetchall(), entries)

def snapshot_ids(raw):
    """Accept only explicit, complete-looking profession/tier lists of numeric IDs.

    Never use display names, synthetic IDs, fallback locales or truncated lists.
    Missing/invalid professions are omitted, not interpreted as empty.
    """
    if not isinstance(raw, dict):
        return {}
    result = {}
    seen = set()
    invalid = set()
    for group in ("primaries", "secondaries"):
        if group not in raw:
            continue
        values = raw[group]
        if not isinstance(values, list) or len(values) > 20:
            return {}
        for prof in values:
            if not isinstance(prof, dict) or not isinstance(prof.get("profession"), dict):
                continue
            pid = positive_id(prof["profession"].get("id"))
            if not pid:
                continue
            if pid in seen:
                invalid.add(pid)
                continue
            seen.add(pid)
            tiers = prof.get("tiers", [prof])
            if not isinstance(tiers, list) or not tiers or len(tiers) > 30:
                continue
            known = set()
            valid = True
            for tier in tiers:
                if not isinstance(tier, dict):
                    valid = False
                    break
                recipes = tier.get("known_recipes")
                if not isinstance(recipes, list) or len(recipes) > 3000:
                    valid = False
                    break
                for recipe in recipes:
                    rid = 0
                    if type(recipe) is int:
                        rid = positive_id(recipe)
                    elif isinstance(recipe, dict):
                        if "recipe" in recipe:
                            nested = recipe["recipe"]
                            rid = positive_id(nested.get("id")) if isinstance(nested, dict) else 0
                            # Reject ambiguous wrapper/direct IDs rather than guessing which is authoritative.
                            if "id" in recipe and positive_id(recipe["id"]) != rid:
                                rid = 0
                        else:
                            rid = positive_id(recipe.get("id"))
                    if not rid:
                        valid = False
                        break
                    known.add(rid)
                if not valid:
                    break
            if valid and known:
                result[pid] = known
    return {pid: known for pid, known in result.items() if pid not in invalid}

def additions(previous, current):
    """Reject loss of any previously known ID as incomplete/reset data."""
    if previous is None or not previous <= current:
        return set()
    return current - previous

def record_snapshot(db, region, slug, stamp, raw):
    from database import raid_write_lock
    from character_history import limits
    from armory import character_matches, character_slug
    # UI can display section data without a character object, but history must be identity-bound.
    if (region not in ("eu","us") or not slug or character_slug(slug)!=slug
            or not isinstance(raw,dict) or not character_matches(raw.get("character"),slug)
            or type(stamp) is not int or not 0 < stamp <= int(time.time())):
        return
    snapshots = snapshot_ids(raw)
    if not snapshots:
        return
    raid_write_lock(db)
    mapping = current_mapping(db)
    days, maximum, _ = limits()
    cutoff = int(time.time()) - days * 86400
    for pid, known in sorted(snapshots.items()):
        row = db.execute("""SELECT fetched,known FROM recipe_activity_baseline
            WHERE region=%s AND slug=%s AND profession_id=%s""", (region, slug, pid)).fetchone()
        if row and stamp <= row[0]:
            continue
        previous = set(row[1]) if row and row[0] >= cutoff else None
        new = additions(previous, known)
        if previous is not None and not previous <= known:
            # Preserve the last complete baseline; reject a partial/reset response.
            # Advance its watermark so an older concurrent response cannot win.
            db.execute("""UPDATE recipe_activity_baseline SET fetched=%s
                WHERE region=%s AND slug=%s AND profession_id=%s""", (stamp, region, slug, pid))
            continue
        db.execute("""INSERT INTO recipe_activity_baseline(region,slug,profession_id,fetched,known)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT(region,slug,profession_id)
            DO UPDATE SET fetched=excluded.fetched,known=excluded.known""",
            (region, slug, pid, stamp, sorted(known)))
        for rid in sorted(new):
            if (pid, rid) not in mapping:
                continue
            entry = mapping[(pid, rid)]
            db.execute("""INSERT INTO recipe_activity_events(region,slug,profession_id,recipe_id,spell_id,fetched)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(region,slug,profession_id,recipe_id) DO NOTHING""",
                (region, slug, pid, rid, entry["spell_id"], stamp))
    for table, keys in (("recipe_activity_baseline", "region,slug,profession_id"),
                        ("recipe_activity_events", "region,slug,profession_id,recipe_id")):
        db.execute(f"DELETE FROM {table} WHERE fetched<%s", (cutoff,))
        db.execute(f"""DELETE FROM {table} WHERE ({keys}) IN
            (SELECT {keys} FROM {table} ORDER BY fetched DESC,{keys} OFFSET %s)""", (maximum,))

def guild_changes(db, realm, roster):
    """Read from the same authorized transaction as the dashboard roster."""
    from armory_v2 import identity
    from character_history import limits
    from localization import data_language
    from recipe_assets import profession_name
    from wow_assets import FALLBACK
    people = {key: p for p in roster if (key := identity(realm, p["name"]))}
    if not people:
        return []
    mapping = current_mapping(db)
    if not mapping:
        return []
    region = next(iter(people))[0]
    slugs = sorted(slug for reg, slug in people if reg == region)
    ids = sorted({rid for _, rid in mapping})
    items = {item: (de, en, icon, quality) for item, de, en, icon, quality in db.execute(
        "SELECT id,name,english,icon,quality FROM item_catalog WHERE id=ANY(%s)",
        (sorted({entry["item_id"] for entry in mapping.values()}),))}
    rows = db.execute("""SELECT slug,profession_id,recipe_id,spell_id,fetched
        FROM recipe_activity_events WHERE region=%s AND slug=ANY(%s)
        AND recipe_id=ANY(%s) AND fetched>=%s
        ORDER BY fetched DESC,slug,profession_id,recipe_id""",
        (region, slugs, ids, int(time.time())-limits()[0]*86400)).fetchall()
    result = []
    for slug, pid, rid, spell, stamp in rows:
        entry = mapping.get((pid, rid))
        if not entry or entry["spell_id"] != spell or (region, slug) not in people:
            continue
        person = people[(region, slug)]
        de, en, icon, quality = items.get(entry["item_id"], ("", "", FALLBACK, None))
        result.append(dict(character=person["name"], classToken=person.get("classToken", ""),
            itemId=entry["item_id"], itemName=(en if data_language()=="en" else de) or entry["name"],
            icon=icon or FALLBACK, quality=quality, timestamp=stamp,
            recipeId=rid, profession=profession_name(pid), source=entry["source"]))
        if len(result) == 5:
            break
    return result
