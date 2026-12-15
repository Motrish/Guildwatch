"""Read bounded, sanitized host backup observations; never access backup archives."""
import json
import os
import stat
import time

STATUS_PATH = "/run/guildwatch-backup-status/status.json"
MAX_BYTES = 128 * 1024
HISTORY_LIMIT = 256
HISTORY_WINDOW = 30 * 24 * 3600
HISTORY_ERRORS = frozenset({"", "dump", "verify_archive", "retention", "interrupted"})
HISTORY_KEYS = frozenset({"started", "finished", "duration_ms", "bytes", "status", "error"})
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


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate observation key")
        result[key] = value
    return result


def unavailable(reason="not_configured"):
    return dict(checked_at=0, last_success_at=0, last_started_at=0, archive_bytes=0,
                next_scheduled_at=0, attempt="unknown", integrity="unknown", error=reason,
                history=[], history_since=0)


def valid_history_row(row, checked_at):
    if not isinstance(row, dict) or set(row) != HISTORY_KEYS:
        return False
    if (any(type(row[k]) is not int for k in ("started", "finished", "bytes"))
            or not 0 < row["started"] <= checked_at
            or not 0 <= row["bytes"] <= 2**63-1
            or not isinstance(row["status"], str) or not isinstance(row["error"], str)
            or row["error"] not in HISTORY_ERRORS):
        return False
    if row["status"] == "interrupted":
        return row["finished"] == 0 and row["duration_ms"] is None and row["error"] == "interrupted"
    if (not row["started"] <= row["finished"] <= checked_at
            or type(row["duration_ms"]) is not int or not 0 <= row["duration_ms"] <= HISTORY_WINDOW * 1000):
        return False
    if row["status"] == "ok":
        return row["bytes"] > 0 and row["error"] == ""
    return row["status"] == "failed" and row["error"] in ("dump", "verify_archive", "retention")


def read_backup_status(now=None):
    now = int(time.time()) if now is None else now
    try:
        fd = os.open(STATUS_PATH, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > MAX_BYTES:
                return unavailable("invalid_status")
            raw = file.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return unavailable("invalid_status")
            data = json.loads(raw, object_pairs_hook=unique_object)
    except FileNotFoundError:
        return unavailable()
    except (OSError, ValueError, RecursionError):
        return unavailable("invalid_status")
    if not isinstance(data, dict) or type(data.get("schema")) is not int:
        return unavailable("invalid_status")
    schema = data["schema"]
    if schema not in (1, 2) or set(data) != (KEYS if schema == 1 else KEYS | {"history", "history_since"}):
        return unavailable("invalid_status")
    if (any(type(data[key]) is not int for key in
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
    if schema == 1:
        data.update(history=[], history_since=0)
    else:
        since, rows = data["history_since"], data["history"]
        if (type(since) is not int or not 0 <= since <= data["checked_at"] + 1
                or not isinstance(rows, list) or len(rows) > HISTORY_LIMIT
                or (not since and rows)
                or not all(valid_history_row(row, data["checked_at"]) for row in rows)
                or not all(a["started"] <= b["started"] for a, b in zip(rows, rows[1:]))):
            return unavailable("invalid_status")
        data["history"] = [row for row in rows if now - HISTORY_WINDOW <= row["started"] <= now]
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


def format_duration(ms):
    if ms is None:
        return "–"
    if ms < 1000:
        return f"{ms} ms"
    seconds = ms // 1000
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours} h {minutes:02d} min {seconds:02d} s"
    if minutes:
        return f"{minutes} min {seconds:02d} s"
    return f"{ms / 1000:.1f} s"


def summarize_history(data, now):
    rows = data.get("history", [])
    since = data.get("history_since", 0)
    successes = [r for r in rows if r["status"] == "ok"]
    counts = {key: sum(r["error"] == key for r in rows)
              for key in ("dump", "verify_archive", "retention", "interrupted")}
    failures = len(rows) - len(successes)
    return dict(
        total=len(rows), successes=len(successes), failures=failures,
        rate=f"{100 * len(successes) / len(rows):.1f}%" if rows else "–",
        average_duration=format_duration(sum(r["duration_ms"] for r in successes)//len(successes) if successes else None),
        since=max(since, now-HISTORY_WINDOW) if since else 0,
        partial=bool(since and since > now-HISTORY_WINDOW),
        errors=counts,
        rows=[dict(r, size_label=format_archive_size(r["bytes"]), duration_label=format_duration(r["duration_ms"]))
              for r in reversed(rows)],
    )
