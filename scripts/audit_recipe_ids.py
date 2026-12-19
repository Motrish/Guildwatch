#!/usr/bin/env python3
"""Read-only public/authorized Forever recipe-ID audit; never writes Guildwatch data."""
import argparse
import getpass
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "recipe_endgame_catalog.json"
MAX_PUBLIC_BYTES = 16 * 1024 * 1024

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def public_rows(locale):
    if locale not in ("de", "en"):
        raise ValueError("Invalid locale")
    url = ("https://umbralmarket.com/api/forever/v1/recipes?loc=de"
           if locale == "de" else "https://umbralmarket.com/api/forever/v1/recipes?loc=en")
    with build_opener(NoRedirect()).open(Request(url, headers={"Accept":"application/json","User-Agent":"Guildwatch-Recipe-Audit/1.0"}),timeout=15) as response:
        payload = response.read(MAX_PUBLIC_BYTES + 1)
    if len(payload) > MAX_PUBLIC_BYTES:
        raise ValueError("Catalog response too large")
    data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get("recipes"), list):
        raise ValueError("Unexpected public catalog response")
    return data["recipes"]

def public_matches(entries, rows):
    by_id, by_spell = defaultdict(list), defaultdict(list)
    for row in rows:
        by_id[row.get("recipe")].append(row)
        by_spell[row.get("spell")].append(row)
    confirmed, mismatches = [], []
    for entry in entries:
        rid, spell = entry["recipe_id"], entry["spell_id"]
        matches = by_id[rid]
        if len(matches) == len(by_spell[spell]) == 1:
            row = matches[0]
            if ((row.get("spell"), row.get("product"), row.get("profession"), row.get("skill"), row.get("taught_by"))
                    == (spell, entry["product_id"], entry["profession"],entry["skill"],[entry["item_id"]])):
                confirmed.append(rid)
                continue
        mismatches.append(rid)
    return dict(records=len(rows), confirmed=sorted(confirmed), mismatches=sorted(mismatches))

def observed_matches(entries, per_profession):
    allowed = {(e["profession_id"],e["recipe_id"]) for e in entries}
    observed = {(pid,rid) for pid,ids in per_profession.items() for rid in ids}
    return sorted(allowed & observed)

def authenticated(entries):
    # Imports only for explicitly authorized test requests, never creates a DB connection.
    sys.path.insert(0,str(ROOT))
    from armory import credentials, character_slug, character_matches
    from armory_v2 import read_profile_section
    from recipe_activity import snapshot_ids
    if not sys.stdin.isatty():
        raise ValueError("Dedicated interactive test credentials required")
    if input("Isolated test application, no production secrets? Enter LIVE-TEST: ") != "LIVE-TEST":
        raise ValueError("Test authorization not confirmed")
    region = input("Region (eu/us): ").strip().lower()
    if region not in ("eu","us"):
        raise ValueError("Invalid region")
    client = getpass.getpass("Test client ID: ")
    secret = getpass.getpass("Test client secret: ")
    if not client or not secret:
        raise ValueError("Missing test credentials")
    token = credentials({"client":client,"secret":secret},force=True)
    if not token:
        raise ValueError("Token unavailable")
    matched = set()
    reports = []
    for _ in range(10):
        name = getpass.getpass("Authorized test character name (empty to finish): ")
        if not name:
            break
        slug = character_slug(name)
        if not slug:
            raise ValueError("Invalid character name")
        snapshots = []
        for locale in ("de_DE","en_US"):
            raw = read_profile_section(region,slug,"professions",locale,token)
            if not character_matches(raw.get("character"),slug):
                raise ValueError("Missing or mismatched response identity")
            snapshot = snapshot_ids(raw)
            if not snapshot:
                raise ValueError("No verifiable numeric profession snapshot")
            snapshots.append(snapshot)
        if snapshots[0] != snapshots[1]:
            raise ValueError("Locale snapshots disagree; no acceptance")
        matches = observed_matches(entries,snapshots[0])
        matched.update(matches)
        reports.append({"professions":sorted(snapshots[0]),"observed_id_count":sum(map(len,snapshots[0].values())),
                        "matched_allowlist_ids":[list(v) for v in matches]})
    if not reports:
        raise ValueError("No authorized test profile inspected")
    expected = {(e["profession_id"],e["recipe_id"]) for e in entries}
    return {"profiles_checked":len(reports),"profiles":reports,
            "matched":len(matched),"unobserved":len(expected-matched),
            "unobserved_ids":[list(v) for v in sorted(expected-matched)],
            "scope":"observed authenticated profession IDs only; unobserved recipes remain unverified"}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public",action="store_true",help="Recheck the fixed public DE/EN catalog")
    parser.add_argument("--authenticated",action="store_true",help="Read only explicitly authorized test profiles")
    args=parser.parse_args()
    if not (args.public or args.authenticated):
        parser.error("Select --public and/or --authenticated")
    catalog=json.loads(CATALOG.read_text(encoding="utf-8"))
    entries=catalog["recipes"]
    report={"checked_at":datetime.now(timezone.utc).isoformat(),"catalog_version":catalog["version"],
            "catalog_entries":len(entries),"activation_authorized":False}
    ok=True
    try:
        if args.public:
            report["public"]={loc:public_matches(entries,public_rows(loc)) for loc in ("de","en")}
            ok &= all(not result["mismatches"] for result in report["public"].values())
        if args.authenticated:
            report["authenticated"]=authenticated(entries)
            ok &= not report["authenticated"]["unobserved"]
    except Exception as exc:
        # Never disclose request URLs, character names, response bodies, or credentials.
        report["error"]=type(exc).__name__
        if isinstance(getattr(exc,"code",None),int):
            report["http_status"]=exc.code
        ok=False
    report["complete_requested_scope"]=bool(ok)
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0 if ok else 1

if __name__=="__main__":
    raise SystemExit(main())
