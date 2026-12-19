"""Versioned, per-account dashboard preferences. No authorization decisions here."""
import json

VERSION = 1
# Stable IDs; new widgets are visible by default unless explicitly hidden.
REGISTRY = {"calendar": "Meine Termine", "characters": "Meine bestätigten Charaktere",
            "gear": "Neue Items", "professions": "Meine Berufe", "new_recipes": "Neue Rezepte",
            "raid_activity": "Meine Raid-Anmeldungen", "guild_activity": "Gildenaktivität", "legendary": "Legendary-Fortschritt"}
from auctionhouse.views import WIDGETS as AH_WIDGETS
REGISTRY.update(AH_WIDGETS)
WIDGETS = tuple(REGISTRY)

def available(**enabled):
    return [key for key in WIDGETS if enabled.get(key, False)]

def normalize(payload):
    if not isinstance(payload, dict):
        payload = {}
    def ids(values):
        if not isinstance(values, list):
            return []
        return list(dict.fromkeys(v for v in values if isinstance(v, str) and v in WIDGETS))
    order = ids(payload.get("order"))
    result = {"order": order + [v for v in WIDGETS if v not in order],
              "hidden": ids(payload.get("hidden"))}
    selection = payload.get("legendary_selection")
    if isinstance(selection, dict) and isinstance(selection.get("guild"), str) and len(selection["guild"]) <= 200:
        from quest_tracker import selected_names
        result["legendary_selection"] = dict(guild=selection["guild"], names=selected_names(selection.get("names")))
    return result

def reorder_available(order, submitted, available):
    # Reorder only editable slots; unavailable widgets retain their positions.
    available = set(available)
    selected = [key for key in normalize({"order": submitted})["order"] if key in available]
    # Require a full permutation of editable IDs to avoid stale/partial submissions.
    if len(submitted) != len(available) or set(submitted) != available:
        return order
    values = iter(selected)
    return [next(values) if key in available else key for key in order]

def load(db, user_id):
    row = db.execute("SELECT version,payload FROM dashboard_layout WHERE user_id=%s", (user_id,)).fetchone()
    if row and row[0] == VERSION:
        try:
            return normalize(json.loads(row[1]))
        except (ValueError, TypeError):
            pass
    return normalize({})

def save(db, user_id, payload):
    layout = normalize(payload)
    db.execute("INSERT INTO dashboard_layout(user_id,version,payload) VALUES (%s,%s,%s) ON CONFLICT(user_id) DO UPDATE SET version=excluded.version,payload=excluded.payload",
               (user_id, VERSION, json.dumps(layout, separators=(",", ":"))))
    return layout

def reset(db, user_id):
    db.execute("DELETE FROM dashboard_layout WHERE user_id=%s", (user_id,))
    # The pre-layout calendar filter is independent, but reset must reveal the calendar.
    db.execute("DELETE FROM dashboard_calendar WHERE user_id=%s", (user_id,))

def migrate(db):
    # Preserve the old calendar filter, including off; the new visibility control
    # initially mirrors off. Never overwrite an existing personal layout.
    for row in db.execute("SELECT user_id FROM dashboard_calendar WHERE mode='off'").fetchall():
        db.execute("INSERT INTO dashboard_layout(user_id,version,payload) VALUES (%s,%s,%s) ON CONFLICT(user_id) DO NOTHING",
                   (row[0], VERSION, json.dumps(normalize({"hidden": ["calendar"]}))))
