#!/usr/bin/env python3
"""Opt-in host-only disaster recovery. No production restore commands."""
import argparse
import contextlib
import secrets
import signal
import hashlib
import importlib.util
import ipaddress
import json
import os
import pwd
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

external = load("external", HERE / "external-postgres-backup.py")
backup = external.backup
dr_status = external.shared("dr_status")
MAX_BYTES = 8 * 1024**3
MAX_FILES = 100000
MAX_CONFIG = 1024 * 1024
MAX_TAR_METADATA = 64 * 1024
MAX_TAR_HEADERS = 4 * MAX_FILES
TAG = "guildwatch-disaster-recovery"
FILENAME = "guildwatch-dr.tar"
STATE = "disaster-recovery-state.json"
LOCK = ".disaster-recovery.lock"
WORK = ".disaster-recovery-work"
ID = re.compile(r"[a-f0-9]{64}")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]*")
SECRET = re.compile(rb"[a-f0-9]{64}\n?")
ENV = dict(PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", HOME=pwd.getpwuid(os.geteuid()).pw_dir, LANG="C.UTF-8")
REQUIRED = {"database.dump", "assets.tar", "db-admin", "db-app", "compose.json", "source.tar", "images.tar", "configuration.tar"}
ERRORS = {"configuration", "capture", "unstable", "transfer", "retrieve", "verify", "rehearse", "cleanup", "interrupted"}


class DRError(Exception):
    pass


def fail(reason):
    raise DRError(reason)


UNSTABLE_CHECKS = {"assets", "configuration", "revision", "checkout",
                   "compose", "containers", "credentials"}


def fail_unstable(check):
    if check not in UNSTABLE_CHECKS:
        fail("configuration")
    print(json.dumps({"dr_check":"unstable_"+check}),file=sys.stderr)
    fail("unstable")


def command(args, *, cwd=None, stdin=None, output=None, extra_env=None, timeout=600):
    try:
        return _command(args,cwd=cwd,stdin=stdin,output=output,extra_env=extra_env,timeout=timeout)
    except (OSError,subprocess.SubprocessError,DRError) as exc:
        if args[:2]==["docker","exec"]:
            op=next((x for x in ("pg_dump","pg_restore","tar","cat","psql","createdb","pg_isready","python") if x in args[2:]),"exec")
        elif args[:2]==["docker","compose"]:
            op="compose"
        elif args[:2]==["docker","image"]:
            op="image"
        elif args[0]=="git":
            op="git"
        else:
            op="docker"
        print(json.dumps({"dr_operation":op,"failure":type(exc).__name__}),file=sys.stderr)
        raise


def _command(args, *, cwd=None, stdin=None, output=None, extra_env=None, timeout=600):
    env = dict(ENV, **(extra_env or {}))
    # Bound stdout before allocating it, including inspect/Compose JSON.
    # A hostile asset or malformed configuration must not exhaust the host.
    with subprocess.Popen(args, cwd=cwd, stdin=stdin, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as proc:
        try:
            if output is None:
                import io
                buffer = io.BytesIO()
                copy_stream(proc.stdout, buffer, 4*1024**2, timeout, reserve=False)
                if proc.wait(timeout=10):
                    raise subprocess.CalledProcessError(proc.returncode, args)
                return buffer.getvalue()
            copy_stream(proc.stdout, output, MAX_BYTES, timeout)
            if proc.wait(timeout=10):
                fail("capture")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()


def copy_stream(source, target, maximum, timeout, *, reserve=True):
    import selectors
    count = 0
    digest = hashlib.sha256()
    deadline = time.monotonic()+timeout
    with selectors.DefaultSelector() as selector:
        selector.register(source, selectors.EVENT_READ)
        while True:
            remaining = deadline-time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                fail("capture")
            chunk = os.read(source.fileno(), 1024*1024)
            if not chunk:
                break
            count += len(chunk)
            if count > maximum:
                fail("capture")
            if reserve and shutil.disk_usage(Path(target.name).parent).free < 512*1024**2 + len(chunk):
                fail("capture")
            target.write(chunk)
            digest.update(chunk)
    return count, digest.hexdigest()


def file_record(path):
    with backup.private_file(path) as (f, info):
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        after = os.fstat(f.fileno())
        if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            fail("unstable")
        return {"bytes": info.st_size, "sha256": digest}


def canonical_member(name):
    if name in (".", "./"):
        return ""
    if name.startswith("./"):
        name = name[2:]
    p = PurePosixPath(name.rstrip("/"))
    if (not name or p.is_absolute() or any(x in (".", "..") for x in p.parts)
            or str(p) != name.rstrip("/") or len(name.encode()) > 1024
            or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        fail("verify")
    return str(p)


class BoundedTarInfo(tarfile.TarInfo):
    """Bound extension parsing BEFORE tarfile allocates or follows it.

    GNU long-name/PAX metadata is not yielded by TarFile iteration, so a
    member-count/size check on yielded members alone is insufficient.
    """
    def _proc_member(self, archive):
        archive._gw_headers = getattr(archive, "_gw_headers", 0) + 1
        if archive._gw_headers > MAX_TAR_HEADERS or self.size < 0:
            fail("verify")
        extension = self.type in (tarfile.XHDTYPE, tarfile.XGLTYPE,
                                  tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME,
                                  tarfile.GNUTYPE_LONGLINK)
        depth = getattr(archive, "_gw_extension_depth", 0)
        if self.type == tarfile.GNUTYPE_SPARSE or (extension and
                (self.size > MAX_TAR_METADATA or depth >= 8)):
            fail("verify")
        if extension:
            archive._gw_extension_depth = depth + 1
        try:
            return super()._proc_member(archive)
        finally:
            archive._gw_extension_depth = depth

    def _proc_gnusparse_00(self, *args):
        fail("verify")

    def _proc_gnusparse_01(self, *args):
        fail("verify")

    def _proc_gnusparse_10(self, *args):
        fail("verify")


@contextlib.contextmanager
def strict_tar(path):
    # Read a private, bounded regular file; require a real end-of-archive,
    # including two zero blocks. tarfile otherwise silently stops on some
    # malformed headers and ignores arbitrary trailing bytes.
    with backup.private_file(path) as (source, info):
        if not 1024 <= info.st_size <= MAX_BYTES or info.st_size % 512:
            fail("verify")
        with tarfile.open(fileobj=source, mode="r:", tarinfo=BoundedTarInfo) as archive:
            yield archive
            end = archive.offset
            if end < 0 or end > info.st_size-1024:
                fail("verify")
            source.seek(end)
            while chunk := source.read(1024*1024):
                if any(chunk):
                    fail("verify")
        after=os.fstat(source.fileno())
        if (after.st_size,after.st_mtime_ns)!=(info.st_size,info.st_mtime_ns):
            fail("verify")


def scan_tar(path, destination=None, *, flat=False, directories=False):
    """Only regular files/directories. Never tar.extract or follow links."""
    records = {}
    seen = set()
    total = 0
    with strict_tar(path) as archive:
        for index, member in enumerate(archive):
            if index >= MAX_FILES:
                fail("verify")
            name = canonical_member(member.name)
            if name in seen or (flat and (not name or "/" in name or not member.isfile())):
                fail("verify")
            seen.add(name)
            if member.isdir():
                if directories and name:
                    records[name]={"directory":True}
                if destination and name:
                    (destination / name).mkdir(mode=0o700, parents=True, exist_ok=True)
                continue
            if (not name or not member.isfile() or member.issparse() or member.size < 0
                    or total+member.size > MAX_BYTES):
                fail("verify")
            total += member.size
            digest = hashlib.sha256()
            src = archive.extractfile(member)
            if src is None:
                fail("verify")
            target = destination / name if destination else None
            if target:
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with src, (target.open("xb") if target else contextlib.nullcontext()) as out:
                remaining = member.size
                while remaining:
                    data = src.read(min(1024*1024, remaining))
                    if not data:
                        fail("verify")
                    digest.update(data)
                    if out:
                        if shutil.disk_usage(target.parent).free < 512*1024**2 + len(data):
                            fail("verify")
                        out.write(data)
                    remaining -= len(data)
            records[name] = {"bytes": member.size, "sha256": digest.hexdigest()}
    if directories:
        for name in tuple(records):
            for parent in PurePosixPath(name).parents:
                if str(parent)!=".":
                    existing=records.setdefault(str(parent),{"directory":True})
                    if existing!={"directory":True}:
                        fail("verify")
    return records


def write_json(path, value):
    with path.open("xb") as f:
        f.write((json.dumps(value, sort_keys=True)+"\n").encode())


def capture_file(source, dest):
    source = Path(source)
    if not source.is_absolute() or source.resolve() != source:
        fail("configuration")
    backup.trusted_ancestors(source)
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > MAX_CONFIG):
            fail("configuration")
        raw = f.read(MAX_CONFIG+1)
        after = os.fstat(f.fileno())
        if len(raw) > MAX_CONFIG or (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            fail("unstable")
    with dest.open("xb") as out:
        out.write(raw)


def capture_config(checkout, config_dir, updater, model, labels, extra, target):
    paths = []
    for value in labels.get("com.docker.compose.project.config_files","").split(","):
        p = Path(value)
        if checkout not in p.parents:
            fail("configuration")
        paths.append(p)
    if not paths:
        fail("configuration")
    for p in (checkout/".env", config_dir/"backup.env", config_dir/"ntfy.json",
              config_dir/"dr.json", updater/"update-public.pem"):
        if p.exists() or p.is_symlink():
            paths.append(p)
    # Explicit file-backed Compose inputs are captured too. Custom storage
    # not covered by the standard four volumes must be reviewed separately.
    for service in model["services"].values():
        for item in service.get("env_file",[]):
            paths.append(Path(item["path"] if isinstance(item,dict) else item))
        for mount in service.get("volumes",[]):
            if mount.get("type")=="bind" and mount.get("target")!="/run/guildwatch-backup-status":
                paths.append(Path(mount["source"]))
            elif mount.get("type") not in ("bind","volume","tmpfs"):
                fail("configuration")
    for group in ("secrets", "configs"):
        for item in model.get(group, {}).values():
            if item.get("file"):
                paths.append(Path(item["file"]))
    for value in extra:
        p = Path(value)
        # Explicit extras must not smuggle arbitrary checkout or Git metadata
        # into the private export; required Compose inputs above are separate.
        if (not p.is_absolute() or p.resolve() != p or p == checkout
                or checkout in p.parents or p in checkout.parents):
            fail("configuration")
        paths.append(p)
    paths = sorted(set(paths))
    if len(paths)>128:
        fail("configuration")
    forbidden = config_dir/"restic.json"
    if any(p == forbidden or p.resolve() == forbidden or p == target or target.parent in p.parents
           or (updater in p.parents and p != updater/"update-public.pem") for p in paths):
        fail("configuration")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        temp = Path(temp)
        mapping = {}
        for i, path in enumerate(paths):
            name = f"file-{i:04d}"
            capture_file(path, temp/name)
            mapping[name] = str(path)
        write_json(temp/"paths.json", mapping)
        with tarfile.open(target, "x") as archive:
            for p in sorted(temp.iterdir()):
                archive.add(p, arcname=p.name, recursive=False)


def inspect_service(compose, checkout, project, service):
    ids = command(compose+["ps","--status","running","-q",service],cwd=checkout).decode().split()
    if not ids:
        return None
    if len(ids)!=1 or not ID.fullmatch(ids[0]):
        fail("configuration")
    info = json.loads(command(["docker","inspect",ids[0]]))[0]
    labels = info["Config"]["Labels"]
    if (info["Id"]!=ids[0] or labels.get("com.docker.compose.project")!=project
            or labels.get("com.docker.compose.service")!=service
            or labels.get("com.docker.compose.project.working_dir")!=str(checkout)
            or not info["State"]["Running"] or not IMAGE.fullmatch(info["Image"])):
        fail("configuration")
    return info


def source_db_host(model, pg):
    # The upstream image may allow trust for loopback in existing clusters.
    # Connect from inside the DB container to its private Compose network
    # address so the same host-authentication rules as application TCP apply.
    network=model.get("networks",{}).get("database",{})
    name=network.get("name")
    networks=pg.get("NetworkSettings",{}).get("Networks",{})
    if not name or network.get("internal") is not True or set(networks)!={name}:
        fail("configuration")
    try:
        addr=ipaddress.IPv4Address(networks[name].get("IPAddress",""))
    except (ValueError,TypeError):
        fail("configuration")
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast or addr.is_link_local:
        fail("configuration")
    return str(addr)


def verify_role_password(pg, user, password, host="127.0.0.1"):
    if user not in ("postgres", "guildwatch") or not SECRET.fullmatch(password.encode("ascii")):
        fail("configuration")
    args=["docker","exec","-e","PGPASSWORD",pg,"psql","-X","-w","-h",host,
          "-U",user,"-d","guildwatch","-Atqc","SELECT current_user"]
    # A succeeding positive control alone also succeeds with a trust HBA.
    # A deliberately incorrect independent password must be rejected.
    incorrect=secrets.token_hex(32)
    while incorrect==password:
        incorrect=secrets.token_hex(32)
    try:
        # Don't log the expected authentication failure.
        _command(args,extra_env={"PGPASSWORD":incorrect},timeout=15)
    except subprocess.CalledProcessError:
        pass
    else:
        print(json.dumps({"dr_check":"password_negative_control_failed"}),file=sys.stderr)
        fail("configuration")
    if command(args,extra_env={"PGPASSWORD":password},timeout=15).strip().decode()!=user:
        fail("configuration")


def verify_live_mounts(model, services):
    web,pg=services["guildwatch"],services["postgres"]
    # Reject unexpected live storage rather than silently omit persistent data.
    expected_targets={"guildwatch":{"/data","/run/guildwatch","/run/guildwatch-backup-status"},
                      "worker":{"/data","/run/guildwatch"},
                      "discord-bot":{"/data","/run/guildwatch"},
                      "postgres":{"/var/lib/postgresql/data","/run/db-secrets","/run/guildwatch",
                                  "/opt/guildwatch/start.sh","/docker-entrypoint-initdb.d/10-guildwatch.sh"}}
    for name, info in services.items():
        if info and any(m["Destination"] not in expected_targets[name] for m in info.get("Mounts",[]) if m["Type"]!="tmpfs"):
            fail("configuration")
    def named_mount(info,target):
        matches=[m for m in info.get("Mounts",[]) if m["Destination"]==target]
        if len(matches)!=1 or matches[0]["Type"]!="volume" or not matches[0].get("Name"):
            fail("configuration")
        return matches[0]["Name"]
    shared_assets=named_mount(web,"/data")
    shared_connection=named_mount(pg,"/run/guildwatch")
    for name in ("guildwatch","worker","discord-bot"):
        if services[name] and (named_mount(services[name],"/data")!=shared_assets
                or named_mount(services[name],"/run/guildwatch")!=shared_connection):
            fail("configuration")
    # Verify all persistent live mount identities, not merely the two
    # shared volumes. A valid Compose hash doesn't prove runtime mount parity.
    expected_volumes={"assets": shared_assets, "app_connection": shared_connection,
                      "pgdata": named_mount(pg,"/var/lib/postgresql/data"),
                      "db_secrets": named_mount(pg,"/run/db-secrets")}
    for logical, name in expected_volumes.items():
        if model["volumes"][logical].get("name") != name:
            fail("configuration")
        vol=json.loads(command(["docker","volume","inspect",name]))[0]
        if vol.get("Name")!=name or vol.get("Driver")!="local" or vol.get("Options"):
            fail("configuration")
    for service,info in services.items():
        if info:
            declared={m["target"]: m for m in model["services"][service].get("volumes",[])}
            actual=[m["Destination"] for m in info.get("Mounts",[]) if m["Type"]!="tmpfs"]
            if len(actual)!=len(set(actual)) or set(actual)!={target for target,m in declared.items() if m["type"]!="tmpfs"}:
                fail("configuration")
            for mount in info.get("Mounts",[]):
                if mount["Type"]=="tmpfs":
                    continue
                target=mount["Destination"]
                spec=declared.get(target)
                if (spec is None or spec["type"]!=mount["Type"]
                        or bool(spec.get("read_only",False))==bool(mount.get("RW",True))):
                    fail("configuration")
                if mount["Type"]=="bind" and Path(mount["Source"]).resolve()!=Path(spec["source"]).resolve():
                    fail("configuration")
                if mount["Type"]=="volume" and expected_volumes.get(spec["source"])!=mount["Name"]:
                    fail("configuration")


def mount_fingerprint(info):
    """Stable security-relevant Docker mount snapshot, independent of JSON order."""
    records=[]
    for mount in info.get("Mounts",[]):
        if not isinstance(mount,dict):
            fail("configuration")
        required=("Type","Source","Destination","Mode","RW","Propagation")
        if any(key not in mount for key in required):
            fail("configuration")
        if mount["Type"]=="volume" and (not mount.get("Name") or not mount.get("Driver")):
            fail("configuration")
        records.append(tuple(mount.get(key) for key in
            ("Destination","Type","Name","Source","Driver","Mode","RW","Propagation")))
    return tuple(sorted(records))




def capture(directory, checkout, project, config_dir, updater, extra, work):
    backup.trusted_ancestors(checkout)
    if checkout == directory or checkout in directory.parents or directory in checkout.parents:
        fail("configuration")
    checkout_info=checkout.lstat()
    if (checkout.resolve()!=checkout or checkout_info.st_uid!=os.geteuid() or checkout_info.st_mode&0o022
            or not PROJECT.fullmatch(project)):
        fail("configuration")
    if command(["docker","context","show"]).strip()!=b"default":
        fail("configuration")
    if command(["git","status","--porcelain","--untracked-files=no"],cwd=checkout).strip():
        fail("configuration")
    revision=command(["git","rev-parse","HEAD"],cwd=checkout).decode().strip()
    if not re.fullmatch(r"[a-f0-9]{40,64}",revision):
        fail("configuration")
    compose=["docker","compose","--project-name",project,"--profile","discord"]
    model=json.loads(command(compose+["config","--format","json"],cwd=checkout))
    if model.get("name")!=project or not set(model["services"])<={"guildwatch","postgres","worker","discord-bot"}:
        fail("configuration")
    if set(model.get("volumes",{}))!={"assets","pgdata","db_secrets","app_connection"}:
        fail("configuration")
    if any(v.get("driver","local")!="local" or v.get("driver_opts") for v in model["volumes"].values()):
        fail("configuration")
    services={name:inspect_service(compose,checkout,project,name)
              for name in ("guildwatch","postgres","worker","discord-bot")}
    web,pg=services["guildwatch"],services["postgres"]
    if not web or not pg or pg["State"].get("Health",{}).get("Status")!="healthy":
        fail("configuration")
    for name, info in services.items():
        if info:
            expected=command(compose+["config","--hash",name],cwd=checkout).decode().split()
            if expected != [name,info["Config"]["Labels"].get("com.docker.compose.config-hash")]:
                fail("configuration")
    try:
        verify_live_mounts(model, services)
        initial_mounts={name:mount_fingerprint(info) if info else None
                        for name,info in services.items()}
        db_host=source_db_host(model,pg)
    except (DRError,KeyError,ValueError,TypeError):
        print(json.dumps({"dr_check":"capture_storage_or_network"}),file=sys.stderr)
        raise
    def capture_cmd(name,args,**kwargs):
        with (work/name).open("xb") as f:
            command(args,output=f,**kwargs)
    def assets(name):
        capture_cmd(name,["docker","exec",web["Id"],"tar","-C","/data","-cf","-","."])
        return scan_tar(work/name,directories=True)
    with backup.lock(directory):
        first=assets("assets.tar")
        capture_cmd("database.dump",["docker","exec",pg["Id"],"pg_dump","-U","guildwatch","-d","guildwatch","--format=custom"])
        with (work/"database.dump").open("rb") as f:
            command(["docker","exec","-i",pg["Id"],"pg_restore","--exit-on-error","--file=/dev/null"],stdin=f)
        if first!=assets("assets-after.tar"):
            fail_unstable("assets")
    (work/"assets-after.tar").unlink()
    for role in ("admin","app"):
        raw=command(["docker","exec",pg["Id"],"cat","/run/db-secrets/"+role])
        if not SECRET.fullmatch(raw):
            fail("configuration")
        (work/("db-"+role)).write_bytes(raw)
    # Verify both captured credential files still authenticate to the source.
    for user,role in (("postgres","admin"),("guildwatch","app")):
        value=(work/("db-"+role)).read_bytes().strip().decode("ascii")
        verify_role_password(pg["Id"],user,value,db_host)
    write_json(work/"compose.json",model)
    capture_config(checkout,config_dir,updater,model,web["Config"]["Labels"],extra,work/"configuration.tar")
    capture_cmd("source.tar",["git","archive","--format=tar",revision],cwd=checkout)
    images={name:info["Image"] for name,info in services.items() if info}
    capture_cmd("images.tar",["docker","image","save",*sorted(set(images.values()))],timeout=1800)
    capture_config(checkout,config_dir,updater,model,web["Config"]["Labels"],extra,work/"configuration-after.tar")
    if scan_tar(work/"configuration.tar",flat=True)!=scan_tar(work/"configuration-after.tar",flat=True):
        fail_unstable("configuration")
    (work/"configuration-after.tar").unlink()
    # Detect deployment or config changes before claiming a capture.
    if command(["git","rev-parse","HEAD"],cwd=checkout).decode().strip()!=revision:
        fail_unstable("revision")
    if command(["git","status","--porcelain","--untracked-files=no"],cwd=checkout).strip():
        fail_unstable("checkout")
    if json.loads(command(compose+["config","--format","json"],cwd=checkout))!=model:
        fail_unstable("compose")
    current_services={name:inspect_service(compose,checkout,project,name)
                      for name in services}
    try:
        verify_live_mounts(model,current_services)
    except (DRError,KeyError,ValueError,TypeError):
        print(json.dumps({"dr_check":"capture_storage_or_network"}),file=sys.stderr)
        raise
    for name,info in services.items():
        current=current_services[name]
        if ((current and current["Id"])!=(info and info["Id"])
                or (mount_fingerprint(current) if current else None)!=initial_mounts[name]):
            fail_unstable("containers")
    for role in ("admin","app"):
        if command(["docker","exec",pg["Id"],"cat","/run/db-secrets/"+role])!=(work/("db-"+role)).read_bytes():
            fail_unstable("credentials")
    return dict(schema=1, revision=revision, images=images, created=int(time.time()),
                files={name:file_record(work/name) for name in sorted(REQUIRED)})


def pack(work, manifest, target):
    write_json(work/"manifest.json",manifest)
    size=sum(r["bytes"] for r in manifest["files"].values())
    if size > MAX_BYTES-1024*1024 or shutil.disk_usage(work).free < size+512*1024**2:
        fail("capture")
    with tarfile.open(target,"x") as archive:
        for name in sorted(REQUIRED|{"manifest.json"}):
            archive.add(work/name,arcname=name,recursive=False)
    if target.stat().st_size>MAX_BYTES:
        fail("capture")
    return file_record(target)


def unpack(package, destination):
    records=scan_tar(package,destination,flat=True)
    if set(records)!=REQUIRED|{"manifest.json"} or records["manifest.json"]["bytes"]>MAX_CONFIG:
        fail("verify")
    manifest=json.loads((destination/"manifest.json").read_bytes(),object_pairs_hook=backup.unique_object)
    if (not isinstance(manifest,dict) or set(manifest)!={"schema","revision","images","created","files"}
            or type(manifest["schema"]) is not int or manifest["schema"]!=1
            or not isinstance(manifest["revision"],str) or not re.fullmatch(r"[a-f0-9]{40,64}",manifest["revision"])
            or type(manifest["created"]) is not int or manifest["created"]<=0
            or not isinstance(manifest["images"],dict)
            or not {"guildwatch","postgres"}<=set(manifest["images"])<={"guildwatch","postgres","worker","discord-bot"}
            or not all(isinstance(v,str) and IMAGE.fullmatch(v) for v in manifest["images"].values())
            or manifest["files"]!={k:v for k,v in records.items() if k!="manifest.json"}):
        fail("verify")
    for name in ("db-admin","db-app"):
        if records[name]["bytes"] not in (64,65) or not SECRET.fullmatch((destination/name).read_bytes()):
            fail("verify")
    asset_dir=destination/"assets-verified"
    asset_dir.mkdir(mode=0o700)
    assets=scan_tar(destination/"assets.tar",asset_dir,directories=True)
    # Re-encode validated regular files; do not hand original tar dialect or
    # PAX metadata to another extractor.
    if shutil.disk_usage(destination).free < (destination/"assets.tar").stat().st_size+512*1024**2:
        fail("verify")
    with tarfile.open(destination/"assets-safe.tar","x") as archive:
        for p in sorted(asset_dir.rglob("*")):
            archive.add(p,arcname=str(p.relative_to(asset_dir)),recursive=False)
    shutil.rmtree(asset_dir)
    config=destination/"config-verified"
    config.mkdir(mode=0o700)
    configuration=scan_tar(destination/"configuration.tar",config,flat=True)
    if "paths.json" not in configuration or configuration["paths.json"]["bytes"]>MAX_CONFIG:
        fail("verify")
    mapping=json.loads((config/"paths.json").read_bytes(),object_pairs_hook=backup.unique_object)
    if (not isinstance(mapping,dict) or set(mapping)!=set(configuration)-{"paths.json"}
            or not all(re.fullmatch(r"file-[0-9]{4}",k) and isinstance(v,str) and Path(v).is_absolute()
                       and str(Path(v))==v and ".." not in Path(v).parts
                       and configuration[k]["bytes"]<=MAX_CONFIG for k,v in mapping.items())
            or len(mapping)>128 or len(set(mapping.values()))!=len(mapping)):
        fail("verify")
    if records["compose.json"]["bytes"]>4*1024**2:
        fail("verify")
    model=json.loads((destination/"compose.json").read_bytes(),object_pairs_hook=backup.unique_object)
    if not isinstance(model,dict) or not isinstance(model.get("services"),dict) or not {"guildwatch","postgres"}<=set(model["services"]):
        fail("verify")
    # Docker image archive config objects are content-addressed; confirm the
    # saved archive contains every exact image used by this rehearsal.
    verify_images(destination/"images.tar",set(manifest["images"].values()))
    # The archived configuration and images are data, never executed or loaded
    # by the automatic rehearsal. Production paths are never used as targets.
    return manifest,assets,configuration


def asset_count(records):
    return sum("sha256" in value for value in records.values())


def verify_images(path, expected):
    found=set()
    seen=set()
    with strict_tar(path) as archive:
        for i, member in enumerate(archive):
            if i>=MAX_FILES:
                fail("verify")
            name=canonical_member(member.name)
            if name in seen or member.size<0 or member.issparse() or not (member.isfile() or member.isdir()):
                fail("verify")
            seen.add(name)
            if not member.isfile() or member.size>4*1024**2:
                continue
            base=PurePosixPath(name).name
            # Docker classic save uses <hash>.json, OCI save uses blobs/sha256/<hash>.
            digest=base.removesuffix(".json")
            if "sha256:"+digest in expected and name in (digest+".json", "blobs/sha256/"+digest):
                with archive.extractfile(member) as f:
                    if hashlib.sha256(f.read()).hexdigest()==digest:
                        found.add("sha256:"+digest)
    if found!=expected:
        fail("verify")


def remove_container(name):
    if not re.fullmatch(r"guildwatch-dr-[a-f0-9]{32}-(pg|web)",name):
        fail("cleanup")
    result=subprocess.run(["docker","container","inspect","--format",
                          '{{.Id}} {{index .Config.Labels "org.guildwatch.dr"}}',name],
                          env=ENV,capture_output=True,timeout=30)
    if result.returncode:
        if b"No such" in result.stderr:
            return
        fail("cleanup")
    fields=result.stdout.decode().split()
    if len(fields)!=2 or not ID.fullmatch(fields[0]) or fields[1]!="disposable":
        fail("cleanup")
    command(["docker","rm","-fv",fields[0]],timeout=60)


def cleanup(directory):
    marker=directory/".dr-containers.json"
    data=external.private_json(marker)
    if data is not None:
        if (not isinstance(data,list) or len(data)!=2
                or not all(isinstance(n,str) and re.fullmatch(r"guildwatch-dr-[a-f0-9]{32}-(pg|web)",n) for n in data)
                or data[0].removesuffix("-web")!=data[1].removesuffix("-pg")
                or not data[0].endswith("-web") or not data[1].endswith("-pg")):
            fail("cleanup")
        for name in data:
            remove_container(name)
        marker.unlink()
        backup.sync_directory(directory)
    work=directory/WORK
    if work.exists() or work.is_symlink():
        backup.private_directory(work)
        # Python's fd-based rmtree does not follow directory symlinks.
        if not shutil.rmtree.avoids_symlink_attacks:
            fail("cleanup")
        shutil.rmtree(work)
        backup.sync_directory(directory)


def rehearse(directory, restored, manifest, assets):
    # No production Compose, no archived environment, no host mounts, no
    # published ports. The web shares only the isolated PG loopback namespace.
    name="guildwatch-dr-"+secrets.token_hex(16)
    pgname,webname=name+"-pg",name+"-web"
    external.save(directory,".dr-containers.json",[webname,pgname])
    password=secrets.token_hex(32)
    base=["docker","create","--pull=never","--label","org.guildwatch.dr=disposable",
          "--log-driver","none","--memory","512m","--memory-swap","512m","--cpus","0.5","--pids-limit","128"]
    def create(args,env=None):
        cid=command(base+args,extra_env=env).decode().strip()
        if not ID.fullmatch(cid):
            fail("rehearse")
        return cid
    try:
        pg=create(["--name",pgname,"--network","none","--env","POSTGRES_PASSWORD",
                   "--env","POSTGRES_HOST_AUTH_METHOD=scram-sha-256",
                   "--env","POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256 --auth-local=trust",
                   manifest["images"]["postgres"]],
                  {"POSTGRES_PASSWORD":password})
        command(["docker","start",pg])
        for _ in range(90):
            try:
                command(["docker","exec",pg,"pg_isready","-h","127.0.0.1","-U","postgres"],timeout=5)
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            fail("rehearse")
        # Use the saved app credential only inside the isolated database and
        # web container, proving the recovered key works. Never pass it in argv.
        app_password=(restored/"db-app").read_bytes().strip().decode("ascii")
        admin_password=(restored/"db-admin").read_bytes().strip().decode("ascii")
        sql=("ALTER ROLE postgres PASSWORD '"+admin_password+"';\n"
             "CREATE ROLE guildwatch LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '"+app_password+"';\n").encode()
        with tempfile.TemporaryFile(dir=restored) as f:
            f.write(sql);f.seek(0)
            command(["docker","exec","-i",pg,"psql","-X","-v","ON_ERROR_STOP=1","-U","postgres","-d","postgres"],stdin=f)
        command(["docker","exec",pg,"createdb","-U","postgres","-O","guildwatch","guildwatch"])
        with (restored/"database.dump").open("rb") as f:
            command(["docker","exec","-i",pg,"pg_restore","--single-transaction","--exit-on-error","-U","guildwatch","-d","guildwatch"],stdin=f,timeout=1800)
        # Check both saved role credentials through TCP with independent auth.
        for user,secret in (("postgres",admin_password),("guildwatch",app_password)):
            verify_role_password(pg,user,secret)
        query=("SELECT count(*) FROM pg_tables WHERE schemaname='public';"
               "SELECT NOT (SELECT rolsuper FROM pg_roles WHERE rolname=current_user) "
               "AND EXISTS (SELECT 1 FROM guildwatch_schema_versions) "
               "AND EXISTS (SELECT 1 FROM portal_config WHERE name='session_secret') "
               "AND NOT EXISTS (SELECT 1 FROM pg_index WHERE NOT indisvalid);")
        result=command(["docker","exec",pg,"psql","-X","-v","ON_ERROR_STOP=1","-U","guildwatch","-d","guildwatch","-Atqc",query]).decode().splitlines()
        if len(result)!=2 or not result[0].isdigit() or int(result[0])<1 or result[1]!="t":
            fail("rehearse")
        tables=int(result[0])
        with tempfile.TemporaryFile(dir=restored) as f:
            f.write(b"SELECT format('SELECT count(*) FROM %I.%I',schemaname,tablename) FROM pg_tables WHERE schemaname='public' ORDER BY tablename;\n\\gexec\n")
            f.seek(0)
            command(["docker","exec","-i",pg,"psql","-X","-v","ON_ERROR_STOP=1","-U","guildwatch","-d","guildwatch","-At"],stdin=f,timeout=1800)
        web=create(["--name",webname,"--network","container:"+pg,"--read-only","--cap-drop","ALL",
                    "--security-opt","no-new-privileges:true","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=64m",
                    "--mount","type=volume,destination=/data","--env","GUILDWATCH_DATABASE_URL",
                    "--env","GUILDWATCH_WORKER_MODE=external",manifest["images"]["guildwatch"],"sleep","7200"],
                   {"GUILDWATCH_DATABASE_URL":"postgresql://guildwatch:"+app_password+"@127.0.0.1/guildwatch"})
        command(["docker","start",web])
        # Only the already validated regular-file archive reaches tar; no host extraction.
        with (restored/"assets-safe.tar").open("rb") as f:
            command(["docker","exec","-i",web,"tar","-C","/data","--no-same-owner","--no-same-permissions","-xf","-"],stdin=f)
        check=restored/"assets-restored.tar"
        with check.open("xb") as f:
            command(["docker","exec",web,"tar","-C","/data","-cf","-","."],output=f)
        if scan_tar(check,directories=True)!=assets:
            fail("rehearse")
        check.unlink()
        command(["docker","exec",web,"python","-c",
                 "import os; from app import app; assert os.getuid()==10001; r=app.test_client().get('/health'); assert r.status_code==200 and r.json['status']=='ok'"],timeout=180)
        return tables
    finally:
        # Cleanup verifies the marker label and immutable container ID.
        for n in (webname,pgname):
            remove_container(n)
        (directory/".dr-containers.json").unlink()
        backup.sync_directory(directory)


def retrieve(conf, snapshot, target, expected):
    if not isinstance(snapshot,str) or not re.fullmatch(r"[a-f0-9]{8,64}",snapshot):
        fail("retrieve")
    with external.transport.guarded_environment(conf,external.restic_env(conf)) as env:
        with subprocess.Popen([external.RESTIC,"--no-cache","dump",snapshot,"/"+FILENAME],
                              env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL) as proc:
            try:
                with target.open("xb") as f:
                    try:
                        size,digest=copy_stream(proc.stdout,f,expected["bytes"],external.TIMEOUT)
                    except DRError as exc:
                        raise DRError("retrieve") from exc
                if proc.wait(timeout=10) or {"bytes":size,"sha256":digest}!=expected:
                    fail("retrieve")
            finally:
                if proc.poll() is None:
                    proc.kill();proc.wait()


def settings(config_dir):
    backup.private_directory(config_dir)
    data=external.private_json(config_dir/"dr.json")
    if data is None:
        return None
    if (not isinstance(data,dict) or set(data)!={"enabled","extra_files"}
            or type(data["enabled"]) is not bool or not isinstance(data["extra_files"],list)
            or len(data["extra_files"])>64
            or not all(isinstance(v,str) and Path(v).is_absolute() and len(v)<=1024 for v in data["extra_files"])):
        fail("configuration")
    return data if data["enabled"] else None


def identity(conf, opts):
    return hashlib.sha256(json.dumps([conf,opts],sort_keys=True).encode()).hexdigest()


def read_state(directory, now):
    state=external.private_json(directory/STATE)
    if state is None:
        return None
    if (not isinstance(state,dict) or set(state)!={"schema","identity","attempt_at","status","error","success"}
            or type(state["schema"]) is not int or state["schema"]!=1
            or not isinstance(state["identity"],str) or not ID.fullmatch(state["identity"])
            or type(state["attempt_at"]) is not int or not 0<state["attempt_at"]<=now
            or state["status"] not in ("running","ok","failed")
            or not isinstance(state["error"],str) or state["error"] not in ERRORS|{""}
            or (state["status"]=="failed")!=bool(state["error"])):
        fail("verify")
    s=state["success"]
    if s is not None and (not isinstance(s,dict) or set(s)!={"snapshot","created","verified","bytes","sha256","assets","tables","duration_ms"}
            or not isinstance(s["snapshot"],str) or not re.fullmatch(r"[a-f0-9]{8,64}",s["snapshot"])
            or not isinstance(s["sha256"],str) or not ID.fullmatch(s["sha256"])
            or any(type(s[k]) is not int for k in ("created","verified","bytes","assets","tables","duration_ms"))
            or not 0<s["created"]<=s["verified"]<=now or not 0<s["bytes"]<=MAX_BYTES
            or not 0<=s["assets"]<=MAX_FILES or not 0<s["tables"]<=1000000 or not 0<=s["duration_ms"]<=86400000):
        fail("verify")
    if state["status"]=="ok" and not s:
        fail("verify")
    return state


def run(directory, checkout, project, config_dir, updater, opts, conf):
    if not opts:
        return {"status":"disabled"}
    if not conf:
        fail("configuration")
    # Check before cleanup as well as capture: never address a different daemon.
    if command(["docker","context","show"]).strip()!=b"default":
        fail("configuration")
    with external.lock(directory,LOCK):
        now=int(time.time())
        previous=read_state(directory,now)
        ident=identity(conf,opts)
        state=dict(schema=1,identity=ident,attempt_at=now,status="running",error="",
                   success=previous["success"] if previous and previous["identity"]==ident else None)
        external.save(directory,STATE,state)
        started=time.monotonic_ns()
        stage="cleanup"
        work=directory/WORK
        try:
            cleanup(directory)
            work.mkdir(mode=0o700)
            capture_dir=work/"capture"
            capture_dir.mkdir(mode=0o700)
            stage="capture"
            backup.private_directory(updater)
            with external.lock(updater,"lock"):
                manifest=capture(directory,checkout,project,config_dir,updater,opts["extra_files"],capture_dir)
            package=work/FILENAME
            expected=pack(capture_dir,manifest,package)
            shutil.rmtree(capture_dir)
            stage="transfer"
            with package.open("rb") as f:
                snapshot=external.transfer(conf,f,expected["bytes"],expected["sha256"],filename=FILENAME,tag=TAG)
            package.unlink()
            stage="retrieve"
            retrieve(conf,snapshot,package,expected)
            stage="verify"
            restored=work/"restored"
            restored.mkdir(mode=0o700)
            verified,assets,_=unpack(package,restored)
            package.unlink()
            if verified!=manifest:
                fail("verify")
            stage="rehearse"
            tables=rehearse(directory,restored,verified,assets)
            stage="cleanup"
            cleanup(directory)
            verified_at=int(time.time())
            if not now<=verified_at:
                fail("verify")
            state.update(status="ok",error="",success=dict(snapshot=snapshot,created=now,verified=verified_at,
                         bytes=expected["bytes"],sha256=expected["sha256"],assets=asset_count(assets),tables=tables,
                         duration_ms=(time.monotonic_ns()-started)//1000000))
        except KeyboardInterrupt:
            state.update(status="failed",error="interrupted")
            try:
                cleanup(directory)
            except (DRError,external.ExternalError,backup.BackupError,OSError,ValueError,subprocess.SubprocessError):
                state["error"]="cleanup"
            external.save(directory,STATE,state)
            raise
        except (DRError,external.ExternalError,backup.BackupError,OSError,ValueError,TypeError,KeyError,RuntimeError,tarfile.TarError,subprocess.SubprocessError) as exc:
            print(json.dumps({"dr_stage":stage,"failure":type(exc).__name__}),file=sys.stderr)
            if isinstance(exc,DRError) and str(exc) in ERRORS:
                stage=str(exc)
            try:
                cleanup(directory)
            except (DRError,external.ExternalError,backup.BackupError,OSError,ValueError,subprocess.SubprocessError):
                stage="cleanup"
            state.update(status="failed",error=stage)
        external.save(directory,STATE,state)
        if state["status"]!="ok":
            fail(state["error"])
        return {"status":"ok","assets":state["success"]["assets"],"tables":state["success"]["tables"],"bytes":state["success"]["bytes"]}


def observe(directory, config_dir, now):
    result=dr_status.blank()
    result["checked_at"]=now
    try:
        opts=settings(config_dir)
        if not opts:
            return result
        conf=external.config(config_dir,external.OFFSITE_CONFIG)
        if conf is None:
            fail("configuration")
        state=read_state(directory,now)
        result["health"]="not_run"
        if state and state["identity"]==identity(conf,opts):
            result.update(attempt_at=state["attempt_at"],health=state["status"],error=state["error"])
            s=state["success"]
            if s:
                result.update(created=s["created"],verified=s["verified"],archive_bytes=s["bytes"],
                              assets=s["assets"],tables=s["tables"],duration_ms=s["duration_ms"])
            if state["status"]=="running":
                if not backup.operation_running(directory,LOCK):
                    # Use the same observation cutoff for both reads. A later
                    # wall-clock sample must not invalidate an admitted state.
                    latest=read_state(directory,now)
                    if latest==state:
                        result.update(health="failed",error="interrupted")
                    else:
                        result.update(health="not_run",error="")
                elif now-state["attempt_at"]>4*3600:
                    result["health"]="overdue"
            if state["status"]=="ok" and now-s["created"]>8*86400:
                result["health"]="stale"
        if not external.active("guildwatch-dr.timer"):
            result["health"]="timer_inactive"
    except (DRError,external.ExternalError,backup.BackupError,OSError,ValueError,TypeError,KeyError,RuntimeError):
        result=dr_status.blank()
        result.update(checked_at=now,health="invalid",error="configuration")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","check","prepare-status","extract","rehearse-package"))
    parser.add_argument("--directory",type=Path)
    parser.add_argument("--package",type=Path)
    parser.add_argument("--destination",type=Path)
    parser.add_argument("--checkout",type=Path)
    parser.add_argument("--project")
    parser.add_argument("--config-directory",type=Path,default=Path("/etc/guildwatch"))
    parser.add_argument("--updater-directory",type=Path,default=Path("/var/lib/guildsync-auto-update"))
    parser.add_argument("--status-directory",type=Path)
    args=parser.parse_args()
    os.umask(0o077)
    def interrupted(signum,frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupted)
    signal.signal(signal.SIGINT,interrupted)
    try:
        if args.action=="extract":
            if not args.package or not args.destination or args.destination.exists() or args.destination.is_symlink():
                fail("configuration")
            # Explicit new private target only, never restore production paths.
            package=args.package
            if not package.is_absolute() or package.resolve()!=package:
                fail("configuration")
            backup.private_directory(package.parent)
            file_record(package)
            dest=args.destination
            if not dest.is_absolute() or dest.resolve()!=dest:
                fail("configuration")
            backup.private_directory(dest.parent)
            dest.mkdir(mode=0o700)
            try:
                manifest,assets,_=unpack(package,dest)
            except BaseException:
                shutil.rmtree(dest)
                raise
            print(json.dumps({"status":"ok","files":len(manifest["files"]),"assets":asset_count(assets)}))
            return 0
        if not args.directory:
            fail("configuration")
        directory=backup.private_directory(args.directory)
        if args.action=="rehearse-package":
            # Use on a replacement host after the operator has independently
            # loaded/verified the captured images. No production config execution.
            if (not args.package or not args.package.is_absolute() or args.package.resolve()!=args.package
                    or directory/WORK in args.package.parents):
                fail("configuration")
            backup.private_directory(args.package.parent)
            file_record(args.package)
            if command(["docker","context","show"]).strip()!=b"default":
                fail("configuration")
            with external.lock(directory,LOCK):
                cleanup(directory)
                work=directory/WORK
                work.mkdir(mode=0o700)
                try:
                    manifest,assets,_=unpack(args.package,work)
                    for image in set(manifest["images"].values()):
                        if command(["docker","image","inspect","--format","{{.Id}}",image]).decode().strip()!=image:
                            fail("rehearse")
                    tables=rehearse(directory,work,manifest,assets)
                finally:
                    cleanup(directory)
            print(json.dumps({"status":"ok","tables":tables,"assets":asset_count(assets)}))
            return 0
        if args.action=="run":
            if not args.checkout or not args.project:
                fail("configuration")
            opts=settings(args.config_directory)
            conf=external.config(args.config_directory,external.OFFSITE_CONFIG) if opts else None
            result=run(directory,args.checkout,args.project,args.config_directory,args.updater_directory,opts,conf)
        else:
            destination=backup.public_directory(args.status_directory or os.environ["GUILDWATCH_BACKUP_STATUS_DIRECTORY"],directory)
            result=observe(directory,args.config_directory,int(time.time()))
            if not dr_status.valid(result,int(time.time())):
                fail("verify")
            external.save(destination,"dr.json",result,0o644)
            if args.action=="check" and result["health"] not in ("disabled","ok","running"):
                fail(result["health"])
        print(json.dumps({"status":"ok","health":result.get("health",result.get("status"))}))
    except KeyboardInterrupt:
        print('{"status":"failed","reason":"interrupted"}',file=sys.stderr)
        return 130
    except (DRError,external.ExternalError,backup.BackupError,OSError,ValueError,TypeError,KeyError,RuntimeError,tarfile.TarError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"failed","reason":str(exc) if isinstance(exc,DRError) else type(exc).__name__}),file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
