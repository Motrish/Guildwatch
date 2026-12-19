"""Direct AH material purchases using the offers in the same market snapshot."""
from collections import defaultdict
import hashlib
import json


def recipe_signature(entry):
    return hashlib.sha256(json.dumps(entry.get("recipes", []), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def quotes(offers, catalog):
    """Estimate sufficient units at ascending unit prices; regular stacks may be indivisible."""
    grouped = defaultdict(list)
    for offer in offers:
        grouped[offer.item_id].append((offer.unit_price, offer.quantity))
    ladders = {i: sorted(rows) for i, rows in grouped.items()}
    result = {}
    for i, entry in catalog.items():
        if not entry.get("recipes"):
            continue
        variants = []
        for recipe in entry["recipes"]:
            materials = []
            for reagent in recipe["ingredients"]:
                ident, remaining = reagent["id"], reagent["quantity"]
                subtotal = 0
                for price, quantity in ladders.get(ident, []):
                    take = min(remaining, quantity)
                    subtotal += take * price
                    remaining -= take
                    if not remaining:
                        break
                materials.append({**reagent, "cost": subtotal if not remaining else None, "missing_units": remaining})
            complete = all(m["cost"] is not None for m in materials)
            batch = sum(m["cost"] for m in materials) if complete else None
            variants.append({"spell_id": recipe["spell_id"], "materials": materials, "batch_cost": batch,
                             "unit_cost": (batch + recipe["yield"] - 1) // recipe["yield"] if complete else None})
        result[i] = variants
    return result


def comparison(entry, variants=None, minimum=None):
    """Only compare complete quotes; unknown materials are never treated as free."""
    variants = variants or []
    complete = [v for v in variants if v["unit_cost"] is not None]
    best = min(complete, key=lambda v: (v["unit_cost"], v["spell_id"])) if complete else None
    cost = best["unit_cost"] if best else None
    return {"craft_quotes": variants, "craft_cost": cost, "craft_spell": best["spell_id"] if best else None,
            "craft_saving": minimum - cost if minimum is not None and cost is not None else None,
            "craft_status": "available" if best else "missing" if variants else "pending" if entry.get("recipes") else "none"}
