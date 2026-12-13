#!/usr/bin/env python3
"""Fail-closed operator merge command. Run from a trusted checkout of main."""
import argparse
import json
import re
import subprocess
from urllib.parse import urlencode

REQUIRED = {"test", "secret-scan", "codeql", "dependency-audit", "guildwatch-merge-gate"}
ACTIONS_APP = 15368

class Blocked(RuntimeError):
    pass

def require(condition, message):
    if not condition:
        raise Blocked(message)

def api(path, *args):
    return json.loads(subprocess.check_output(["gh", "api", path, *args], text=True))

def validate_protection(rule):
    status = rule.get("required_status_checks") or {}
    checks = {c.get("context"): c.get("app_id") for c in status.get("checks", [])}
    require(status.get("strict") is True, "Strict required status checks not enabled")
    require(all(checks.get(name) == ACTIONS_APP for name in REQUIRED),
            "Required checks must be pinned to GitHub Actions")
    require((rule.get("enforce_admins") or {}).get("enabled") is True,
            "Administrator bypass is not disabled")
    reviews = rule.get("required_pull_request_reviews")
    require(isinstance(reviews, dict), "Pull requests are not required")
    require(not any((reviews.get("bypass_pull_request_allowances") or {}).values()),
            "Pull request bypass allowances are configured")
    for flag in ("allow_force_pushes", "allow_deletions"):
        require((rule.get(flag) or {}).get("enabled") is False, flag + " must be disabled")

def validate_pr(pr, repo, number, sha, main):
    require(pr.get("number") == number and pr.get("state") == "open" and
            pr.get("draft") is False and pr.get("merged") is False, "PR is not open and ready")
    require(pr.get("mergeable") is True, "PR is conflicting or mergeability unknown")
    require(pr["base"]["ref"] == "main" and pr["base"]["repo"]["full_name"] == repo,
            "PR does not target this repository's main")
    require(pr["base"]["sha"] == main, "PR base SHA changed or is stale")
    require(pr["head"]["sha"] == sha, "Reviewed head SHA changed")
    require(pr["head"]["repo"]["full_name"] == repo, "Fork PRs require manual review")

def select_run(data, number, sha, repo):
    runs = [r for r in data["workflow_runs"] if r.get("event") == "pull_request"
            and r.get("head_sha") == sha and r.get("path") == ".github/workflows/ci.yml"
            and (r.get("head_repository") or {}).get("full_name") == repo
            and any(p.get("number") == number and p.get("base", {}).get("ref") == "main"
                    for p in r.get("pull_requests", []))]
    require(runs, "No matching Server CI pull-request run")
    run = max(runs, key=lambda r: (r["run_number"], r["run_attempt"]))
    require(run.get("status") == "completed" and run.get("conclusion") == "success",
            "Latest matching PR CI has not succeeded")
    return run

def validate_jobs(data):
    jobs = data["jobs"]
    require(data["total_count"] == len(jobs), "Incomplete CI job listing")
    for name in REQUIRED:
        matching = [j for j in jobs if j.get("name") == name]
        require(len(matching) == 1 and matching[0].get("status") == "completed"
                and matching[0].get("conclusion") == "success", "CI job not successful: " + name)
    require(all(j.get("status") == "completed" and j.get("conclusion") == "success" for j in jobs),
            "A CI job is not successful")

def check_and_merge(repo, number, sha, execute=False, request=api):
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "Invalid repository")
    require(number > 0 and re.fullmatch(r"[0-9a-f]{40}", sha), "Full reviewed SHA required")
    root = "repos/" + repo
    pr_path = f"{root}/pulls/{number}"
    main_path = root + "/branches/main"
    protection = main_path + "/protection"
    validate_protection(request(protection))
    main = request(main_path)["commit"]["sha"]
    validate_pr(request(pr_path), repo, number, sha, main)
    comparison = request(f"{root}/compare/{main}...{sha}")
    require(comparison.get("behind_by") == 0 and comparison.get("ahead_by", 0) > 0,
            "Head is not up to date with main")
    query = urlencode({"event": "pull_request", "head_sha": sha, "per_page": 100})
    run = select_run(request(f"{root}/actions/workflows/ci.yml/runs?{query}"), number, sha, repo)
    validate_jobs(request(f"{root}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"))
    # Recheck mutable state. Strict server-side protection is the final race guard.
    validate_protection(request(protection))
    require(request(main_path)["commit"]["sha"] == main, "main moved; sync and rerun CI")
    validate_pr(request(pr_path), repo, number, sha, main)
    if not execute:
        return {"ready": True, "head": sha, "run_id": run["id"]}
    result = request(pr_path + "/merge", "--method", "PUT", "-f", "sha=" + sha,
                     "-f", "merge_method=merge")
    require(result.get("merged") is True, "GitHub refused the merge")
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int)
    parser.add_argument("--repo", default="Motrish/Guildwatch")
    parser.add_argument("--sha", required=True, help="Reviewed full PR head SHA")
    parser.add_argument("--merge", action="store_true", help="Execute merge; otherwise dry run")
    args = parser.parse_args()
    try:
        print(json.dumps(check_and_merge(args.repo, args.number, args.sha, args.merge)))
    except (Blocked, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Merge blocked: {error}\n")

if __name__ == "__main__":
    main()
