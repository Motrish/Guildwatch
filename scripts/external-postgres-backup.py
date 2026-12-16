#!/usr/bin/env python3
"""Optional encrypted offsite archive transfer and host-side ntfy alerts."""
import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def shared(name):
    path = HERE / (name + ".py")
    return load(name, path if path.is_file() else HERE.parent / path.name)


backup = load("scheduled_backup", HERE / "scheduled-postgres-backup.py")
recovery = load("scheduled_recovery", HERE / "scheduled-postgres-recovery.py")
web_backup = shared("backup_status")
web_recovery = shared("recovery_status")
public = shared("external_backup_status")
web_dr = shared("dr_status")
transport = shared("restic_transport")
OFFSITE_STATE = "offsite-state.json"
ALERT_STATE = "backup-alert-state.json"
OFFSITE_CONFIG = "restic.json"
ALERT_CONFIG = "ntfy.json"
RESTIC = "/usr/bin/restic"
MAX_AGE = 8 * 3600
TIMEOUT = 45 * 60
REMINDER = 86400
COMPONENTS = ("backup", "recovery", "offsite", "dr")
MESSAGES = {"backup": "Local PostgreSQL backup", "recovery": "Isolated PostgreSQL restore rehearsal",
            "offsite": "Encrypted offsite PostgreSQL backup", "dr": "Disaster recovery package and rehearsal"}


class ExternalError(Exception):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ExternalError("invalid_private_file")
        result[key] = value
    return result


def private_json(path, limit=8192):
    try:
        with backup.private_file(path) as (f, info):
            if info.st_nlink != 1 or info.st_size > limit:
                raise ExternalError("invalid_private_file")
            raw = f.read(limit+1)
        if len(raw) > limit:
            raise ExternalError("invalid_private_file")
        data = json.loads(raw, object_pairs_hook=unique_object)
        if data is None:
            raise ExternalError("invalid_private_file")
        return data
    except FileNotFoundError:
        # A dangling symlink is rejected by O_NOFOLLOW.
        return None


