"""Validate a proposed tag against a reviewed main commit and its push CI.

No tags, releases, signatures or deployment are created here.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

REQUIRED = {"test", "secret-scan", "codeql", "dependency-audit", "guildwatch-merge-gate"}

def require_ci(runs, sha, jobs_for):
    matches = [r for r in runs if r.get("head_sha") == sha and r.get("head_branch") == "main" and r.get("event") == "push"]
    if not matches:
        raise ValueError("Missing main push CI")
    run = max(matches, key=lambda r: r["id"])
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise ValueError("Main push CI not successful")
    jobs = jobs_for(run["id"])
    if len(jobs) != len(REQUIRED) or {j["name"] for j in jobs} != REQUIRED or any(j.get("status") != "completed" or j.get("conclusion") != "success" for j in jobs):
        raise ValueError("Required CI jobs missing or unsuccessful")

def gh(path):
    return json.loads(subprocess.check_output(["gh", "api", path], text=True))

def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: check_release.py vVERSION FULL_REVIEWED_SHA")
    tag, sha = sys.argv[1:]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise SystemExit("Expected full reviewed SHA")
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from release_version import VERSION
    if tag != "v" + VERSION:
        raise SystemExit("Tag does not match VERSION")
    repo = "repos/Motrish/Guildwatch"
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip() != sha:
        raise SystemExit("Checkout does not match reviewed SHA")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True).strip():
        raise SystemExit("Checkout must be clean")
    if gh(repo + "/git/ref/heads/main")["object"]["sha"] != sha:
        raise SystemExit("Reviewed SHA is not current main")
    runs = gh(repo + "/actions/workflows/ci.yml/runs?branch=main&event=push&head_sha=" + sha)["workflow_runs"]
    require_ci(runs, sha, lambda run_id: gh(repo + f"/actions/runs/{run_id}/jobs?per_page=100")["jobs"])
    print("Release candidate verified:", tag, sha)

if __name__ == "__main__":
    main()
