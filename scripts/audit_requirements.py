"""Strict dependency audit with the owner-authorized single-Pillow exception (#265)."""
from datetime import datetime, date, timezone
from pathlib import Path
import subprocess
import sys

EXPIRY = date(2027, 1, 3)  # UTC, exclusive; upstream release planned 2027-01-02.
CVE = "CVE-2026-137940"
ROOT = Path(__file__).resolve().parents[1]


def audit_args(requirements: str, today: date) -> list[str]:
    args = [sys.executable, "-m", "pip_audit", "-r", "requirements.txt", "--strict"]
    # Exception only for the existing exact pin; no other package/advisory or
    # alternate requirements file is exempted. Strict auditing resumes on expiry.
    lines = requirements.splitlines()
    if today < EXPIRY and lines.count("Pillow==13.0.0") == 1:
        args += ["--ignore-vuln", CVE]
    return args


def main() -> int:
    args = audit_args((ROOT / "requirements.txt").read_text(encoding="utf-8"),
                      datetime.now(timezone.utc).date())
    if "--ignore-vuln" in args:
        print(f"::warning::Temporary owner-authorized exception {CVE} for Pillow 13.0.0 "
              f"(#265), expires {EXPIRY.isoformat()} UTC; not a security clearance.", flush=True)
    return subprocess.run(args, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
