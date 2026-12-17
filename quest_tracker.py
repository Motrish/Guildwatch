"""Forever quest-ID progression. Cache-only dashboard; unknown is not incomplete."""
import json
import time

# Sources and scope: docs/QUEST_TRACKERS.md. Alternative IDs count as one step.
ALLIANCE = (
    ((4182,), "Dragonkin Menace"), ((4183,), "The True Masters I"),
    ((4184,), "The True Masters II"), ((4185,), "The True Masters III"),
    ((4186,), "The True Masters IV"), ((4223,), "The True Masters V"),
    ((4224,), "The True Masters VI"), ((4241,), "Marshal Windsor"),
    ((4242,), "Abandoned Hope"), ((4264,), "A Crumpled Up Note"),
    ((4282,), "A Shred of Hope"), ((4322,), "Jail Break!"),
    ((6402,), "Stormwind Rendezvous"), ((6403, 99435), "The Great Masquerade"),
    ((6501,), "The Dragon's Eye"), ((6502,), "Drakefire Amulet"),
)
HORDE = (
    ((98325,), "Blood and Thunder"),
    ((4903,), "Warlord's Command"), ((4941,), "Eitrigg's Wisdom"),
    ((4974,), "For The Horde!"), ((6566,), "What the Wind Carries"),
    ((6567,), "The Champion of the Horde"), ((6568,), "The Testament of Rexxar"),
    ((6569,), "Oculus Illusions"), ((6570,), "Emberstrife"),
    ((6582,), "The Test of Skulls, Scryer"), ((6583,), "The Test of Skulls, Somnus"),
    ((6584,), "The Test of Skulls, Chronalis"), ((6585,), "The Test of Skulls, Axtroz"),
    ((6601,), "Ascension..."), ((6602,), "Blood of the Black Dragon Champion"),
)
# Parallel branches are independent. This is a confirmed subset, not the entire legendary.
TALDRAMIR = (
    ((94859,), "Saturated Power"),
    ((94862,), "Whispers of Power"),
    ((94874,), "Communing with Dreamers"),
    ((95073,), "The Cloud of Darkness"),
    ((95013,), "The Book Thief"),
    ((95249,), "Make a Deal"),
    ((94915,), "Undying Leaves"),
)
# Verified Forever item/spell IDs. The existing signed Armory media endpoint
# resolves actual Blizzard artwork, never a guessed icon filename.
TALDRAMIR_MEDIA = {
    94859: ("item", 266217), 94862: ("item", 266217),
    94874: ("spell", 1279507), 95073: ("item", 266151),
    95013: ("item", 267307), 95249: ("item", 267309),
    94915: ("item", 266436),
}
# These are independent profession tasks, not mandatory personal quest flags.
# Each tuple: profession, vessel ID/name, known recommendation quest ID,
# letter item ID, recipe reagents (item ID, name, quantity).
VESSELS = (
    ("Alchemy", 266144, "Blessed Moonwell Water", 95256, 268605,
     ((266138,"Peculiar Fungus",1),(13468,"Black Lotus",12),(13463,"Dreamfoil",32))),
    ("Blacksmithing", 266145, "Dark Iron Brazier", 95257, 268606,
     ((266139,"Incendius' Fury",1),(12360,"Arcanite Bar",12),(11371,"Dark Iron Bar",8))),
    ("Enchanting", 266146, "Wisplight Lantern", 95258, 268607,
     ((266140,"Scholomance Ritual Candle",1),(20725,"Nexus Crystal",12),(16203,"Greater Eternal Essence",8))),
    ("Engineering", 266147, "Moongazer's Lens", 95310, 268608,
     ((266141,"Radiant Power Crystal",1),(16006,"Delicate Arcanite Converter",12),(16000,"Thorium Tube",4),(7191,"Fused Wiring",5))),
    ("Leatherworking", 266149, "Drums of Glory", 95311, 268609,
     ((266142,"Smoldering Hide of the Beast",1),(15407,"Cured Rugged Hide",12),(8170,"Rugged Leather",48))),
    ("Tailoring", 266150, "Shroud of Stars", 95323, 268610,
     ((266143,"Hexxed Cloth",1),(14342,"Mooncloth",12),(14048,"Bolt of Runecloth",32))),
)
# Additional confirmed quest IDs in the independent Alchemy branch.
CRAFTER_QUESTS = ((95356,"Letter of Recommendation: Alchemy"),(95035,"Where the Water Runs Green"))
# Confirmed database reference, not a mandatory personal completion flag.
CRAFTER_REFERENCES = {"Alchemy": CRAFTER_QUESTS, "Tailoring": ((95361,"Letter of Recommendation: Tailoring"),)}
# Future stages have documented item/spell IDs, but no verified completion
# quest IDs. Never feed these IDs into the quest completion matcher.
LATER_STAGES = (
    ("Archimonde's Fall","spell",1282595),
    ("Bough of the World Tree","item",266152),
    ("Awaken the Wisps","spell",1296149),
    ("Nordrassil's Hope","item",271789),
    ("Taldramir, the Whispering Wood","item",266153),
)
LEGENDARY_CLASSES = frozenset(("DRUID", "PRIEST", "SHAMAN"))
# Curated presentation icons, not evidence that an item has been acquired.
QUEST_ICONS = {
    94859: "spell_nature_lightning",
    94874: "spell_nature_sleep",
    95013: "inv_misc_book_09",
    95249: "inv_scroll_03",
    94915: "inv_misc_herb_03",
    6502: "inv_jewelry_amulet_05",
    6602: "inv_misc_head_dragon_01",
}
TRACKER_ICONS = frozenset(QUEST_ICONS.values()) | {
    "inv_scroll_03", "inv_staff_13", "inv_misc_head_dragon_01",
    "inv_misc_head_dragon_black", "spell_shadow_raisedead"
}
MAX_SELECTED = 20
CACHE_TTL = 7 * 86400

