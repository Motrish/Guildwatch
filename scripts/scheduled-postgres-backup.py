#!/usr/bin/env python3
"""Host-only scheduled PostgreSQL backups; no web or database credentials."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import signal
import subprocess
import sys
import tempfile
import time

RETENTION = 30 * 24 * 3600
MAX_AGE = 7 * 3600  # six-hour schedule plus one-hour execution grace
TIMEOUT = 1800
ARCHIVE = re.compile(r"guildwatch-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]{8}\.dump")
STATE = "backup-status.json"
LOCK = ".scheduled-backup.lock"
HISTORY_LIMIT = 256
STATE_MAX_BYTES = 128 * 1024
HISTORY_ERRORS = frozenset({"", "dump", "verify_archive", "retention", "interrupted"})
HISTORY_KEYS = frozenset({"started", "finished", "duration_ms", "bytes", "status", "error"})


class BackupError(Exception):
    pass


def trusted_ancestors(path):
    # A writable non-sticky ancestor permits replacing a private directory
    # after validation. The ordinary root-owned sticky /tmp is safe for an
    # owned child; other writable or foreign-owned ancestors are rejected.
    for parent in path.parents:
        info = parent.lstat()
        sticky_root = (info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX))
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or (info.st_mode & 0o022 and not sticky_root)):
            raise BackupError("directory_not_private")


def private_directory(path):
    path = Path(path)
    if not path.is_absolute():
        raise BackupError("directory_must_be_absolute")
    # Reject symlink aliases, including parent components.
    if path.resolve() != path:
        raise BackupError("directory_must_not_be_symlink")
    trusted_ancestors(path)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise BackupError("directory_not_private")
    return path


@contextlib.contextmanager
def private_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise BackupError("file_not_private")
        yield file, info


def fingerprint(path):
    with private_file(path) as (file, info):
        if not info.st_size:
            raise BackupError("archive_empty")
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        after = os.fstat(file.fileno())
        if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise BackupError("archive_changed")
        return info.st_size, digest


def valid_success(value):
    return (
        isinstance(value, dict)
        and isinstance(value.get("archive"), str) and ARCHIVE.fullmatch(value["archive"])
        and set(value) == {"archive", "started", "finished", "bytes", "sha256"}
        and type(value.get("started")) is int and type(value.get("finished")) is int
        and 0 < value["started"] <= value["finished"] <= 253402300799
        and type(value.get("bytes")) is int and 0 < value["bytes"] <= 2**63-1
        and isinstance(value.get("sha256"), str) and re.fullmatch(r"[a-f0-9]{64}", value["sha256"])
    )


def valid_history_row(row):
    if not isinstance(row, dict) or set(row) != HISTORY_KEYS:
        return False
    if (any(type(row[k]) is not int for k in ("started", "finished", "bytes"))
            or not 0 < row["started"] <= 253402300799
            or not 0 <= row["bytes"] <= 2**63-1
            or not isinstance(row["status"], str) or not isinstance(row["error"], str)
            or row["error"] not in HISTORY_ERRORS):
        return False
    if row["status"] == "interrupted":
        return row["finished"] == 0 and row["duration_ms"] is None and row["error"] == "interrupted"
    if (not row["started"] <= row["finished"] <= 253402300799
            or type(row["duration_ms"]) is not int or not 0 <= row["duration_ms"] <= RETENTION * 1000):
        return False
    if row["status"] == "ok":
        return row["bytes"] > 0 and row["error"] == ""
    return row["status"] == "failed" and row["error"] in ("dump", "verify_archive", "retention")


def valid_history(data):
    # Old private metadata has no history. Do not invent past observations.
    if "history" not in data and "history_since" not in data:
        return True
    rows = data.get("history")
    since = data.get("history_since")
    return (type(since) is int and 0 < since <= 253402300799
            and isinstance(rows, list) and len(rows) <= HISTORY_LIMIT
            and all(valid_history_row(row) for row in rows)
            and all(a["started"] <= b["started"] for a, b in zip(rows, rows[1:])))


def trim_history(data, now):
    rows = [row for row in data["history"] if row["started"] >= now - RETENTION]
    if len(rows) > HISTORY_LIMIT:
        # Mark the coverage gap instead of presenting truncated counts as complete.
        data["history_since"] = max(data["history_since"], rows[-HISTORY_LIMIT-1]["started"] + 1)
        rows = rows[-HISTORY_LIMIT:]
    data["history"] = rows


def record_attempt(data, started, finished, duration_ms, size, status, error, now):
    row = dict(started=started, finished=finished, duration_ms=duration_ms,
               bytes=size, status=status, error=error)
    if not valid_history_row(row):
        raise BackupError("invalid_history")
    data["history"].append(row)
    trim_history(data, now)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate state key")
        result[key] = value
    return result


def read_state(directory):
    try:
        with private_file(directory / STATE) as (file, info):
            if info.st_size > STATE_MAX_BYTES:
                raise BackupError("invalid_state")
            raw = file.read(STATE_MAX_BYTES + 1)
            if len(raw) > STATE_MAX_BYTES:
                raise BackupError("invalid_state")
            data = json.loads(raw, object_pairs_hook=unique_object)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise BackupError("invalid_state") from exc
    if (
        not isinstance(data, dict) or type(data.get("schema")) is not int or data.get("schema") != 1
        or data.get("status") not in ("ok", "running", "failed")
        or type(data.get("attempt_started")) is not int or data["attempt_started"] <= 0
        or ("last_success" not in data)
        or (data["last_success"] is not None and not valid_success(data["last_success"]))
        or (data["status"] == "ok" and data["last_success"] is None)
        or not valid_history(data)
    ):
        raise BackupError("invalid_state")
    return data


def write_state(directory, data):
    fd, temp = tempfile.mkstemp(prefix=".backup-status-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, directory / STATE)
        sync_directory(directory)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def lock(directory):
    fd = os.open(directory / LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise BackupError("lock_not_private")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupError("backup_already_running") from exc
        yield
    finally:
        os.close(fd)


def prune(directory, keep, now):
    # This directory is reserved for scheduled dumps. Never traverse subdirectories,
    # touch unrelated files, symlinks, hardlinks or the newly verified archive.
    count = 0
    for path in directory.iterdir():
        if path.name == keep or not ARCHIVE.fullmatch(path.name):
            continue
        info = path.lstat()
        if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_uid == os.geteuid() and not info.st_mode & 0o077
                and info.st_mtime < now - RETENTION):
            path.unlink()
            count += 1
    sync_directory(directory)
    return count


def backup(directory, checkout):
    checkout = Path(checkout)
    if not checkout.is_absolute() or checkout.resolve(strict=True) != checkout:
        raise BackupError("untrusted_checkout")
    trusted_ancestors(checkout)
    checkout_info = checkout.stat()
    if checkout_info.st_uid != os.geteuid() or checkout_info.st_mode & 0o022:
        raise BackupError("untrusted_checkout")
    if not checkout.is_dir() or directory == checkout or checkout in directory.parents:
        raise BackupError("backup_directory_inside_checkout")
    helper = checkout / "scripts" / "backup-postgres.sh"
    if not helper.is_file():
        raise BackupError("backup_helper_missing")
    trusted_ancestors(helper)
    info = helper.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or info.st_mode & 0o022):
        raise BackupError("untrusted_backup_helper")
    with lock(directory):
        previous = read_state(directory)
        started = int(time.time())
        monotonic_started = time.monotonic_ns()
        old = previous or {}
        if (old.get("attempt_started", 0) > started or old.get("history_since", 0) > started + 1
                or any(row["started"] > started or row["finished"] > started
                       for row in old.get("history", []))):
            raise BackupError("invalid_backup_clock")
        data = {"schema": 1, "status": "running", "attempt_started": started,
                "last_success": old.get("last_success"),
                "history_since": old.get("history_since", started),
                "history": list(old.get("history", []))}
        # Only a running attempt already recorded by the history-aware version
        # can be classified as interrupted. Acquiring the lock proves it ended.
        if old.get("status") == "running" and "history" in old:
            prior_started = old["attempt_started"]
            prior_success = old.get("last_success") or {}
            record_attempt(data, prior_started, 0, None,
                           prior_success.get("bytes", 0) if prior_success.get("started") == prior_started else 0,
                           "interrupted", "interrupted", started)
        trim_history(data, started)
        write_state(directory, data)
        stage = "dump"
        size = 0
        def completed(status, error):
            ended = max(started, int(time.time()))
            duration = (time.monotonic_ns() - monotonic_started) // 1_000_000
            record_attempt(data, started, ended, duration, size, status, error, ended)
            data["status"] = status
            if error:
                data["failure_stage"] = error
            write_state(directory, data)
        try:
            # The existing helper validates the pg_restore stream before publishing.
            # Do not log stdout (private path) or stderr (potential database data).
            with subprocess.Popen(
                ["bash", str(helper), str(directory)], cwd=checkout,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, start_new_session=True,
            ) as process:
                try:
                    output, _ = process.communicate(timeout=TIMEOUT)
                except BaseException:
                    # Terminate the entire helper process group, not just
                    # the Bash parent (which may have a live Docker child).
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.communicate()
                    raise
                if process.returncode:
                    raise BackupError("dump_failed")
            stage = "verify_archive"
            archive = Path(output.strip())
            if (archive.parent != directory or not ARCHIVE.fullmatch(archive.name)
                    or archive.name == (data["last_success"] or {}).get("archive")):
                raise BackupError("unexpected_archive")
            verified_size, digest = fingerprint(archive)
            with private_file(archive) as (file, info):
                if info.st_nlink != 1 or info.st_mtime < started - 1:
                    raise BackupError("archive_not_new")
                os.fsync(file.fileno())
            finished = int(time.time())
            if finished < started:
                raise BackupError("clock_moved_backwards")
            size = verified_size
            data["last_success"] = {"archive": archive.name, "started": started,
                                    "finished": finished, "bytes": size, "sha256": digest}
            # Persist the new valid backup before deleting any old files.
            write_state(directory, data)
            stage = "retention"
            removed = prune(directory, archive.name, finished)
        except (OSError, ValueError, BackupError, subprocess.SubprocessError) as exc:
            completed("failed", stage)
            raise BackupError(stage + "_failed") from exc
        # Final state + history are committed together; if this write fails,
        # propagate the storage failure, do not append a second contradictory row.
        completed("ok", "")
        return {"status": "ok", "backup_bytes": size,
                "duration_seconds": finished - started, "expired_removed": removed}


def operation_running(directory, name):
    """Probe the exact operation lock without creating a lock or changing state."""
    try:
        fd = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise BackupError("file_not_private")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(fd)


def monitor(directory, data=...):
    if data is ...:
        data = read_state(directory)
    if data is None or data["last_success"] is None:
        raise BackupError("no_successful_backup")
    if data["status"] == "failed":
        raise BackupError("last_attempt_failed")
    now = int(time.time())
    success = data["last_success"]
    age = now - success["started"]
    if age < 0 or success["finished"] > now or data["attempt_started"] > now:
        raise BackupError("invalid_backup_clock")
    if data["status"] == "running" and now - data["attempt_started"] > TIMEOUT:
        raise BackupError("backup_attempt_overdue")
    if data["status"] == "running" and not operation_running(directory, LOCK):
        # Re-read after probing: a normal completion may have committed between
        # reading metadata and observing an unlocked lock.
        latest = read_state(directory)
        if latest and latest["status"] != "running":
            return monitor(directory, latest)
        raise BackupError("last_attempt_failed")
    if age > MAX_AGE:
        raise BackupError("backup_stale")
    size, digest = fingerprint(directory / success["archive"])
    if size != success["bytes"] or digest != success["sha256"]:
        raise BackupError("archive_integrity_failed")
    return {"status": "ok", "backup_age_seconds": age, "backup_bytes": size,
            "attempt_status": data["status"]}



PUBLIC_STATE = "status.json"
INTERVAL = 6 * 3600
PUBLIC_ERRORS = frozenset({
    "no_successful_backup", "last_attempt_failed", "invalid_backup_clock",
    "backup_attempt_overdue", "backup_stale", "archive_integrity_failed",
    "archive_missing", "archive_empty", "archive_changed", "file_not_private",
    "invalid_state", "directory_must_be_absolute", "directory_must_not_be_symlink",
    "directory_not_private", "status_unavailable",
})


def public_directory(path, private):
    path = Path(path)
    private = Path(private).resolve()
    if (not path.is_absolute() or path.resolve() != path or path == private
            or path in private.parents or private in path.parents):
        raise BackupError("unsafe_status_directory")
    trusted_ancestors(path)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise BackupError("unsafe_status_directory")
    # Dedicated metadata directory only. Never expose an existing collection of files.
    for entry in path.iterdir():
        if entry.name not in (PUBLIC_STATE, "recovery.json", "external.json", "dr.json") and not re.fullmatch(r"\.(?:status|recovery|external)-[A-Za-z0-9_-]{8}", entry.name):
            raise BackupError("status_directory_not_dedicated")
        try:
            file_info = entry.lstat()
        except FileNotFoundError:
            continue  # Concurrent atomic publisher may have renamed its temp file.
        if (not stat.S_ISREG(file_info.st_mode) or file_info.st_uid != os.geteuid()
                or file_info.st_nlink != 1 or file_info.st_mode & 0o022):
            raise BackupError("unsafe_status_directory")
    return path


def next_regular(now):
    # Host-only query. No systemd access from the web application.
    try:
        active = subprocess.run(
            ["systemctl", "is-active", "--quiet", "guildwatch-backup.timer"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        active = False
    return (now // INTERVAL + 1) * INTERVAL if active else 0


def write_public(directory, payload):
    fd, temp = tempfile.mkstemp(prefix=".status-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fchmod(file.fileno(), 0o644)
            os.fsync(file.fileno())
        os.replace(temp, directory / PUBLIC_STATE)
        sync_directory(directory)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def check_and_publish(private, destination):
    destination = public_directory(destination, private)
    data = None
    result = None
    reason = ""
    integrity = "unknown"
    try:
        directory = private_directory(private)
        data = read_state(directory)
        result = monitor(directory, data)
        # A concurrent completion can change the private observation; publish
        # only a single consistent verified snapshot, otherwise retry next poll.
        if read_state(directory) != data:
            data = read_state(directory)
            result = monitor(directory, data)
            if read_state(directory) != data:
                raise BackupError("status_unavailable")
        integrity = "verified"
    except (BackupError, OSError, ValueError, RuntimeError) as exc:
        reason = str(exc) if isinstance(exc, BackupError) else (
            "archive_missing" if isinstance(exc, FileNotFoundError) and data else "status_unavailable"
        )
        if reason not in PUBLIC_ERRORS:
            reason = "status_unavailable"
        if reason in ("archive_missing", "archive_integrity_failed", "archive_empty", "archive_changed", "file_not_private"):
            integrity = "failed"
    now = int(time.time())
    success = (data or {}).get("last_success") or {}
    if success and success["finished"] > now:
        success = {}
    since = (data or {}).get("history_since", 0)
    if since > now + 1:
        since = 0
    # Construct an explicit projection. Never serialize private state or exception text.
    payload = {
        "schema": 2, "checked_at": now,
        "last_success_at": success.get("finished", 0),
        "last_started_at": success.get("started", 0),
        "archive_bytes": success.get("bytes", 0),
        "next_scheduled_at": next_regular(now),
        "attempt": (data or {}).get("status", "unknown"),
        "integrity": integrity, "error": reason,
        "history_since": since,
        "history": [row for row in (data or {}).get("history", [])
                    if since and now - RETENTION <= row["started"] <= now and row["finished"] <= now],
    }
    write_public(destination, payload)
    if reason:
        raise BackupError(reason)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "check"))
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--checkout", type=Path)
    args = parser.parse_args(argv)
    if args.action == "run" and args.checkout is None:
        parser.error("--checkout required for run")
    os.umask(0o077)
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        destination = os.environ.get("GUILDWATCH_BACKUP_STATUS_DIRECTORY")
        if args.action == "check" and destination:
            result = check_and_publish(args.directory, destination)
        else:
            directory = private_directory(args.directory)
            result = backup(directory, args.checkout) if args.action == "run" else monitor(directory)
    except KeyboardInterrupt:
        print('{"status":"failed","reason":"interrupted"}', file=sys.stderr)
        return 130
    except (BackupError, OSError, ValueError, RuntimeError) as exc:
        # Only known constant error codes or exception classes; never raw paths or SQL.
        reason = str(exc) if isinstance(exc, BackupError) else type(exc).__name__
        print(json.dumps({"status": "failed", "reason": reason}), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
