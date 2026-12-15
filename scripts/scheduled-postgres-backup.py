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


class BackupError(Exception):
    pass


def private_directory(path):
    path = Path(path)
    if not path.is_absolute():
        raise BackupError("directory_must_be_absolute")
    # Reject symlink aliases, including parent components.
    if path.resolve() != path:
        raise BackupError("directory_must_not_be_symlink")
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise BackupError("directory_not_private")
    return path


@contextlib.contextmanager
def private_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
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
        and type(value.get("started")) is int and type(value.get("finished")) is int
        and 0 < value["started"] <= value["finished"]
        and type(value.get("bytes")) is int and value["bytes"] > 0
        and isinstance(value.get("sha256"), str) and re.fullmatch(r"[a-f0-9]{64}", value["sha256"])
    )


def read_state(directory):
    try:
        with private_file(directory / STATE) as (file, info):
            if info.st_size > 8192:
                raise BackupError("invalid_state")
            data = json.load(file)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as exc:
        raise BackupError("invalid_state") from exc
    if (
        not isinstance(data, dict) or data.get("schema") != 1
        or data.get("status") not in ("ok", "running", "failed")
        or type(data.get("attempt_started")) is not int or data["attempt_started"] <= 0
        or ("last_success" not in data)
        or (data["last_success"] is not None and not valid_success(data["last_success"]))
        or (data["status"] == "ok" and data["last_success"] is None)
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
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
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
    checkout = Path(checkout).resolve(strict=True)
    if not checkout.is_dir() or directory == checkout or checkout in directory.parents:
        raise BackupError("backup_directory_inside_checkout")
    helper = checkout / "scripts" / "backup-postgres.sh"
    if not helper.is_file():
        raise BackupError("backup_helper_missing")
    with lock(directory):
        previous = read_state(directory)
        started = int(time.time())
        data = {"schema": 1, "status": "running", "attempt_started": started,
                "last_success": previous["last_success"] if previous else None}
        write_state(directory, data)
        stage = "dump"
        try:
            # The existing helper validates the pg_restore stream before publishing.
            # Do not log stdout (private path) or stderr (potential database data).
            result = subprocess.run(
                ["bash", str(helper), str(directory)], cwd=checkout,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, timeout=TIMEOUT, check=True,
            )
            stage = "verify_archive"
            archive = Path(result.stdout.strip())
            if (archive.parent != directory or not ARCHIVE.fullmatch(archive.name)
                    or archive.name == (data["last_success"] or {}).get("archive")):
                raise BackupError("unexpected_archive")
            size, digest = fingerprint(archive)
            with private_file(archive) as (file, info):
                if info.st_nlink != 1 or info.st_mtime < started - 1:
                    raise BackupError("archive_not_new")
                os.fsync(file.fileno())
            finished = int(time.time())
            if finished < started:
                raise BackupError("clock_moved_backwards")
            data["last_success"] = {"archive": archive.name, "started": started,
                                    "finished": finished, "bytes": size, "sha256": digest}
            # Persist the new valid backup before deleting any old files.
            write_state(directory, data)
            stage = "retention"
            removed = prune(directory, archive.name, finished)
            data["status"] = "ok"
            write_state(directory, data)
            return {"status": "ok", "backup_bytes": size,
                    "duration_seconds": finished - started, "expired_removed": removed}
        except (OSError, ValueError, BackupError, subprocess.SubprocessError) as exc:
            data["status"] = "failed"
            data["failure_stage"] = stage
            write_state(directory, data)
            raise BackupError(stage + "_failed") from exc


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
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise BackupError("unsafe_status_directory")
    # Dedicated metadata directory only. Never expose an existing collection of files.
    for entry in path.iterdir():
        if entry.name != PUBLIC_STATE and not entry.name.startswith(".status-"):
            raise BackupError("status_directory_not_dedicated")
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
    # Construct an explicit projection. Never serialize private state or exception text.
    payload = {
        "schema": 1, "checked_at": now,
        "last_success_at": success.get("finished", 0),
        "last_started_at": success.get("started", 0),
        "archive_bytes": success.get("bytes", 0),
        "next_scheduled_at": next_regular(now),
        "attempt": (data or {}).get("status", "unknown"),
        "integrity": integrity, "error": reason,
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
    try:
        destination = os.environ.get("GUILDWATCH_BACKUP_STATUS_DIRECTORY")
        if args.action == "check" and destination:
            result = check_and_publish(args.directory, destination)
        else:
            directory = private_directory(args.directory)
            result = backup(directory, args.checkout) if args.action == "run" else monitor(directory)
    except (BackupError, OSError, ValueError, RuntimeError) as exc:
        # Only known constant error codes or exception classes; never raw paths or SQL.
        reason = str(exc) if isinstance(exc, BackupError) else type(exc).__name__
        print(json.dumps({"status": "failed", "reason": reason}), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
