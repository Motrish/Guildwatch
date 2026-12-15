"""Bounded recovery observations, shared by host publisher and web reader."""
import json
import os
import stat
import time

PATH = "/run/guildwatch-backup-status/recovery.json"
WINDOW = 30 * 86400
INTERVAL = 7 * 86400
MAX_AGE = 20 * 60
MAX_RECOVERY_AGE = INTERVAL + 86400
TIMEOUT = 1800
LIMIT = 64
MAX_BYTES = 32768
ERRORS = frozenset({"", "no_backup", "backup_unavailable", "archive_invalid",
                    "restore_failed", "restore_timeout", "cleanup_failed", "interrupted"})
KEYS = {"started", "finished", "duration_ms", "archive_bytes", "backup_at",
        "tables", "status", "error"}


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def valid_row(row, now):
    if not isinstance(row, dict) or set(row) != KEYS:
        return False
    if (not integer(row["started"], 1, now)
            or not integer(row["backup_at"], 0, row["started"])
            or not integer(row["archive_bytes"], 0, 2**63-1)
            or not integer(row["tables"], 0, 1000000)
            or not isinstance(row["error"], str) or row["error"] not in ERRORS
            or not isinstance(row["status"], str)):
        return False
    if row["status"] == "interrupted":
        return row["finished"] == 0 and row["duration_ms"] is None and row["error"] == "interrupted" and row["tables"] == 0
    if not integer(row["finished"], row["started"], now) or not integer(row["duration_ms"], 0, WINDOW*1000):
        return False
    if row["status"] == "ok":
        return row["error"] == "" and row["tables"] > 0 and row["backup_at"] > 0 and row["archive_bytes"] > 0
    return row["status"] == "failed" and row["error"] not in ("", "interrupted") and row["tables"] == 0


def valid_state(data, now):
    return (isinstance(data, dict) and set(data) == {"schema", "since", "running", "last", "history"}
            and type(data["schema"]) is int and data["schema"] == 1
            and integer(data["since"], 1, now+1)
            and integer(data["running"], 0, now)
            and isinstance(data["history"], list) and len(data["history"]) <= LIMIT
            and all(valid_row(r, now) for r in data["history"])
            and all(a["started"] <= b["started"] for a,b in zip(data["history"], data["history"][1:]))
            and (data["last"] is None or valid_row(data["last"], now))
            and (not data["history"] or data["last"] == data["history"][-1])
            and (not data["running"] or data["last"] is None or data["running"] >= data["last"]["started"]))


def health(state, now, active):
    if not active:
        return "timer_inactive"
    if state is None:
        return "not_run"
    if state["running"]:
        return "running" if now-state["running"] <= TIMEOUT+120 else "overdue"
    row = state["last"]
    if row is None:
        return "not_run"
    if row["status"] != "ok":
        return "failed"
    return "stale" if now-row["finished"] > MAX_RECOVERY_AGE else "ok"


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate observation key")
        result[key] = value
    return result


def unavailable(reason="not_configured"):
    return dict(checked_at=0, next_at=0, health=reason, last=None, running=0, since=0, history=[])


def read_recovery_status(now=None):
    now = int(time.time()) if now is None else now
    try:
        fd = os.open(PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > MAX_BYTES:
                return unavailable("invalid")
            raw = f.read(MAX_BYTES+1)
        if len(raw) > MAX_BYTES:
            return unavailable("invalid")
        data = json.loads(raw, object_pairs_hook=unique_object)
    except FileNotFoundError:
        return unavailable()
    except (OSError, ValueError, RecursionError):
        return unavailable("invalid")
    if (not isinstance(data, dict) or set(data) != {"schema", "checked_at", "next_at", "active", "state", "invalid"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or not integer(data["checked_at"], 1, now+60)
            or type(data["active"]) is not bool or type(data["invalid"]) is not bool
            or not integer(data["next_at"], 0, data["checked_at"]+INTERVAL)
            or (data["next_at"] and (not data["active"] or data["next_at"] <= data["checked_at"]))
            or (data["invalid"] and data["state"] is not None)
            or (data["state"] is not None and not valid_state(data["state"], data["checked_at"]))):
        return unavailable("invalid")
    state = data["state"] or {}
    status = "invalid" if data["invalid"] else health(data["state"], data["checked_at"], data["active"])
    if now-data["checked_at"] > MAX_AGE:
        status = "monitor_stale"
    return dict(checked_at=data["checked_at"], next_at=data["next_at"] if status != "monitor_stale" and data["next_at"] > now else 0,
                health=status, last=state.get("last"), running=state.get("running", 0),
                since=state.get("since", 0), history=[r for r in state.get("history", []) if now-WINDOW <= r["started"] <= now])
