"""Read-only, bounded presentation for the compact market table."""
from .statistics import change

# Subsets of the versioned Materials catalog, identified by item ID, not
# translated names or arbitrary upstream strings. The original categories
# remain available; unclassified items stay in Materials.
MATERIAL_GROUPS = {
    "herbs": ("Kräuter", (8846, 13468, 13463, 13467, 13465, 8839, 8836,
                         13464, 8838, 8845, 8831, 3819, 13466, 3369, 3818, 4625)),
    "stone": ("Erze & Steine", (12365,)),
    "elemental": ("Elementar", (12808, 7078, 7080, 7082, 7068, 7067, 7069,
                               7070, 7076, 7077, 12803)),
}

QUALITY = {
    "poor": 0, "schlecht": 0, "common": 1, "gewöhnlich": 1,
    "uncommon": 2, "ungewöhnlich": 2, "rare": 3, "selten": 3,
    "epic": 4, "episch": 4, "legendary": 5, "legendär": 5,
}


def matches(row, category):
    if not category:
        return True
    if category == "craftable":
        return bool(row.get("recipes"))
    if category in MATERIAL_GROUPS:
        return row["category"] == "Materials" and row["item_id"] in MATERIAL_GROUPS[category][1]
    return row["category"] == category


def category_label(row):
    for group, (label, _) in MATERIAL_GROUPS.items():
        if matches(row, group):
            return label
    return row["category_label"]


def filters(items, labels):
    """Use only actually tracked groups and their real, pinned item icons."""
    from .item_visuals import representative_rows
    representatives = representative_rows(items)
    result = [("", "Alle", None)]
    for key, (label, _) in MATERIAL_GROUPS.items():
        representative = next((r for r in items if matches(r, key) and r.get("icon_url")), None)
        if representative:
            result.append((key, label, representative))
    result.extend((key, label, representatives[key]) for key, label in labels.items()
                  if key in representatives)
    craftable = next((r for r in items if matches(r, "craftable") and r.get("icon_url")), None)
    if craftable:
        result.append(("craftable", "Herstellbar", craftable))
    return result


def trend(values):
    """Seven rolling daily buckets (oldest first), retaining missing days.

    Percent is change from the first observed bucket to the last observed
    bucket, not a fabricated full seven-day return. Draw only adjacent buckets.
    """
    valid = [v for v in values if v is not None]
    if not valid:
        return dict(points=[], segments=[], percent=None)
    low, high = min(valid), max(valid)
    points, segments = [], []
    previous = None
    for i, value in enumerate(values):
        if value is None:
            previous = None
            continue
        x = 4 + 16 * i
        y = 16 if high == low else round(28 - 24 * (value - low) / (high - low), 2)
        point = (x, y)
        points.append(point)
        if previous is not None:
            segments.append((previous, point))
        previous = point
    return dict(points=points, segments=segments,
                percent=change(valid[-1], valid[0]) if len(valid) >= 2 else None)


def decorate(items, histories, fresh):
    for row in items:
        row["compact_category"] = category_label(row)
        tooltip = row.get("tooltip")
        quality = tooltip.get("quality") if isinstance(tooltip, dict) else None
        row["compact_quality"] = QUALITY.get(quality.casefold(), 1) if isinstance(quality, str) else 1
        row["compact_trend"] = trend(histories.get(row["item_id"], [None]*7))
        # Hypothetical gross difference at the observed market price, not
        # executable profit, fees or sales. No current margin on stale data.
        cost, market = row.get("craft_cost"), row.get("market")
        row["compact_margin"] = market - cost if fresh and market is not None and cost is not None else None
        row["compact_margin_percent"] = (round(row["compact_margin"] / market * 100, 1)
                                         if row["compact_margin"] is not None and market else None)
        row["compact_listings"] = row.get("listings")
