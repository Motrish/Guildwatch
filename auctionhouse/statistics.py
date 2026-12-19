"""Integer copper prices; quantity-aware robust statistics. No inferred sales."""
from dataclasses import dataclass
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import math

@dataclass(frozen=True)
class Offer:
    item_id: int
    auction_id: int
    quantity: int
    unit_price: int
    kind: str

def positive(value):
    return type(value) is int and 0 < value <= 10**15

def normalize(regular, commodities, tracked):
    results = []
    seen = set()
    for kind, document in (("auction",regular),("commodity",commodities)):
        if not isinstance(document,dict) or not isinstance(document.get("auctions"),list):
            raise ValueError("Missing or invalid auction list")
        for record in document["auctions"]:
            if not isinstance(record,dict) or not isinstance(record.get("item"),dict):
                raise ValueError("Malformed auction record")
            item = record["item"].get("id")
            if not positive(item):
                raise ValueError("Invalid auction item ID")
            if item not in tracked:
                continue
            aid, quantity = record.get("id"), record.get("quantity")
            if not positive(aid) or not positive(quantity):
                raise ValueError("Invalid auction ID or quantity")
            if kind=="auction" and "buyout" not in record:
                continue  # Bid-only listing, not comparable to an immediate purchase.
            price = record.get("unit_price" if kind=="commodity" else "buyout")
            if not positive(price):
                raise ValueError("Invalid buyout or unit price")
            price = price if kind=="commodity" else (price+quantity-1)//quantity
            key = (kind,aid)
            if key in seen:
                raise ValueError("Duplicate auction ID in upstream listing")
            seen.add(key)
            results.append(Offer(item,aid,quantity,price,kind))
    return results

def quantile(points, q):
    """Weighted nearest-rank quantile; O(n log n), independent of stack size."""
    if not points or not 0 <= q <= 1:
        raise ValueError("No observations or invalid quantile")
    total = sum(weight for _,weight in points)
    target = max(1,math.ceil(total*q))
    count=0
    for value,weight in sorted(points):
        count+=weight
        if count>=target:
            return value
    raise AssertionError("Invalid weighted data")

def fingerprint(offers):
    canonical = sorted((o.kind,o.auction_id,o.item_id,o.quantity,o.unit_price) for o in offers)
    return hashlib.sha256(json.dumps(canonical,separators=(",",":")).encode()).hexdigest()

def summarize(offers):
    points=[(o.unit_price,o.quantity) for o in offers]
    if not points:
        return dict(units=0,listings=0,minimum=None,market=None,maximum=None,mad=None,p10=None,p90=None,cheap_units=0,depth20=None)
    units=sum(w for _,w in points)
    market=quantile(points,.5)
    mad=quantile([(abs(p-market),w) for p,w in points],.5)
    # Magnitude and depth: avoid labelling tiny routine variation an anomaly.
    floor=market-max(6*mad,math.ceil(market*.5))
    cheap_units=sum(w for p,w in points if p<floor)
    limit=min(units,20)
    remaining=limit
    cost=0
    # Regular auctions are rounded per unit: this is a depth estimate, not an executable order.
    for p,w in sorted(points):
        take=min(remaining,w)
        cost+=p*take
        remaining-=take
        if not remaining:
            break
    return dict(units=units,listings=len(points),minimum=min(p for p,_ in points),market=market,
                maximum=max(p for p,_ in points),mad=mad,p10=quantile(points,.1),p90=quantile(points,.9),
                cheap_units=cheap_units,depth20=(cost+limit-1)//limit if limit==20 else None)

def aggregate(offers, catalog):
    grouped=defaultdict(list)
    for o in offers:
        grouped[o.item_id].append(o)
    return {i:summarize(grouped[i]) for i in catalog}

def reference(prices):
    return quantile([(i,1) for i in prices if i is not None],.5) if any(i is not None for i in prices) else None

def change(current, previous):
    if current is None or not previous:
        return None
    return round((current-previous)/previous*100,2)

def signal(row):
    if row.get("market") is None or row.get("samples",0)<4 or row.get("units",0)<10:
        return "insufficient"
    delta=change(row["market"],row.get("reference"))
    if delta is None:
        return "insufficient"
    return "buy" if delta<=-15 else "wait" if delta>=15 else "normal"
