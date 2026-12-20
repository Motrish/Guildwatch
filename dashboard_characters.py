"""Read-only projection of authorized cached character profession rows."""

PRIMARY_IDS = frozenset({164, 165, 171, 182, 186, 197, 202, 333, 393})
SECONDARY_IDS = frozenset({129, 185, 356})


def skill_value(value, minimum=0):
    # Armory skills are integral. Reject malformed or missing cache values.
    if type(value) in (int, float) and minimum <= value <= 2147483647 and int(value) == value:
        return int(value)
    return None


def profession_summary(rows, localized_name):
    """Deduplicate tiers without combining values from different tiers."""
    groups = {"primary": [], "secondary": [], "other": []}
    by_id = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        pid = raw.get("id")
        pid = pid if type(pid) is int and pid > 0 else 0
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        name = localized_name(pid, name)
        skill = skill_value(raw.get("skill"))
        maximum = skill_value(raw.get("maximum"), 1)
        key = pid or name.casefold()
        row = dict(id=pid, name=name, skill=skill, maximum=maximum,
                   complete=maximum is not None and skill is not None and skill >= maximum)
        priority = (maximum or 0, skill if skill is not None else -1)
        if key not in by_id or priority > by_id[key][0]:
            by_id[key] = (priority, row)
    for _, row in by_id.values():
        pid = row["id"]
        group = "primary" if pid in PRIMARY_IDS else "secondary" if pid in SECONDARY_IDS else "other"
        groups[group].append(row)
    for rows in groups.values():
        rows.sort(key=lambda row: row["name"].casefold())
    return groups
