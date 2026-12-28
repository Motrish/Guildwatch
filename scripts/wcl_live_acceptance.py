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
    ContractError, FOREVER_ACCEPTANCE_ZONES, FOREVER_ONYXIA_ZONE, GuildIdentity,
    acceptance_zone, get_page, get_report, live_hint, metric_shape, report_code,
    verify_public_sample,
)


def probe(client, code, identity, *, expected_zone=FOREVER_ONYXIA_ZONE,
          include_metrics=False, clock=time.time, evidence=None):
    """Bounded, one-shot queries via the existing quota-protected client."""
    evidence = {} if evidence is None else evidence
    code = report_code(code)
    evidence["provider"] = "Warcraft Logs v2 / Forever"
    evidence["activation_authorized"] = False
    evidence["sample_status"] = "incomplete"
    evidence["observed_utc"] = datetime.fromtimestamp(clock(), timezone.utc).isoformat()
    evidence["probe_stage"] = "expected_zone"
    evidence["expected_zone_id"] = acceptance_zone(expected_zone)
    evidence["probe_stage"] = "public_probe"
    evidence["public_probe"] = "pending"
    verify_public_sample(client, code, expected_zone)
    evidence["public_probe"] = "pass"
    evidence["probe_stage"] = "report_contract"
    evidence["report_contract"] = "pending"
    report, fights, actors = get_report(client, code, identity, {expected_zone})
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
    evidence["probe_stage"] = "live_hint"
    hint = live_hint(report, fights, now_ms=observed, observed_ms=observed)
    evidence["live_hint"] = {
        "classification": hint["state"],
        "proposed_interval_seconds": hint["poll_seconds"],
        "real_live_report_observed": hint["state"] == "live",
        "completed_attempts_for_widget": len(hint["attempts"]),
    }
    evidence["probe_stage"] = "guild_page"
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
            evidence["probe_stage"] = "metric_contract"
            evidence["metric_contract"] = "pending"
            evidence["metric_contract"] = metric_shape(client, report, selected)
    evidence["observed_utc"] = datetime.fromtimestamp(clock(), timezone.utc).isoformat()
    evidence["sample_status"] = "incomplete" if missing else "complete"
    evidence.pop("probe_stage", None)
    # This is provider evidence, not full runtime or live-widget acceptance.
    return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Perform authenticated read-only queries")
    parser.add_argument("--metrics", action="store_true", help="Also request bounded metric container shapes for one kill")
    parser.add_argument("--zone", type=int, choices=sorted(FOREVER_ACCEPTANCE_ZONES),
                        default=FOREVER_ONYXIA_ZONE,
                        help="Expected public Forever zone: 3001 Onyxia (default), 3003 Barrow Deeps")
    args = parser.parse_args(argv)
    if not args.execute:
        print("DRY RUN: no network, credentials, database or activation. "
              "Use --execute only on docker-test with a dedicated public API client. "
              "Provide a public Forever guild report from the expected zone and its independently verified guild ID, realm slug and region.")
        return 0
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("BLOCKED: interactive terminal required; no credentials through pipes.", file=sys.stderr)
        return 2
    if input("Isolated docker-test, dedicated test client, public guild report only? Type LIVE-TEST: ") != "LIVE-TEST":
        print("BLOCKED: isolation not confirmed.")
        return 2
    evidence = {"activation_authorized": False, "sample_status": "incomplete"}
    stage = "runtime_import"
    try:
        # Reuse the production client's transport/quota gate, but never its
        # control-center configuration or runtime probe/activation path.
        from warcraft_logs import Client, WarcraftLogsError, validate_credentials
    except ModuleNotFoundError:
        print("BLOCKED: runtime dependency missing; install repository requirements in the isolated venv.",
              file=sys.stderr)
        return 2
    except Exception:
        print("BLOCKED: runtime import failed.", file=sys.stderr)
        return 2
    try:
        stage = "operator_input"
        code = report_code(input("Public Forever guild report code (16 characters): ").strip())
        identity = GuildIdentity(int(input("Expected public WCL guild ID: ").strip()),
                                 input("Expected WCL realm slug: ").strip(),
                                 input("Expected WCL region slug: ").strip())
        stage = "credentials"
        client_id = getpass.getpass("Dedicated test client ID: ")
        secret = getpass.getpass("Dedicated test client secret: ")
        validate_credentials(client_id, secret)
        stage = "client_setup"
        client = Client({"enabled": True, "client": client_id, "secret": secret})
        stage = "probe"
        probe(client, code, identity, expected_zone=args.zone,
              include_metrics=args.metrics, evidence=evidence)
    except (ContractError, WarcraftLogsError) as exc:
        # These exception classes carry only code-owned, fixed errors. Never
        # print an upstream exception, raw field value, credentials or traceback.
        evidence["error_code"] = str(exc)
        evidence["error_stage"] = evidence.pop("probe_stage", stage)
        if isinstance(exc, ContractError) and exc.field_path:
            evidence["error_field"] = exc.field_path
    except (ValueError, EOFError, KeyboardInterrupt):
        print("BLOCKED: invalid input or cancelled.")
        return 2
    except Exception:
        evidence["error_stage"] = evidence.pop("probe_stage", stage)
        evidence["error_code"] = "unexpected_error"
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 2 if "error_code" in evidence or evidence.get("sample_status") != "complete" else 0


if __name__ == "__main__":
    sys.exit(main())
