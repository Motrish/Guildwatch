#!/usr/bin/env python3
"""Host-only isolated weekly PostgreSQL restore rehearsal and monitor."""
import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

backup = load("scheduled_backup", HERE / "scheduled-postgres-backup.py")
common = load("recovery_status", HERE / "recovery_status.py" if (HERE / "recovery_status.py").is_file() else HERE.parent / "recovery_status.py")
STATE = "recovery-status.json"
LOCK = ".scheduled-recovery.lock"
PUBLIC = "recovery.json"
MARKER = ".recovery-container.json"
CONTAINER = re.compile(r"guildwatch-recovery-[a-f0-9]{32}")
# Sunday 03:00 UTC, between regular six-hour backup windows.
OFFSET = 3*86400 + 3*3600
REPORT = re.compile(r"PASS: isolated PostgreSQL database restore utc=[0-9T:Z-]+ archive_bytes=([0-9]+) tables_read=([0-9]+) restore_ms=[0-9]+ database_recovery_ms=[0-9]+")


class RecoveryError(Exception):
    pass


@contextlib.contextmanager
def lock(directory):
    fd = os.open(directory / LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise RecoveryError("unsafe_recovery_lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RecoveryError("recovery_already_running") from exc
        yield
    finally:
        os.close(fd)


def read_state(directory, now):
    try:
        with backup.private_file(directory / STATE) as (f, info):
            if info.st_nlink != 1 or info.st_size > common.MAX_BYTES:
                raise RecoveryError("invalid_recovery_state")
            raw = f.read(common.MAX_BYTES+1)
        if len(raw) > common.MAX_BYTES:
            raise RecoveryError("invalid_recovery_state")
        data = json.loads(raw, object_pairs_hook=backup.unique_object)
    except FileNotFoundError:
        return None
    if not common.valid_state(data, now):
        raise RecoveryError("invalid_recovery_state")
    return data


def write_json(directory, name, data, mode):
    raw = (json.dumps(data, sort_keys=True) + "\n").encode()
    if len(raw) > common.MAX_BYTES:
        raise RecoveryError("recovery_metadata_too_large")
    fd, temp = tempfile.mkstemp(prefix=".recovery-" if mode == 0o644 else ".private-recovery-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        os.replace(temp, directory / name)
        backup.sync_directory(directory)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def record(data, row, now):
    if not common.valid_row(row, now):
        raise RecoveryError("invalid_recovery_record")
    data["history"].append(row)
    data["history"] = [r for r in data["history"] if r["started"] >= now-common.WINDOW]
    if len(data["history"]) > common.LIMIT:
        data["since"] = max(data["since"], data["history"][-common.LIMIT-1]["started"]+1)
        data["history"] = data["history"][-common.LIMIT:]
    data["last"] = row
    data["running"] = 0


@contextlib.contextmanager
def archive_snapshot(directory):
    # Open a private archive while retention holds the same lock. Keep the
    # descriptor, not a path or hardlink, after releasing the backup lock.
    # A subsequent unlink cannot invalidate this exact snapshot.
    with contextlib.ExitStack() as stack:
        with backup.lock(directory):
            state = backup.read_state(directory)
            if not state or not state["last_success"]:
                raise RecoveryError("no_backup")
            success = state["last_success"]
            file, info = stack.enter_context(backup.private_file(directory / success["archive"]))
            if info.st_nlink != 1:
                raise RecoveryError("archive_invalid")
        yield file, info, success


def cleanup_container(name):
    if not CONTAINER.fullmatch(name):
        raise RecoveryError("cleanup_failed")
    # Only the cryptographically random container name of this invocation.
    # Never enumerate/remove unrelated or previous recovery containers.
    r = subprocess.run(["docker", "container", "inspect", "--format",
                        '{{.Id}} {{index .Config.Labels "org.guildwatch.recovery"}}', name],
                       capture_output=True, text=True, timeout=30)
    if r.returncode:
        # Distinguish an absent container from an unavailable Docker daemon.
        if "No such" in r.stderr:
            return
        raise RecoveryError("cleanup_failed")
    fields = r.stdout.split()
    if len(fields) != 2 or not re.fullmatch(r"[a-f0-9]{64}", fields[0]) or fields[1] != "disposable":
        raise RecoveryError("cleanup_failed")
    if subprocess.run(["docker", "rm", "-fv", fields[0]], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, timeout=30).returncode:
        raise RecoveryError("cleanup_failed")


def cleanup_pending(directory):
    try:
        with backup.private_file(directory / MARKER) as (f, info):
            if info.st_nlink != 1 or info.st_size > 512:
                raise RecoveryError("cleanup_failed")
            raw = f.read(513)
        data = json.loads(raw, object_pairs_hook=backup.unique_object)
        if (len(raw) > 512 or not isinstance(data, dict) or set(data) != {"name"}
                or not isinstance(data["name"], str) or not CONTAINER.fullmatch(data["name"])):
            raise RecoveryError("cleanup_failed")
    except FileNotFoundError:
        return
    except (backup.BackupError, OSError, ValueError, RecursionError) as exc:
        raise RecoveryError("cleanup_failed") from exc
    try:
        cleanup_container(data["name"])
        (directory / MARKER).unlink()
        backup.sync_directory(directory)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RecoveryError("cleanup_failed") from exc


def rehearse(directory, helper, file, size):
    name = "guildwatch-recovery-" + secrets.token_hex(16)
    # Persist the exact disposable name before Docker creation. After an
    # uncatchable stop, the next admitted run can clean up just this container.
    write_json(directory, MARKER, {"name": name}, 0o600)
    env = dict(os.environ, GUILDWATCH_RECOVERY_CONTAINER=name)
    # The helper and its subprocesses inherit only this opened archive FD.
    proc = subprocess.Popen(["bash", str(helper), f"/proc/self/fd/{file.fileno()}"],
                            env=env, pass_fds=(file.fileno(),), start_new_session=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    def terminate():
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate(timeout=10)
    try:
        try:
            output, _ = proc.communicate(timeout=common.TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            terminate()
            raise RecoveryError("restore_timeout") from exc
        except BaseException:
            terminate()
            raise
        match = REPORT.fullmatch(output.splitlines()[0]) if output.splitlines() else None
        if proc.returncode or match is None or int(match[1]) != size or not 1 <= int(match[2]) <= 1000000:
            raise RecoveryError("restore_failed")
        return int(match[2])
    finally:
        cleanup_pending(directory)


def run(directory, helper):
    with lock(directory):
        now = int(time.time())
        data = read_state(directory, now) or dict(schema=1, since=now, running=0, last=None, history=[])
        if data["running"]:
            record(data, dict(started=data["running"], finished=0, duration_ms=None,
                              archive_bytes=0, backup_at=0, tables=0, status="interrupted", error="interrupted"), now)
        data["running"] = now
        write_json(directory, STATE, data, 0o600)
        start = time.monotonic_ns()
        row = dict(started=now, finished=now, duration_ms=0, archive_bytes=0, backup_at=0,
                   tables=0, status="failed", error="backup_unavailable")
        try:
            row["error"] = "cleanup_failed"
            cleanup_pending(directory)
            row["error"] = "backup_unavailable"
            with archive_snapshot(directory) as (file, info, success):
                row["error"] = "archive_invalid"
                # This scheduled job attests the recent backup, not merely
                # that an arbitrarily old surviving dump can be opened.
                if (not 0 < success["started"] <= success["finished"] <= now
                        or now-success["started"] > backup.MAX_AGE):
                    raise RecoveryError("archive_invalid")
                digest = hashlib.file_digest(file, "sha256").hexdigest()
                after = os.fstat(file.fileno())
                if (info.st_size != success["bytes"] or digest != success["sha256"]
                        or (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
                    raise RecoveryError("archive_invalid")
                file.seek(0)
                row.update(archive_bytes=info.st_size, backup_at=success["started"], error="restore_failed")
                tables = rehearse(directory, helper, file, info.st_size)
                final = os.fstat(file.fileno())
                if (info.st_size, info.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
                    raise RecoveryError("archive_invalid")
                row.update(tables=tables, status="ok", error="")
        except (RecoveryError, backup.BackupError, OSError, ValueError, subprocess.SubprocessError) as exc:
            if isinstance(exc, RecoveryError) and str(exc) in common.ERRORS:
                row["error"] = str(exc)
        row["finished"] = max(now, int(time.time()))
        row["duration_ms"] = (time.monotonic_ns()-start)//1000000
        record(data, row, row["finished"])
        write_json(directory, STATE, data, 0o600)
        if row["status"] != "ok":
            raise RecoveryError(row["error"])
        return row


def timer_active():
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", "guildwatch-recovery.timer"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check(directory, destination=None, require_timer=True, preparing=False):
    now = int(time.time())
    active = timer_active() if require_timer or preparing else True
    state = None
    invalid = False
    try:
        state = read_state(directory, now)
        if state and state["running"] and not backup.operation_running(directory, LOCK):
            # Classify a dead runner immediately, without changing history or
            # racing a live writer. The next admitted run persists interruption.
            state = read_state(directory, now)
            if state and state["running"] and not backup.operation_running(directory, LOCK):
                record(state, dict(started=state["running"], finished=0, duration_ms=None,
                                   archive_bytes=0, backup_at=0, tables=0, status="interrupted", error="interrupted"), now)
    except (RecoveryError, backup.BackupError, OSError, ValueError, RecursionError):
        invalid = True
        state = None
    status = "invalid" if invalid else common.health(state, now, active)
    if destination:
        destination = backup.public_directory(destination, directory)
        # Reconstruct the allowlisted state. No archive names, digests or paths.
        if state:
            state["history"] = [r for r in state["history"] if r["started"] >= now-common.WINDOW]
        next_at = ((now-OFFSET)//common.INTERVAL+1)*common.INTERVAL+OFFSET if active else 0
        write_json(destination, PUBLIC, dict(schema=1, checked_at=now, next_at=next_at,
                                           active=active, state=state, invalid=invalid), 0o644)
    if not require_timer and not preparing and status != "ok":
        raise RecoveryError(status)
    if status not in ("ok", "running") and not (preparing and status == "timer_inactive" and common.health(state, now, True) == "ok" and not invalid):
        raise RecoveryError(status)
    return {"status": status}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "check", "local-check", "prepare-status"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--status-directory", type=Path)
    args = parser.parse_args()
    if (args.action == "prepare-status") != (args.status_directory is not None):
        parser.error("--status-directory required only for prepare-status")
    os.umask(0o077)
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        directory = backup.private_directory(args.directory)
        if args.action == "run":
            # The runner can also remove its own abandoned container; check
            # locality before any cleanup, not only inside the shell helper.
            if (os.environ.get("DOCKER_HOST") or os.environ.get("DOCKER_CONTEXT","default") not in ("","default")
                    or subprocess.run(["docker","context","show"],capture_output=True,timeout=10,check=True).stdout.strip()!=b"default"):
                raise RecoveryError("backup_unavailable")
        destination = os.environ.get("GUILDWATCH_BACKUP_STATUS_DIRECTORY")
        result = (run(directory, HERE / "rehearse-postgres-restore.sh") if args.action == "run"
                  else check(directory, args.status_directory if args.action == "prepare-status" else destination if args.action == "check" else None,
                             require_timer=args.action == "check", preparing=args.action == "prepare-status"))
        print(json.dumps(result, sort_keys=True))
    except KeyboardInterrupt:
        print('{"status":"failed","reason":"interrupted"}', file=sys.stderr)
        return 130
    except (RecoveryError, backup.BackupError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"failed", "reason":str(exc) if isinstance(exc, (RecoveryError, backup.BackupError)) else type(exc).__name__}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
