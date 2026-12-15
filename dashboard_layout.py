"""Versioned, per-account dashboard preferences. No authorization decisions here."""
import json
import sqlite3
from database import execute_portable

VERSION = 1
# Stable IDs; new widgets are visible by default unless explicitly hidden.
REGISTRY = {"calendar": "Meine Termine", "characters": "Meine bestätigten Charaktere",
            "gear": "Meine Ausrüstungsänderungen", "professions": "Meine Berufe",
            "raid_activity": "Meine Raid-Anmeldungen", "guild_activity": "Gildenaktivität"}
WIDGETS = tuple(REGISTRY)

def available(**enabled):
    return [key for key in WIDGETS if enabled.get(key, False)]
SCHEMA = """CREATE TABLE IF NOT EXISTS dashboard_layout (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    payload TEXT NOT NULL
);"""

def normalize(payload):
    if not isinstance(payload, dict):
        payload = {}
    def ids(values):
        if not isinstance(values, list):
            return []
        return list(dict.fromkeys(v for v in values if isinstance(v, str) and v in WIDGETS))
    order = ids(payload.get("order"))
    return {"order": order + [v for v in WIDGETS if v not in order],
            "hidden": ids(payload.get("hidden"))}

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
    row = execute_portable(db,"SELECT version,payload FROM dashboard_layout WHERE user_id=?", (user_id,)).fetchone()
    if row and row[0] == VERSION:
        try:
            return normalize(json.loads(row[1]))
        except (ValueError, TypeError):
            pass
    return normalize({})

def save(db, user_id, payload):
    layout = normalize(payload)
    execute_portable(db,"INSERT INTO dashboard_layout(user_id,version,payload) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET version=excluded.version,payload=excluded.payload",
               (user_id, VERSION, json.dumps(layout, separators=(",", ":"))))
    return layout

def reset(db, user_id):
    execute_portable(db,"DELETE FROM dashboard_layout WHERE user_id=?", (user_id,))
    # The pre-layout calendar filter is independent, but reset must reveal the calendar.
    execute_portable(db,"DELETE FROM dashboard_calendar WHERE user_id=?", (user_id,))

def migrate(db):
    if isinstance(db, sqlite3.Connection):
        db.executescript(SCHEMA)
    # Preserve the old calendar filter, including off; the new visibility control
    # initially mirrors off. Never overwrite an existing personal layout.
    for row in execute_portable(db, "SELECT user_id FROM dashboard_calendar WHERE mode='off'").fetchall():
        execute_portable(db,"INSERT INTO dashboard_layout(user_id,version,payload) VALUES (?,?,?) ON CONFLICT(user_id) DO NOTHING",
                   (row[0], VERSION, json.dumps(normalize({"hidden": ["calendar"]}))))
