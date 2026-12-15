"""Read bounded, sanitized host backup observations; never access backup archives."""
import json
import os
import stat
import time

STATUS_PATH = "/run/guildwatch-backup-status/status.json"
MAX_BYTES = 4096
MAX_AGE = 20 * 60  # monitor cadence plus five minutes
INTERVAL = 6 * 3600
ERRORS = frozenset({
    "", "no_successful_backup", "last_attempt_failed", "invalid_backup_clock",
    "backup_attempt_overdue", "backup_stale", "archive_integrity_failed",
    "archive_missing", "archive_empty", "archive_changed", "file_not_private",
    "invalid_state", "directory_must_be_absolute", "directory_must_not_be_symlink",
    "directory_not_private", "status_unavailable",
})
KEYS = frozenset({"schema", "checked_at", "last_success_at", "last_started_at",
                  "archive_bytes", "next_scheduled_at", "attempt", "integrity", "error"})


def unavailable(reason="not_configured"):
    return dict(checked_at=0, last_success_at=0, last_started_at=0, archive_bytes=0,
                next_scheduled_at=0, attempt="unknown", integrity="unknown", error=reason)


def read_backup_status(now=None):
    now = int(time.time()) if now is None else now
    try:
        fd = os.open(STATUS_PATH, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or info.st_size > MAX_BYTES:
                return unavailable("invalid_status")
            raw = file.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return unavailable("invalid_status")
            data = json.loads(raw)
    except FileNotFoundError:
        return unavailable()
    except (OSError, ValueError, RecursionError):
        return unavailable("invalid_status")
    if not isinstance(data, dict) or set(data) != KEYS:
        return unavailable("invalid_status")
    if (type(data["schema"]) is not int or data["schema"] != 1
            or any(type(data[key]) is not int for key in
                   ("checked_at", "last_success_at", "last_started_at", "archive_bytes", "next_scheduled_at"))
            or not 0 < data["checked_at"] <= now + 60
            or not 0 <= data["last_started_at"] <= data["last_success_at"] <= data["checked_at"]
            or not 0 <= data["archive_bytes"] <= 2**63-1
            or bool(data["archive_bytes"]) != bool(data["last_success_at"])
            or bool(data["last_started_at"]) != bool(data["last_success_at"])
            or not (data["next_scheduled_at"] == 0 or data["checked_at"] < data["next_scheduled_at"] <= data["checked_at"] + INTERVAL)
            or not isinstance(data["attempt"], str) or data["attempt"] not in ("ok", "running", "failed", "unknown")
            or not isinstance(data["integrity"], str) or data["integrity"] not in ("verified", "failed", "unknown")
            or not isinstance(data["error"], str) or data["error"] not in ERRORS
            or (not data["error"] and (data["integrity"] != "verified" or not data["last_success_at"] or data["attempt"] not in ("ok", "running")))
            or (data["integrity"] == "verified" and data["error"])):
        return unavailable("invalid_status")
    data.pop("schema")
    if now - data["checked_at"] > MAX_AGE:
        data.update(error="monitor_stale", integrity="unknown", attempt="unknown", next_scheduled_at=0)
    elif data["next_scheduled_at"] <= now:
        data["next_scheduled_at"] = 0  # Never present a past time as the next execution.
    return data


def format_archive_size(size):
    if not size:
        return "–"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"):
        if size < 1024 or unit == "EiB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{size} B"
        size /= 1024
