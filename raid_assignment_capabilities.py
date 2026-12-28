"""Inactive Forever ability catalogue and conservative availability resolver.

Catalogued spell details are document evidence, not proof of a player's
learned spells or live game state. No live fetch, no runtime registration.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, unquote

CLASSES = frozenset(("WARRIOR", "PALADIN", "HUNTER", "ROGUE", "PRIEST",
                     "SHAMAN", "MAGE", "WARLOCK", "DRUID"))
SCOPES = frozenset(("self", "ally", "enemy", "ally_or_enemy", "party", "raid"))
ELEMENTS = frozenset(("earth", "fire", "water", "air"))
_TOKEN = re.compile(r"[a-z][a-z0-9_]{0,79}")
_FIELDS = frozenset(("spell_id", "key", "en", "de", "class_token", "level",
                     "icon", "effects", "scope", "radius", "range", "cooldown",
                     "element", "exclusive_group", "stack_group", "conditions", "source"))


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _token(value):
    return type(value) is str and _TOKEN.fullmatch(value) is not None


def _number(value, low, high):
    return type(value) is int and low <= value <= high


def _tokens(values):
    return (type(values) is list and all(_token(x) for x in values)
            and len(set(values)) == len(values))


def _verified_source(url, spell_id):
    if type(url) is not str:
        return False
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.netloc == "www.wowhead.com"
            and not parsed.query and not parsed.fragment
            and re.fullmatch(r"/forever/(?:de/)?spell=" + str(spell_id)
                             + r"/[a-z0-9-]+", unquote(parsed.path)) is not None)


@dataclass(frozen=True)
class Ability:
    spell_id: int
    key: str
    en: str
    de: str
    class_token: str
    level: int
    icon: str | None
    effects: tuple[str, ...]
    scope: str
    radius: int | None
    range: int | None
    cooldown: int | None
    element: str | None
    exclusive_group: str | None
    stack_group: str | None
    conditions: tuple[str, ...]
    source: str


@dataclass(frozen=True)
class Catalog:
    version: str
    complete: bool
    digest: str
    abilities: tuple[Ability, ...]


def load_catalog(path=None):
    """Load a versioned reviewed local document; validation fails closed."""
    path = Path(path) if path is not None else Path(__file__).with_suffix(".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    _check(type(data) is dict and set(data) == {"schema_version", "catalog_version",
           "edition", "complete", "abilities"}, "catalog_fields")
    _check(type(data["schema_version"]) is int and data["schema_version"] == 1
           and data["edition"] == "wow-forever"
           and type(data["complete"]) is bool
           and type(data["catalog_version"]) is str
           and re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", data["catalog_version"]),
           "catalog_version")
    _check(type(data["abilities"]) is list and 0 < len(data["abilities"]) <= 5000,
           "catalog_abilities")
    abilities, ids = [], set()
    for row in data["abilities"]:
        _check(type(row) is dict and set(row) == _FIELDS, "ability_fields")
        spell_id = row["spell_id"]
        _check(_number(spell_id, 1, 2**31 - 1) and spell_id not in ids, "spell_id")
        ids.add(spell_id)
        _check(_token(row["key"]) and type(row["class_token"]) is str
               and row["class_token"] in CLASSES and _number(row["level"], 1, 60),
               "ability_identity")
        _check(all(type(row[k]) is str and 0 < len(row[k]) <= 100
                   and row[k].isprintable() for k in ("en", "de")), "ability_name")
        _check(all(row[k] is None or _token(row[k])
                   for k in ("icon", "exclusive_group", "stack_group")), "ability_token")
        _check(type(row["scope"]) is str and row["scope"] in SCOPES
               and (row["element"] is None or
                    (type(row["element"]) is str and row["element"] in ELEMENTS)),
               "ability_scope")
        _check(row["element"] is None or row["class_token"] == "SHAMAN",
               "totem_class")
        _check(all(row[k] is None or _number(row[k], 0, cap)
                   for k, cap in (("range", 200), ("radius", 200), ("cooldown", 86400))),
               "ability_measurement")
        _check(_tokens(row["effects"]) and row["effects"]
               and _tokens(row["conditions"]), "ability_effects")
        _check(_verified_source(row["source"], spell_id), "ability_source")
        abilities.append(Ability(**dict(row, effects=tuple(row["effects"]),
                                        conditions=tuple(row["conditions"]))))
    # Canonical ordering for semantically equivalent catalogue contents.
    canonical = dict(data, abilities=sorted(data["abilities"], key=lambda a: a["spell_id"]))
    for row in canonical["abilities"]:
        row["effects"] = sorted(row["effects"])
        row["conditions"] = sorted(row["conditions"])
    digest = sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode()).hexdigest()
    return Catalog(data["catalog_version"], data["complete"], digest,
                   tuple(sorted(abilities, key=lambda a: a.spell_id)))


@dataclass(frozen=True)
class Availability:
    ability: Ability
    state: str
    reason: str


def resolve(catalog, *, class_token, level=None, learned_spell_ids=None,
            confirmed_conditions=()):
    """Resolve from current authorized server data, not declared class alone.

    Missing learned-spell/talent evidence is unknown. Unlisted spell ranks
    and incomplete source coverage remain unknown (never negative evidence).
    The caller must pass only verified learned IDs, never client form fields.
    The method does not assert availability in combat: resources, positioning,
    cooldown readiness, targets, stacking and changing stance still matter.
    """
    _check(type(catalog) is Catalog, "catalog")
    _check(class_token is None or (type(class_token) is str and class_token in CLASSES),
           "class_token")
    _check(level is None or _number(level, 1, 60), "level")
    ids = None if learned_spell_ids is None else frozenset(learned_spell_ids)
    _check(ids is None or all(_number(s, 1, 2**31 - 1) for s in ids), "learned_ids")
    conditions = frozenset(confirmed_conditions)
    _check(all(_token(c) for c in conditions), "conditions")
    result = []
    for ability in catalog.abilities:
        if class_token is not None and ability.class_token != class_token:
            result.append(Availability(ability, "not_applicable", "other_class"))
        elif class_token is None:
            result.append(Availability(ability, "unknown", "class_missing"))
        elif level is None:
            result.append(Availability(ability, "unknown", "level_missing"))
        elif level < ability.level:
            result.append(Availability(ability, "not_applicable", "level_requirement"))
        elif ids is None or ability.spell_id not in ids:
            result.append(Availability(ability, "unknown", "learned_spell_unverified"))
        elif not set(ability.conditions).issubset(conditions):
            result.append(Availability(ability, "unknown", "condition_unverified"))
        else:
            result.append(Availability(ability, "confirmed", "source_and_spell_verified"))
    return tuple(result)


def confirmed_effects(availability):
    """Deduplicate spell ranks/effects; no claim about stack compatibility."""
    return frozenset(effect for item in availability if item.state == "confirmed"
                     for effect in item.ability.effects)