def selected_names(value):
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(v.casefold() for v in value
                              if isinstance(v, str) and 0 < len(v) <= 200))[:MAX_SELECTED]

def ids(records):
    if not isinstance(records, list):
        return set()
    return {r["id"] for r in records if isinstance(r, dict) and type(r.get("id")) is int and r["id"] > 0}

def progress(steps, completed=None, active=None, *, terminal=False, provisional=False):
    data = completed.get("data", {}) if isinstance(completed, dict) else {}
    data = data if isinstance(data, dict) else {}
    records = data.get("records")
    done = ids(records)
    # A truncated or malformed response is positive evidence only, not negative evidence.
    known = isinstance(records, list) and type(data.get("total")) is int and data["total"] == len(records) == len(done)
    active_data = active.get("data", {}) if isinstance(active, dict) else {}
    active_ids = ids(active_data.get("active_records")) if isinstance(active_data, dict) else set()
    finished = bool(terminal and steps and done.intersection(steps[-1][0]))
    rows = []
    for qids, name in steps:
        state = ("done" if done.intersection(qids) else
                 "active" if active_ids.intersection(qids) else
                 "open" if known else "unknown")
        rows.append(dict(id=qids[0],name=name,state=state,icon=QUEST_ICONS.get(qids[0],"inv_scroll_03")))
    count = sum(r["state"] == "done" for r in rows)
    # Do not mark individual prerequisites complete without evidence.
    return dict(steps=rows,done=count,total=len(rows),known=known,finished=finished,
                percent=round(100*count/len(rows)) if rows and (known or count) else None,
                provisional=provisional,stamp=completed.get("stamp") if isinstance(completed, dict) else None)

def attunement(realm, completed=None, active=None):
    faction = realm.rsplit(":", 1)[-1].casefold()
    steps = ALLIANCE if faction == "alliance" else HORDE if faction == "horde" else ()
    return progress(steps, completed, active, terminal=True)

def legendary(completed=None, active=None):
    result = progress(TALDRAMIR, completed, active, provisional=True)
    for step in result["steps"]:
        step["media_kind"], step["media_id"] = TALDRAMIR_MEDIA[step["id"]]
    result["vessels"] = VESSELS
    result["crafter_quests"] = CRAFTER_QUESTS
    result["crafter_references"] = CRAFTER_REFERENCES
    result["later_stages"] = LATER_STAGES
    result["leaf_requirement"] = (266436, "Undying Leaf", 25)
    return result

def cached(db, realm, names, now=None):
    """Bounded lookup, using realm identity and locale-independent quest IDs."""
    from armory_v2 import identity
    from localization import locale_key, region_locale
    keys = {key: name for name in names if (key := identity(realm,name))}
    result = {}
    if not keys:
        return result
    now = int(time.time()) if now is None else now
    for region in {key[0] for key in keys}:
        section = locale_key("quests/completed",region,region_locale(region))
        slugs = [key[1] for key in keys if key[0] == region]
        marks = ",".join(["%s"] * len(slugs))
        for slug, fetched, payload in db.execute(
            f"SELECT slug,fetched,payload FROM armory_sections WHERE region=%s AND section=%s AND fetched>=%s AND slug IN ({marks})",
            (region,section,now-CACHE_TTL,*slugs)):
            try:
                data = json.loads(payload)
                if isinstance(data,dict):
                    result[keys[(region,slug)]] = dict(stamp=fetched,data=data)
            except (ValueError,TypeError):
                continue
    return result
