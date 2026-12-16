"""Strict sanitized host observations for optional external backup services."""
import json
import os
import stat
import time

PATH = "/run/guildwatch-backup-status/external.json"
MAX_BYTES = 8192
MAX_AGE = 20 * 60
OFFSITE = frozenset({"disabled", "invalid_config", "not_run", "running", "ok", "failed", "stale", "overdue", "timer_inactive", "invalid"})
ALERTS = frozenset({"disabled", "invalid_config", "ready", "ok", "failed", "invalid"})
ERRORS = frozenset({"", "no_backup", "backup_unavailable", "archive_invalid", "restic_failed", "verify_failed", "interrupted", "config_invalid", "state_invalid", "timeout"})
KEYS = {"schema", "checked_at", "offsite", "offsite_error", "attempt_at", "verified_at",
        "backup_at", "archive_bytes", "duration_ms", "alerts", "alert_at", "pending"}


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def blank():
    return dict(schema=1, checked_at=0, offsite="disabled", offsite_error="",
                attempt_at=0, verified_at=0, backup_at=0, archive_bytes=0,
                duration_ms=0, alerts="disabled", alert_at=0, pending=0)


def valid(data, now):
    return (isinstance(data, dict) and set(data) == KEYS
            and type(data["schema"]) is int and data["schema"] == 1
            and integer(data["checked_at"], 1, now+60)
            and all(isinstance(data[k], str) for k in ("offsite", "alerts", "offsite_error"))
            and data["offsite"] in OFFSITE and data["alerts"] in ALERTS and data["offsite_error"] in ERRORS
            and all(integer(data[k], 0, data["checked_at"]) for k in ("attempt_at","verified_at","backup_at","alert_at"))
            and integer(data["archive_bytes"], 0, 2**63-1)
            and integer(data["duration_ms"], 0, 86400000)
            and integer(data["pending"], 0, 4)
            and data["backup_at"] <= data["verified_at"]
            and bool(data["archive_bytes"]) == bool(data["verified_at"]) == bool(data["backup_at"])
            and (data["offsite"] != "ok" or (data["verified_at"] and not data["offsite_error"]))
            and (data["alerts"] != "ok" or data["alert_at"] > 0))


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate observation key")
        result[key] = value
    return result


def read_external_status(now=None):
    now = int(time.time()) if now is None else now
    result = blank()
    result["observation"] = "not_configured"
    try:
        fd = os.open(PATH, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > MAX_BYTES:
                raise ValueError
            raw = file.read(MAX_BYTES+1)
        if len(raw) > MAX_BYTES:
            raise ValueError
        data = json.loads(raw, object_pairs_hook=unique_object)
        if not valid(data, now):
            raise ValueError
    except FileNotFoundError:
        return result
    except (OSError, ValueError, RecursionError):
        result["observation"] = "invalid"
        return result
    data["observation"] = "stale" if now-data["checked_at"] > MAX_AGE else "current"
    if data["observation"] == "stale":
        # Historical values remain visible, never claim current health.
        data["offsite"] = "invalid"
        data["alerts"] = "invalid"
    return data
