#!/usr/bin/env python3
"""Opt-in host-only disaster recovery. No production restore commands."""
import contextlib
import hashlib
import importlib.util
import json
import os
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
MAX_BYTES = 8 * 1024**3
MAX_FILES = 100000
MAX_CONFIG = 1024 * 1024
TAG = "guildwatch-disaster-recovery"
FILENAME = "guildwatch-dr.tar"
STATE = "disaster-recovery-state.json"
LOCK = ".disaster-recovery.lock"
WORK = ".disaster-recovery-work"
ID = re.compile(r"[a-f0-9]{64}")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]*")
SECRET = re.compile(rb"[a-f0-9]{64}\n?")
ENV = dict(PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", HOME="/root", LANG="C.UTF-8")
REQUIRED = {"database.dump", "assets.tar", "db-admin", "db-app", "compose.json", "source.tar", "images.tar", "configuration.tar"}
ERRORS = {"configuration", "capture", "unstable", "transfer", "retrieve", "verify", "rehearse", "cleanup", "interrupted"}


class DRError(Exception):
    pass


def fail(reason):
    raise DRError(reason)


def command(args, *, cwd=None, stdin=None, output=None, extra_env=None, timeout=600):
    env = dict(ENV, **(extra_env or {}))
    if output is None:
        result = subprocess.run(args, cwd=cwd, stdin=stdin, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=timeout, check=True)
        if len(result.stdout) > 4*1024**2:
            fail("capture")
        return result.stdout
    # Bound streaming capture before consuming the host's whole disk.
    with subprocess.Popen(args, cwd=cwd, stdin=stdin, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            copy_stream(proc.stdout, output, MAX_BYTES, timeout)
            if proc.wait(timeout=10):
                fail("capture")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def copy_stream(source, target, maximum, timeout):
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


def scan_tar(path, destination=None, *, flat=False):
    """Only regular files/directories. Never tar.extract or follow links."""
    records = {}
    seen = set()
    total = 0
    with tarfile.open(path, "r:") as archive:
        for index, member in enumerate(archive):
            if index >= MAX_FILES:
                fail("verify")
            name = canonical_member(member.name)
            if name in seen or (flat and (not name or "/" in name or not member.isfile())):
                fail("verify")
            seen.add(name)
            if member.isdir():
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
                        out.write(data)
                    remaining -= len(data)
            records[name] = {"bytes": member.size, "sha256": digest.hexdigest()}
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
    for group in ("secrets", "configs"):
        for item in model.get(group, {}).values():
            if item.get("file"):
                paths.append(Path(item["file"]))
    paths += [Path(p) for p in extra]
    paths = sorted(set(paths))
    forbidden = config_dir/"restic.json"
    if any(p == forbidden or p.resolve() == forbidden for p in paths):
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


def capture(directory, checkout, project, config_dir, updater, extra, work):
    backup.trusted_ancestors(checkout)
    if checkout.resolve()!=checkout or not PROJECT.fullmatch(project):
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
    if model.get("name")!=project:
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
    # Standard assets and DB-secret volumes only. No raw PGDATA copy.
    for info,dest in ((web,"/data"),(pg,"/run/db-secrets")):
        mounts=[m for m in info.get("Mounts",[]) if m["Destination"]==dest]
        if len(mounts)!=1 or mounts[0]["Type"]!="volume":
            fail("configuration")
        vol=json.loads(command(["docker","volume","inspect",mounts[0]["Name"]]))[0]
        if vol.get("Driver")!="local" or vol.get("Options"):
            fail("configuration")
    def capture_cmd(name,args,**kwargs):
        with (work/name).open("xb") as f:
            command(args,output=f,**kwargs)
    def assets(name):
        capture_cmd(name,["docker","exec",web["Id"],"tar","-C","/data","-cf","-","."])
        return scan_tar(work/name)
    first=assets("assets.tar")
    capture_cmd("database.dump",["docker","exec",pg["Id"],"pg_dump","-U","guildwatch","-d","guildwatch","--format=custom"])
    with (work/"database.dump").open("rb") as f:
        command(["docker","exec","-i",pg["Id"],"pg_restore","--exit-on-error","--file=/dev/null"],stdin=f)
    if first!=assets("assets-after.tar"):
        fail("unstable")
    (work/"assets-after.tar").unlink()
    for role in ("admin","app"):
        raw=command(["docker","exec",pg["Id"],"cat","/run/db-secrets/"+role])
        if not SECRET.fullmatch(raw):
            fail("configuration")
        (work/("db-"+role)).write_bytes(raw)
    write_json(work/"compose.json",model)
    capture_config(checkout,config_dir,updater,model,web["Config"]["Labels"],extra,work/"configuration.tar")
    capture_cmd("source.tar",["git","archive","--format=tar",revision],cwd=checkout)
    images={name:info["Image"] for name,info in services.items() if info}
    capture_cmd("images.tar",["docker","image","save",*sorted(set(images.values()))],timeout=1800)
    # Detect deployment or config changes before claiming a capture.
    if command(["git","rev-parse","HEAD"],cwd=checkout).decode().strip()!=revision:
        fail("unstable")
    if command(["git","status","--porcelain","--untracked-files=no"],cwd=checkout).strip():
        fail("unstable")
    if json.loads(command(compose+["config","--format","json"],cwd=checkout))!=model:
        fail("unstable")
    for name,info in services.items():
        current=inspect_service(compose,checkout,project,name)
        if (current and current["Id"])!=(info and info["Id"]):
            fail("unstable")
    return dict(schema=1, revision=revision, images=images, created=int(time.time()),
                files={name:file_record(work/name) for name in sorted(REQUIRED)})


def pack(work, manifest, target):
    write_json(work/"manifest.json",manifest)
    if sum(r["bytes"] for r in manifest["files"].values()) > MAX_BYTES-1024*1024:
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
    assets=scan_tar(destination/"assets.tar")
    configuration=scan_tar(destination/"configuration.tar",flat=True)
    if "paths.json" not in configuration:
        fail("verify")
    # The archived configuration and images are data, never executed or loaded
    # by the automatic rehearsal. Production paths are never used as targets.
    return manifest,assets,configuration