def save(directory, name, data, mode=0o600):
    raw = (json.dumps(data, sort_keys=True)+"\n").encode()
    if len(raw) > 8192:
        raise ExternalError("state_invalid")
    fd, temp = tempfile.mkstemp(prefix=".external-" if mode == 0o644 else ".private-external-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(raw)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
        os.replace(temp, directory / name)
        backup.sync_directory(directory)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


@contextlib.contextmanager
def lock(directory, name):
    fd = os.open(directory / name, os.O_CREAT | os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise ExternalError("unsafe_lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ExternalError("already_running") from exc
        yield
    finally:
        os.close(fd)


def secret(value, maximum=2048):
    return isinstance(value, str) and 0 < len(value) <= maximum and not any(ord(c)<32 or ord(c)==127 for c in value)


def https_url(value):
    if not secret(value) or not value.isascii() or any(c.isspace() for c in value):
        return False
    try:
        p = urllib.parse.urlsplit(value)
        return bool(p.scheme == "https" and p.hostname and p.netloc and p.port != 0
                    and not p.username and not p.password and "@" not in p.netloc
                    and not p.query and not p.fragment and p.path.startswith("/")
                    and not any(c in value for c in ("\\", "\x00", "?", "#")))
    except ValueError:
        return False


def config(directory, name):
    # The entire config directory must be private and canonical.
    backup.private_directory(directory)
    data = private_json(directory / name)
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ExternalError("config_invalid")
    if name == OFFSITE_CONFIG:
        if (set(data) != {"repository", "password", "username", "server_password"}
                or not isinstance(data["repository"], str) or not data["repository"].startswith("rest:")
                or not https_url(data["repository"][5:])
                or not all(secret(data[k]) for k in ("password", "username", "server_password"))
                or ":" in data["username"]):
            raise ExternalError("config_invalid")
        transport.endpoint(data["repository"][5:])
    elif name == ALERT_CONFIG:
        if (set(data) != {"url", "token"} or not https_url(data["url"])
                or not urllib.parse.urlsplit(data["url"]).path.strip("/")
                or not secret(data["token"], 512) or not re.fullmatch(r"[A-Za-z0-9._~-]+", data["token"])):
            raise ExternalError("config_invalid")
    else:
        raise ExternalError("config_invalid")
    return data


def config_or_invalid(directory, name):
    try:
        return config(directory, name), False
    except (ExternalError, backup.BackupError, OSError, ValueError, RecursionError):
        return None, True


def identity(conf):
    return hashlib.sha256(json.dumps(conf, sort_keys=True).encode()).hexdigest()


def read_offsite(directory, now):
    data = private_json(directory / OFFSITE_STATE)
    if data is None:
        return None
    if (not isinstance(data, dict) or set(data) != {"schema","identity","attempt_at","status","error","success"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or not isinstance(data["identity"], str) or not re.fullmatch(r"[a-f0-9]{64}",data["identity"])
            or not public.integer(data["attempt_at"],1,now)
            or data["status"] not in ("running","ok","failed")
            or not isinstance(data["error"],str) or data["error"] not in public.ERRORS
            or (data["status"] == "failed") != bool(data["error"])):
        raise ExternalError("state_invalid")
    s = data["success"]
    if s is not None and (not isinstance(s,dict) or set(s)!={"verified_at","backup_at","archive_bytes","duration_ms","sha256","snapshot"}
            or not public.integer(s["verified_at"],1,now)
            or not public.integer(s["backup_at"],1,s["verified_at"])
            or not public.integer(s["archive_bytes"],1,2**63-1)
            or not public.integer(s["duration_ms"],0,86400000)
            or not isinstance(s["sha256"],str) or not re.fullmatch(r"[a-f0-9]{64}",s["sha256"])
            or not isinstance(s["snapshot"],str) or not re.fullmatch(r"[a-f0-9]{8,64}",s["snapshot"])):
        raise ExternalError("state_invalid")
    if data["status"] == "ok" and not s:
        raise ExternalError("state_invalid")
    return data


def restic_env(conf):
    # Do not inherit RESTIC_* options, proxy variables, TLS bypasses or shell hooks.
    return dict(PATH="/usr/bin:/bin", HOME="/root", LANG="C.UTF-8",
                RESTIC_REPOSITORY=conf["repository"], RESTIC_PASSWORD=conf["password"],
                RESTIC_REST_USERNAME=conf["username"], RESTIC_REST_PASSWORD=conf["server_password"])


def remote_digest(env, snapshot, expected_size, filename="guildwatch.dump"):
    if filename not in ("guildwatch.dump", "guildwatch-dr.tar"):
        raise ExternalError("verify_failed")
    if not re.fullmatch(r"[a-f0-9]{8,64}",snapshot):
        raise ExternalError("verify_failed")
    with subprocess.Popen([RESTIC,"--no-cache","dump",snapshot,"/"+filename],
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        digest, size = hashlib.sha256(), 0
        deadline = time.monotonic()+TIMEOUT
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline-time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise ExternalError("timeout")
                    chunk = os.read(proc.stdout.fileno(),1024*1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > expected_size:
                        raise ExternalError("verify_failed")
                    digest.update(chunk)
            if proc.wait(timeout=max(0.1,deadline-time.monotonic())) or size != expected_size:
                raise ExternalError("verify_failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    return digest.hexdigest()


def transfer(conf, file, size, digest, *, filename="guildwatch.dump", tag="guildwatch-postgres"):
    with transport.guarded_environment(conf, restic_env(conf)) as env:
        return transfer_archive(env, file, size, digest, filename=filename, tag=tag)


def transfer_archive(env, file, size, digest, *, filename="guildwatch.dump", tag="guildwatch-postgres"):
    if (filename, tag) not in (("guildwatch.dump", "guildwatch-postgres"), ("guildwatch-dr.tar", "guildwatch-disaster-recovery")):
        raise ExternalError("restic_failed")
    # Stream exactly the already-open verified archive; never pass a directory,
    # credentials, original filenames or production paths as backup arguments.
    with subprocess.Popen([RESTIC,"--no-cache","--json","backup","--stdin",
                           "--stdin-filename",filename,"--host","guildwatch",
                           "--tag",tag], env=env, stdin=file,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        output=bytearray()
        deadline=time.monotonic()+TIMEOUT
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout,selectors.EVENT_READ)
                while True:
                    remaining=deadline-time.monotonic()
                    if remaining<=0 or not selector.select(remaining):
                        raise ExternalError("timeout")
                    chunk=os.read(proc.stdout.fileno(),65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output)>1024*1024:
                        raise ExternalError("restic_failed")
            if proc.wait(timeout=max(0.1,deadline-time.monotonic())):
                raise ExternalError("restic_failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    summaries = [row for line in output.splitlines()
                 if isinstance(row:=json.loads(line),dict) and row.get("message_type")=="summary"]
    if len(summaries)!=1:
        raise ExternalError("restic_failed")
    snapshot=summaries[0].get("snapshot_id")
    if not isinstance(snapshot,str) or not re.fullmatch(r"[a-f0-9]{8,64}",snapshot):
        raise ExternalError("restic_failed")
    if remote_digest(env,snapshot,size,filename)!=digest:
        raise ExternalError("verify_failed")
    return snapshot


def run_offsite(directory, conf):
    if conf is None:
        return {"status":"disabled"}
    with lock(directory,".offsite.lock"):
        now=int(time.time())
        previous=read_offsite(directory,now)
        ident=identity(conf)
        old=previous["success"] if previous and previous["identity"]==ident else None
        state=dict(schema=1,identity=ident,attempt_at=now,status="running",error="",success=old)
        save(directory,OFFSITE_STATE,state)
        start=time.monotonic_ns()
        stage="backup_unavailable"
        try:
            with recovery.archive_snapshot(directory) as (file, info, source):
                stage="archive_invalid"
                if not 0 <= now-source["started"] <= backup.MAX_AGE or not 0<source["finished"]<=now:
                    raise ExternalError("archive_invalid")
                digest=hashlib.file_digest(file,"sha256").hexdigest()
                final=os.fstat(file.fileno())
                if (info.st_size!=source["bytes"] or digest!=source["sha256"]
                        or (info.st_size,info.st_mtime_ns)!=(final.st_size,final.st_mtime_ns)):
                    raise ExternalError("archive_invalid")
                file.seek(0)
                stage="restic_failed"
                snapshot=transfer(conf,file,info.st_size,digest)
                final=os.fstat(file.fileno())
                if (info.st_size,info.st_mtime_ns)!=(final.st_size,final.st_mtime_ns):
                    raise ExternalError("archive_invalid")
                ended=int(time.time())
                if ended<now:
                    raise ExternalError("state_invalid")
                state.update(status="ok",error="",success=dict(verified_at=ended,backup_at=source["started"],
                             archive_bytes=info.st_size,duration_ms=(time.monotonic_ns()-start)//1000000,
                             sha256=digest,snapshot=snapshot))
        except (ExternalError,recovery.RecoveryError,backup.BackupError,OSError,ValueError,subprocess.SubprocessError) as exc:
            if isinstance(exc,subprocess.TimeoutExpired):
                stage="timeout"
            elif isinstance(exc,ExternalError) and str(exc) in public.ERRORS:
                stage=str(exc)
            elif isinstance(exc,recovery.RecoveryError) and str(exc)=="no_backup":
                stage="no_backup"
            state.update(status="failed",error=stage,success=old)
        save(directory,OFFSITE_STATE,state)
        if state["status"]!="ok":
            raise ExternalError(state["error"])
        return {"status":"ok","archive_bytes":state["success"]["archive_bytes"]}


def active(name):
    try:
        return subprocess.run(["systemctl","is-active","--quiet",name],stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,timeout=5).returncode==0
    except (OSError,subprocess.SubprocessError):
        return False


def offsite_observation(directory, conf, invalid, now):
    data=public.blank()
    if invalid:
        data.update(offsite="invalid_config",offsite_error="config_invalid")
        return data
    if conf is None:
        return data
    try:
        state=read_offsite(directory,now)
    except (ExternalError,backup.BackupError,OSError,ValueError,RecursionError):
        data.update(offsite="invalid",offsite_error="state_invalid")
        return data
    if state is None or state["identity"]!=identity(conf):
        data["offsite"]="not_run"
    else:
        s=state["success"]
        data.update(attempt_at=state["attempt_at"],offsite_error=state["error"])
        if s:
            data.update(**{k:s[k] for k in ("verified_at","backup_at","archive_bytes","duration_ms")})
        if state["status"]=="running":
            if now-state["attempt_at"]>2*TIMEOUT+120:
                data["offsite"]="overdue"
            elif not backup.operation_running(directory,".offsite.lock"):
                latest=read_offsite(directory,now)
                if latest != state:
                    # Observe the new state next poll; never invent completion.
                    data["offsite"]="not_run"
                else:
                    data.update(offsite="failed",offsite_error="interrupted")
            else:
                data["offsite"]="running"
        elif state["status"]=="failed":
            data["offsite"]="failed"
        else:
            data["offsite"]="ok" if now-s["backup_at"]<=MAX_AGE else "stale"
    if not active("guildwatch-offsite.timer"):
        data["offsite"]="timer_inactive"
    return data


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def send(conf, component, failed):
    # Only fixed generic messages. Never send endpoints, archive paths,
    # timestamps, database contents, raw errors or credentials in message body.
    body=("Guildwatch: "+MESSAGES[component]+(" requires attention." if failed else " is healthy again.")).encode()
    request=urllib.request.Request(conf["url"],data=body,method="POST",
            headers={"Authorization":"Bearer "+conf["token"],"Content-Type":"text/plain; charset=utf-8",
                     "Title":"Guildwatch backup alert" if failed else "Guildwatch recovery notice",
                     "Priority":"high" if failed else "default"})
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(request,timeout=10) as response:
        if not 200<=response.status<300:
            raise ExternalError("notification_failed")


def read_alerts(directory, now, conf):
    # Bind delivery evidence to the exact destination and credentials. A
    # changed configuration must not inherit an old success indication.
    ident=hashlib.sha256(json.dumps(conf, sort_keys=True).encode()).hexdigest()
    data=private_json(directory / ALERT_STATE)
    if data is None:
        return dict(schema=1,identity=ident,delivered={},last_at=0,failed=False)
    if (not isinstance(data,dict) or set(data)!={"schema","identity","delivered","last_at","failed"}
            or type(data["schema"]) is not int or data["schema"]!=1
            or not isinstance(data["identity"],str) or not re.fullmatch(r"[a-f0-9]{64}",data["identity"])
            or not public.integer(data["last_at"],0,now)
            or type(data["failed"]) is not bool or not isinstance(data["delivered"],dict)
            or not set(data["delivered"])<=set(COMPONENTS)):
        raise ExternalError("state_invalid")
    for value in data["delivered"].values():
        if (not isinstance(value,dict) or set(value)!={"failed","at"} or type(value["failed"]) is not bool
                or not public.integer(value["at"],1,now)):
            raise ExternalError("state_invalid")
    if data["identity"]!=ident:
        return dict(schema=1,identity=ident,delivered={},last_at=0,failed=False)
    return data


def health_inputs(destination, offsite, now):
    web_backup.STATUS_PATH=str(destination/"status.json")
    web_recovery.PATH=str(destination/"recovery.json")
    b=web_backup.read_backup_status(now)
    r=web_recovery.read_recovery_status(now)
    # Running is neutral: it must neither clear an existing alarm nor cause
    # a fresh alarm while a regular attempt is still within its deadline.
    backup_health = (None if b["attempt"]=="running" and not b["error"] else bool(b["error"] or b["integrity"]!="verified"))
    if not active("guildwatch-backup.timer") or not active("guildwatch-backup-monitor.timer"):
        backup_health=True
    recovery_health=None if r["health"]=="running" else r["health"]!="ok"
    if not active("guildwatch-recovery.timer") or not active("guildwatch-recovery-monitor.timer"):
        recovery_health=True
    dr=web_dr.read_dr_status(now,destination/"dr.json")
    dr_health=None if dr["health"] in ("disabled","running","not_configured") else dr["health"]!="ok"
    # A configured DR monitor that has stopped is unhealthy, even before
    # its first published result. The host monitor checks its own config.
    if dr["health"] not in ("disabled","not_configured") and not active("guildwatch-dr-monitor.timer"):
        dr_health=True
    return dict(backup=backup_health,recovery=recovery_health,
                offsite=None if offsite in ("disabled","running") else offsite!="ok",dr=dr_health)


def deliver(directory, conf, states, now, notify):
    with lock(directory,".backup-alert.lock"):
        data=read_alerts(directory,now,conf)
        pending=[]
        for component in COMPONENTS:
            failed=states.get(component)
            old=data["delivered"].get(component)
            if failed is None:
                continue
            if (failed and (old is None or not old["failed"] or now-old["at"]>=REMINDER)
                    or not failed and old is not None and old["failed"]):
                pending.append((component,failed))
        if notify:
            failures=0
            for component,failed in pending:
                try:
                    send(conf,component,failed)
                except (ExternalError,OSError,ValueError,TimeoutError):
                    failures+=1
                else:
                    data["delivered"][component]=dict(failed=failed,at=now)
                    data["last_at"]=now
                    # Persist each success before proceeding; failed delivery
                    # is retried next poll, not acknowledged or suppressed.
                    save(directory,ALERT_STATE,data)
            data["failed"]=bool(failures)
            save(directory,ALERT_STATE,data)
        else:
            failures=len(pending)
        status="failed" if data["failed"] else "ok" if data["last_at"] else "ready"
        return dict(alerts=status,alert_at=data["last_at"],pending=failures)


def monitor(directory, destination, config_dir, notify=True):
    now=int(time.time())
    destination=backup.public_directory(destination,directory)
    conf, invalid=config_or_invalid(config_dir,OFFSITE_CONFIG)
    alerts, bad_alerts=config_or_invalid(config_dir,ALERT_CONFIG)
    try:
        data=offsite_observation(directory,conf,invalid,now)
    except (ExternalError,backup.BackupError,OSError,ValueError,RecursionError):
        data=public.blank()
        data.update(offsite="invalid",offsite_error="state_invalid")
    if bad_alerts:
        data["alerts"]="invalid_config"
    elif alerts:
        try:
            states=health_inputs(destination,data["offsite"],now)
            try:
                dr_conf=private_json(config_dir/"dr.json")
                if dr_conf is not None and (not isinstance(dr_conf,dict) or dr_conf.get("enabled") is not False):
                    observed=web_dr.read_dr_status(now,destination/"dr.json")
                    if observed["health"] in ("disabled","not_configured") or not active("guildwatch-dr-monitor.timer"):
                        states["dr"]=True
            except (ExternalError,backup.BackupError,OSError,ValueError,RecursionError):
                states["dr"]=True
            data.update(deliver(directory,alerts,states,now,notify))
        except (ExternalError,backup.BackupError,OSError,ValueError,RecursionError):
            data["alerts"]="invalid"
    data["checked_at"]=now
    if not public.valid(data,now):
        raise ExternalError("state_invalid")
    save(destination,"external.json",data,0o644)
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","check","prepare-status"))
    parser.add_argument("--directory",type=Path,required=True)
    parser.add_argument("--config-directory",type=Path,default=Path("/etc/guildwatch"))
    parser.add_argument("--status-directory",type=Path)
    args=parser.parse_args()
    os.umask(0o077)
    try:
        directory=backup.private_directory(args.directory)
        if args.action=="run":
            conf,invalid=config_or_invalid(args.config_directory,OFFSITE_CONFIG)
            if invalid:
                raise ExternalError("config_invalid")
            result=run_offsite(directory,conf)
        else:
            destination=args.status_directory or os.environ.get("GUILDWATCH_BACKUP_STATUS_DIRECTORY")
            if not destination:
                raise ExternalError("status_unavailable")
            data=monitor(directory,Path(destination),args.config_directory,notify=args.action=="check")
            result={"status":"ok","offsite":data["offsite"],"alerts":data["alerts"]}
            if args.action=="check" and (data["offsite"] not in ("disabled","ok","running") or data["alerts"] not in ("disabled","ok","ready")):
                result["status"]="failed"
                print(json.dumps(result),file=sys.stderr)
                return 1
        print(json.dumps(result,sort_keys=True))
    except (ExternalError,backup.BackupError,OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"failed","reason":str(exc) if isinstance(exc,ExternalError) else type(exc).__name__}),file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
