"""Read-only, allowlisted Docker event feed for an explicitly opted-in QA host.

Run this module on the isolated Docker host, never through an HTTP request.
Raw log contents, paths, request targets, exception messages and environment
values are never serialized. The browser independently validates every field.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

SERVICES = ("guildwatch", "worker", "postgres", "discord-bot")
EVENTS = frozenset(("error", "warning", "info", "traceback", "database-ready",
                    "database-error", "worker-job-failed", "worker-lease-error",
                    "web-start", "web-stop", "http-client-error", "http-server-error"))
STATUSES = ("collected", "unavailable")
MAX_EVENTS = 100
MAX_LINES = 200
MAX_BYTES = 128 * 1024
MAX_AGE = 90
SNAPSHOT = Path("/run/guildwatch-qa-logs/snapshot.json")
ROOT = Path(__file__).resolve().parent
PORTAL_CHECK = (
    "import os,qa_login; "
    "raise SystemExit(0 if qa_login.configured_origin() and "
    "os.environ.get('GUILDWATCH_QA_LOGS_ENABLED')=='1' else 1)"
)


def event_type(message):
    """Classify without releasing any caller-controlled message text."""
    lower = message.lower()
    if "traceback (most recent call last)" in lower:
        return "traceback"
    if "database system is ready to accept connections" in lower:
        return "database-ready"
    if re.search(r"\b(?:fatal|panic|error):", lower) and (
            "postgres" in lower or "database" in lower or "sqlstate" in lower):
        return "database-error"
    if "guildwatch.worker:" in lower:
        if "lease" in lower and ("failed" in lower or "expired" in lower):
            return "worker-lease-error"
        if "job " in lower and " failed" in lower:
            return "worker-job-failed"
    if "booting worker" in lower or "starting gunicorn" in lower:
        return "web-start"
    if "worker exiting" in lower or "shutting down: master" in lower:
        return "web-stop"
    match = re.search(r'"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) [^"\r\n]* HTTP/[0-9.]+" ([45][0-9]{2})(?:\s|$)', message)
    if match:
        return "http-client-error" if match[1][0] == "4" else "http-server-error"
    if re.search(r"\b(?:error|fatal|critical|panic)\b", lower):
        return "error"
    if re.search(r"\b(?:warning|warn)\b", lower):
        return "warning"
    if re.search(r"\b(?:info|notice|log)\b", lower):
        return "info"
    return None


def classify_output(output, now):
    events = []
    lines = output[-MAX_BYTES:].decode("utf-8", "replace").splitlines()[-MAX_LINES:]
    for line in lines:
        stamp, sep, body = line.partition(" ")
        if not sep or len(stamp) > 40 or not stamp.endswith("Z"):
            continue
        try:
            when = int(datetime.fromisoformat(stamp[:-1] + "+00:00").timestamp())
        except (ValueError, OverflowError, OSError):
            continue
        if not now - 900 <= when <= now + 5:
            continue
        event = event_type(body[:8192])
        if event:
            events.append({"at": when, "event": event})
    return {"status": "collected", "lines": len(lines), "events": events[-MAX_EVENTS:]}


def valid_snapshot(data, now):
    """Fail closed on unknown keys, types, timestamps, categories or limits."""
    if not isinstance(data, dict) or set(data) != {"version", "generated", "services"}:
        return False
    if type(data["version"]) is not int or data["version"] != 1:
        return False
    generated = data["generated"]
    if type(generated) is not int or not now - MAX_AGE <= generated <= now + 5:
        return False
    services = data["services"]
    if not isinstance(services, dict) or set(services) != set(SERVICES):
        return False
    for value in services.values():
        if not isinstance(value, dict) or set(value) != {"status", "lines", "events"}:
            return False
        if value["status"] not in STATUSES or type(value["lines"]) is not int or not 0 <= value["lines"] <= MAX_LINES:
            return False
        rows = value["events"]
        if not isinstance(rows, list) or len(rows) > min(MAX_EVENTS, value["lines"]):
            return False
        if value["status"] == "unavailable" and (rows or value["lines"]):
            return False
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"at", "event"}:
                return False
            if type(row["at"]) is not int or not generated - 900 <= row["at"] <= generated + 5:
                return False
            if not isinstance(row["event"], str) or row["event"] not in EVENTS:
                return False
    return True


def read_snapshot(path=SNAPSHOT, now=None):
    """Read only a bounded regular file; never follow a snapshot symlink."""
    now = int(time.time()) if now is None else now
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                return None
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        data = json.loads(raw)
        return data if valid_snapshot(data, now) else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def compose(*args):
    return ["docker", "compose", "-f", "compose.yaml", "-f", "compose.qa-logs.yaml", *args]


def collect():
    """Only the fixed Compose project and fixed service names, no browser input."""
    # Check the *running* web container, not just a local .env file.
    try:
        gate = subprocess.run(compose("exec", "-T", "guildwatch", "python", "-c", PORTAL_CHECK),
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if gate.returncode:
        return None
    now = int(time.time())
    services = {}
    for service in SERVICES:
        try:
            result = subprocess.run(compose("logs", "--no-color", "--no-log-prefix", "--timestamps",
                                            "--tail", str(MAX_LINES), "--since", "15m", service),
                                    cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
            if result.returncode == 0:
                services[service] = classify_output(result.stdout, now)
                continue
        except (OSError, subprocess.TimeoutExpired):
            pass
        services[service] = {"status": "unavailable", "lines": 0, "events": []}
    return {"version": 1, "generated": now, "services": services}


def main():
    parser = argparse.ArgumentParser(description="Publish bounded diagnostic events from an isolated QA Docker project.")
    parser.add_argument("--confirm-isolated-test", action="store_true", required=True)
    parser.add_argument("--watch", action="store_true", help="Refresh every 20 seconds until stopped.")
    args = parser.parse_args()
    directory = ROOT / ".qa-logs"
    directory.mkdir(mode=0o755, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise SystemExit("Unsafe QA snapshot directory.")
    target = directory / "snapshot.json"
    try:
        while True:
            data = collect()
            if data is None or not valid_snapshot(data, int(time.time())):
                target.unlink(missing_ok=True)
                raise SystemExit("QA feed unavailable: running test container or collection rejected.")
            fd, name = tempfile.mkstemp(prefix=".snapshot-", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(data, stream, separators=(",", ":"))
                    os.fchmod(stream.fileno(), 0o644)
                os.replace(name, target)
            finally:
                Path(name).unlink(missing_ok=True)
            print("QA diagnostic snapshot published.", flush=True)
            if not args.watch:
                break
            time.sleep(20)
    except KeyboardInterrupt:
        target.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
