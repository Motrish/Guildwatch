"""One-shot, operator-only, public Forever transport/contract acceptance.

Run from the repo in an isolated test environment with its Python dependencies:
PYTHONPATH=. python3 scripts/wcl_live_acceptance.py --execute
Default is a dry run. No DB connections, runtime configuration or writes.
"""
import argparse
from datetime import datetime, timezone
import getpass
import json
import sys
import time

from warcraft_logs_contract import (
    ContractError, FOREVER_ONYXIA_ZONE, GuildIdentity, get_page, get_report,
    live_hint, metric_shape, report_code,
)


def probe(client, code, identity, *, include_metrics=False, clock=time.time, evidence=None):
    """Bounded, one-shot queries via the existing quota-protected client."""
    evidence = {} if evidence is None else evidence
    code = report_code(code)
    evidence["provider"] = "Warcraft Logs v2 / Forever Onyxia"
    evidence["activation_authorized"] = False
    evidence["sample_status"] = "incomplete"
    evidence["observed_utc"] = datetime.fromtimestamp(clock(), timezone.utc).isoformat()
    evidence["public_probe"] = "pending"
    if client.verify_forever(code) is not True:
        raise ContractError("forever_probe")
    evidence["public_probe"] = "pass"
    evidence["report_contract"] = "pending"
    report, fights, actors = get_report(client, code, identity, {FOREVER_ONYXIA_ZONE})
    actor_ids = {a.actor_id for a in actors}
    referenced_ids = {actor_id for f in fights for actor_id, _ in f.participants}
    completed = tuple(f for f in fights if f.outcome in ("kill", "wipe"))
    completed_with_resolved_actors = sum(
        any(actor_id in actor_ids for actor_id, _ in fight.participants)
        for fight in completed
    )
    missing = []
    if not completed:
        missing.append("no_completed_boss_attempt")
    if not completed_with_resolved_actors:
        missing.append("no_completed_attempt_with_resolved_actor")
    if referenced_ids - actor_ids:
        missing.append("unresolved_actor_ids")
    evidence["report_contract"] = {
        "status": "incomplete" if missing else "pass",
        "completed_attempts_with_resolved_actors": completed_with_resolved_actors,
        "zone_id": report.zone_id,
        "guild_identity_matches": True,
        "boss_attempts": len(fights),
        "kills": sum(f.outcome == "kill" for f in fights),
        "wipes": sum(f.outcome == "wipe" for f in fights),
        "wipes_with_health_percent": sum(f.outcome == "wipe" and f.boss_health_percent is not None for f in fights),
        "in_progress": sum(f.outcome == "in_progress" for f in fights),
        "unknown_outcomes": sum(f.outcome == "unknown" for f in fights),
        "player_actors": len(actors),
        "referenced_actor_ids": len(referenced_ids),
        "unresolved_actor_ids": len(referenced_ids - actor_ids),
        "participants_with_spec": sum(spec is not None for f in fights for _, spec in f.participants),
    }
    observed = int(clock() * 1000)
    # No names, codes, URLs, credentials or per-character data in shareable evidence.
    hint = live_hint(report, fights, now_ms=observed, observed_ms=observed)
    evidence["live_hint"] = {
        "classification": hint["state"],
        "proposed_interval_seconds": hint["poll_seconds"],
        "real_live_report_observed": hint["state"] == "live",
        "completed_attempts_for_widget": len(hint["attempts"]),
    }
    evidence["guild_page"] = "pending"
    reports, more, skipped = get_page(client, identity, report.zone_id, 1,
                                     max(0, report.start_ms - 1), report.end_ms + 1)
    sample_found = code in {r.code for r in reports}
    if not sample_found:
        missing.append("sample_not_on_first_page")
    evidence["guild_page"] = {"status": "sample_found" if sample_found else "sample_not_on_first_page",
                              "public_matching_reports": len(reports), "skipped": skipped, "more_pages": more}
    evidence["sample_missing"] = missing
    evidence["metric_contract"] = "not_requested"
    if include_metrics:
        selected = next((f for f in fights if f.outcome == "kill"), None)
        if selected is None:
            evidence["metric_contract"] = "no_completed_kill"
        else:
            evidence["metric_contract"] = "pending"
            evidence["metric_contract"] = metric_shape(client, report, selected)
    evidence["observed_utc"] = datetime.fromtimestamp(clock(), timezone.utc).isoformat()
    evidence["sample_status"] = "incomplete" if missing else "complete"
    # This is provider evidence, not full runtime or live-widget acceptance.
    return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Perform authenticated read-only queries")
    parser.add_argument("--metrics", action="store_true", help="Also request bounded metric container shapes for one kill")
    args = parser.parse_args(argv)
    if not args.execute:
        print("DRY RUN: no network, credentials, database or activation. "
              "Use --execute only on docker-test with a dedicated public API client. "
              "Provide a public Forever Onyxia report and its independently verified guild ID, realm slug and region.")
        return 0
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("BLOCKED: interactive terminal required; no credentials through pipes.", file=sys.stderr)
        return 2
    if input("Isolated docker-test, dedicated test client, public guild report only? Type LIVE-TEST: ") != "LIVE-TEST":
        print("BLOCKED: isolation not confirmed.")
        return 2
    evidence = {}
    try:
        # Import runtime transport only once the operator opts in. This reuses the
        # exact application endpoints, token rotation, response bound and quota gate.
        from warcraft_logs import Client, WarcraftLogsError, validate_credentials
        code = report_code(input("Public Forever Onyxia report code (16 characters): ").strip())
        identity = GuildIdentity(int(input("Expected public WCL guild ID: ").strip()),
                                 input("Expected WCL realm slug: ").strip(),
                                 input("Expected WCL region slug: ").strip())
        client_id = getpass.getpass("Dedicated test client ID: ")
        secret = getpass.getpass("Dedicated test client secret: ")
        validate_credentials(client_id, secret)
        client = Client({"enabled": True, "client": client_id, "secret": secret})
        try:
            probe(client, code, identity, include_metrics=args.metrics, evidence=evidence)
        except (ContractError, WarcraftLogsError) as exc:
            evidence["error_code"] = str(exc)
    except (ValueError, EOFError, KeyboardInterrupt):
        print("BLOCKED: invalid input or cancelled.")
        return 2
    except Exception:
        # Do not print exception details or tracebacks; they could contain
        # upstream payloads, headers or input values.
        print("BLOCKED: client setup or transport error.", file=sys.stderr)
        return 2
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 2 if "error_code" in evidence or evidence.get("sample_status") != "complete" else 0


if __name__ == "__main__":
    sys.exit(main())
