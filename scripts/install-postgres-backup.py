#!/usr/bin/env python3
"""Install scheduled Guildwatch backups on an existing, reviewed Linux deployment."""
import argparse
import contextlib
import copy
import fcntl
import json
import os
import pwd
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

OVERRIDE = "deploy/compose.backup-status.yaml"
TARGET = "/run/guildwatch-backup-status"
UNITS = ("guildwatch-backup.service", "guildwatch-backup.timer",
         "guildwatch-backup-monitor.service", "guildwatch-backup-monitor.timer",
         "guildwatch-recovery.service", "guildwatch-recovery.timer",
         "guildwatch-recovery-monitor.service", "guildwatch-recovery-monitor.timer",
         "guildwatch-offsite.service", "guildwatch-offsite.timer",
         "guildwatch-backup-alerts.service", "guildwatch-backup-alerts.timer",
         "guildwatch-dr.service", "guildwatch-dr.timer",
         "guildwatch-dr-monitor.service", "guildwatch-dr-monitor.timer")
TIMERS = tuple(name for name in UNITS if name.endswith(".timer"))
HOST_FILES = {"scheduled-postgres-backup.py": "scripts/scheduled-postgres-backup.py",
              "scheduled-postgres-recovery.py": "scripts/scheduled-postgres-recovery.py",
              "rehearse-postgres-restore.sh": "scripts/rehearse-postgres-restore.sh",
              "recovery_status.py": "recovery_status.py",
              "backup_status.py": "backup_status.py",
              "external_backup_status.py": "external_backup_status.py",
              "restic_transport.py": "restic_transport.py",
              "external-postgres-backup.py": "scripts/external-postgres-backup.py",
              "disaster-recovery.py": "scripts/disaster-recovery.py", "dr_status.py": "dr_status.py"}
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]*")
SAFE_PATH = re.compile(r"/[A-Za-z0-9_./-]+")
MAX_CONFIG = 1024 * 1024
HEALTH = ('import json,urllib.request; assert json.load(urllib.request.urlopen('
          '"http://127.0.0.1:8080/health",timeout=3))["status"]=="ok"')
SUPPORT = ('import backup_status as b; assert b.HISTORY_LIMIT>=256 and '
           'callable(b.summarize_history); import recovery_status as r; assert callable(r.read_recovery_status); import external_backup_status as e; assert callable(e.read_external_status); import dr_status as d; assert callable(d.read_dr_status)')
VERIFY_STATUS = ('import os,backup_status as b; s=b.read_backup_status(); '
                 'assert os.getuid()==10001 and s["integrity"]=="verified" and '
                 'not s["error"] and s["next_scheduled_at"]>0; '
                 'import recovery_status as r; t=r.read_recovery_status(); '
                 'assert t["health"] in ("ok","running") and t["next_at"]>0 and t["last"]["status"]=="ok" and t["last"]["tables"]>0; '
                 'import external_backup_status as e; assert e.read_external_status()["observation"]=="current"; '
                 'import dr_status as d; assert d.read_dr_status()["health"] not in ("not_configured","monitor_stale")')


class InstallError(Exception):
    pass


def overlap(a, b):
    return a == b or a in b.parents or b in a.parents


def trusted_path(path):
    path = Path(path)
    if not SAFE_PATH.fullmatch(str(path)) or path.resolve() != path:
        raise InstallError("unsafe_or_noncanonical_path")
    # Reject writable or non-owned ancestors before using a root-controlled path.
    for p in (path, *path.parents):
        try:
            info = p.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise InstallError("untrusted_path")
    return path


def ensure_directory(path, mode):
    path = trusted_path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.mkdir(mode=mode)
    except FileExistsError:
        pass
    else:
        # umask 077 is intentional; only newly created dedicated directories
        # are explicitly made traversable when the read-only export needs it.
        path.chmod(mode)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != mode:
        raise InstallError("unexpected_directory_permissions")
    return path


def read_file(path, optional=False):
    trusted_path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_CONFIG
                or info.st_uid != os.geteuid() or info.st_mode & 0o022):
            raise InstallError("unsafe_configuration_file")
        data = f.read(MAX_CONFIG + 1)
        if len(data) > MAX_CONFIG:
            raise InstallError("configuration_too_large")
        return data


def atomic_write(path, data, mode):
    old = read_file(path, optional=True)
    if old == data and stat.S_IMODE(path.stat().st_mode) == mode:
        return False
    fd, temporary = tempfile.mkstemp(prefix=".gw-install-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            os.fchmod(file.fileno(), mode)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
        return True
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def exclusive(path):
    trusted_path(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise InstallError("unsafe_lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise InstallError("installer_or_updater_busy") from exc
        yield
    finally:
        os.close(fd)


def env_lines(raw):
    """Conservative single-line dotenv parser; preserve all unmanaged bytes."""
    try:
        text = (raw or b"").decode("utf-8")
    except UnicodeError as exc:
        raise InstallError("unsupported_env_syntax") from exc
    entries = {}
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.fullmatch(r"[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*(.*)", stripped)
        if not match:
            raise InstallError("unsupported_env_syntax")
        key, value = match.groups()
        # Multiline or ambiguous quoting is refused, never rewritten.
        if value.startswith(("'", '"')):
            quote = value[0]
            pattern = r"^" + quote + r"((?:\\.|[^" + quote + r"\\])*)" + quote + r"(?:[ \t]+#.*)?$"
            quoted = re.fullmatch(pattern, value)
            if not quoted:
                raise InstallError("unsupported_env_syntax")
            value = quoted.group(1)
        else:
            value = re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()
        if key in entries:
            raise InstallError("duplicate_env_key")
        entries[key] = (i, value)
    return lines, entries


def set_env(raw, changes, replace_keys=()):
    lines, entries = env_lines(raw)
    for key, value in changes.items():
        if key in entries:
            index, old = entries[key]
            if old == value:
                continue
            if key not in replace_keys:
                raise InstallError("conflicting_existing_configuration")
            lines[index] = key + "=" + value + "\n"
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(key + "=" + value + "\n")
    return "".join(lines).encode("utf-8")


def host_environment(raw, values):
    _, entries = env_lines(raw)
    if set(entries) - set(values):
        raise InstallError("unsupported_backup_environment")
    # systemd EnvironmentFile is not shell/Compose dotenv syntax.
    # Require exact plain assignments for existing managed values.
    for line in (raw or b"").decode("utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0]
            if key not in values or line != key + "=" + entries[key][1]:
                raise InstallError("unsupported_backup_environment")
    return set_env(raw, values)


def compose_env(raw, files, checkout, project, public):
    _, entries = env_lines(raw)
    if "COMPOSE_PATH_SEPARATOR" in entries and entries["COMPOSE_PATH_SEPARATOR"][1] != ":":
        raise InstallError("unsupported_compose_path_separator")
    if any(key in entries for key in ("COMPOSE_ENV_FILES", "COMPOSE_DISABLE_ENV_FILE", "DOCKER_HOST", "DOCKER_CONTEXT")):
        raise InstallError("unsupported_compose_environment")
    paths = []
    for value in files:
        p = trusted_path(Path(value) if Path(value).is_absolute() else checkout / value)
        if checkout not in p.parents or not p.is_file():
            raise InstallError("unsupported_compose_file")
        paths.append(str(p.relative_to(checkout)))
    if not paths or len(paths) != len(set(paths)):
        raise InstallError("invalid_compose_file_list")
    if OVERRIDE not in paths:
        paths.append(OVERRIDE)
    # The existing active config is compared semantically before committing this change.
    return set_env(raw, {"COMPOSE_FILE": ":".join(paths),
                         "COMPOSE_PROJECT_NAME": project,
                         "GUILDWATCH_BACKUP_STATUS_DIRECTORY": str(public)},
                   replace_keys=("COMPOSE_FILE",))


def expected_mount(mount, public):
    # Older Compose JSON serializers omit false boolean fields. The source
    # directory is independently created and validated before the mount is used.
    # Reject an explicitly enabled create_host_path and all extra bind options.
    bind = mount.get("bind", {})
    return (mount.get("type") == "bind" and mount.get("source") == str(public)
            and mount.get("target") == TARGET and mount.get("read_only") is True
            and isinstance(bind, dict)
            and set(bind) <= {"create_host_path"}
            and bind.get("create_host_path", False) is False)


def without_status(config, private, public, required):
    clean = copy.deepcopy(config)
    found = 0
    for name, service in clean["services"].items():
        volumes = service.get("volumes", [])
        keep = []
        for mount in volumes:
            if mount.get("target") == TARGET:
                if name != "guildwatch" or not expected_mount(mount, public):
                    raise InstallError("unsafe_status_mount")
                found += 1
                continue
            if mount.get("type") == "bind":
                source = Path(mount["source"]).resolve()
                if overlap(source, private) or overlap(source, public):
                    raise InstallError("backup_directory_exposed")
            keep.append(mount)
        if "volumes" in service:
            service["volumes"] = sorted(keep, key=lambda m: m["target"])
    if found > 1 or (required and found != 1):
        raise InstallError("missing_or_duplicate_status_mount")
    return clean


def validate_configs(before, after, private, public, project):
    if before.get("name") != project or after.get("name") != project:
        raise InstallError("wrong_compose_project")
    if without_status(before, private, public, False) != without_status(after, private, public, True):
        raise InstallError("unexpected_compose_configuration_change")


def validate_declared_storage(config, private, public, config_dir, lib, updater=None, docker_root=None):
    protected = (private, public, config_dir, lib) + tuple(p for p in (updater, docker_root) if p is not None)
    def protected_source(source):
        if not isinstance(source, str) or not Path(source).is_absolute():
            raise InstallError("unresolved_storage_source")
        if any(overlap(Path(source).resolve(), path) for path in protected):
            raise InstallError("backup_configuration_exposed")
    for volume in config.get("volumes", {}).values():
        # A local named volume with driver_opts can hide a host bind mount.
        if volume.get("driver", "local") != "local" or volume.get("driver_opts"):
            raise InstallError("custom_volume_driver_requires_review")
    for group in ("configs", "secrets"):
        for item in config.get(group, {}).values():
            if item.get("file"):
                protected_source(item["file"])
    for name, service in config["services"].items():
        if (service.get("privileged") or service.get("pid") == "host"
                or service.get("devices") or service.get("volumes_from")
                or set(service.get("cap_add", [])) & {"ALL", "SYS_ADMIN", "SYS_PTRACE", "DAC_READ_SEARCH"}):
            raise InstallError("unsafe_container_privileges")
        for mount in service.get("volumes", []):
            target = Path(mount["target"])
            if overlap(target, Path(TARGET)) and not (name == "guildwatch" and expected_mount(mount, public)):
                raise InstallError("unsafe_status_mount")
            if mount.get("type") == "bind" and mount.get("target") != TARGET:
                protected_source(mount["source"])
                if overlap(Path(mount["source"]).resolve(), Path("/var/run/docker.sock").resolve()):
                    raise InstallError("unsafe_docker_socket_mount")
        for item in service.get("env_file", []):
            protected_source(item["path"] if isinstance(item, dict) else item)


class Installer:
    def __init__(self, checkout, project, private, public, updater,
                 config_dir=Path("/etc/guildwatch"), lib=Path("/usr/local/lib/guildwatch-backup"),
                 units=Path("/etc/systemd/system")):
        self.checkout = trusted_path(checkout)
        self.project = project
        self.private = trusted_path(private)
        self.public = trusted_path(public)
        self.updater = trusted_path(updater)
        self.config_dir, self.lib, self.units = map(trusted_path, (config_dir, lib, units))
        locations = (self.checkout, self.private, self.public, self.updater,
                     self.config_dir, self.lib, self.units)
        if any(overlap(a, b) for i, a in enumerate(locations) for b in locations[i+1:]):
            raise InstallError("overlapping_installation_directories")
        self.envfile = self.checkout / ".env"
        # Match the root systemd service's normal local Docker context.
        self.env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                    "HOME": pwd.getpwuid(os.geteuid()).pw_dir, "LANG": "C.UTF-8"}
        self.stage = "preflight"
        self.docker_root = None

    def run(self, args, check=True, timeout=60):
        # Never echo command output (Compose config can contain credentials).
        result = subprocess.run(args, cwd=self.checkout, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=timeout, text=True)
        if check and result.returncode:
            raise InstallError(self.stage + "_failed")
        return result

    def compose(self, *args, candidate=None, check=True, timeout=60):
        command = ["docker", "compose", "--profile", "discord"]
        if candidate is not None:
            command += ["--env-file", str(candidate)]
        return self.run(command + list(args), check=check, timeout=timeout)

    def systemctl(self, *args, check=True, timeout=60):
        return self.run(["systemctl", *args], check=check, timeout=timeout)

    def container(self, service):
        ids = self.compose("ps", "--status", "running", "-q", service).stdout.split()
        if len(ids) != 1 or not re.fullmatch(r"[a-f0-9]{12,64}", ids[0]):
            raise InstallError("expected_one_running_" + service)
        info = json.loads(self.run(["docker", "inspect", ids[0]]).stdout)[0]
        labels = info["Config"]["Labels"]
        if (labels.get("com.docker.compose.project") != self.project
                or labels.get("com.docker.compose.service") != service
                or labels.get("com.docker.compose.project.working_dir") != str(self.checkout)
                or not info["State"]["Running"]):
            raise InstallError("wrong_running_deployment")
        return info

    def validate_live_storage(self, web, pg):
        # Include stopped containers, orphans and optional-profile containers
        # belonging to this project, not just the two required services.
        ids = self.run(["docker", "ps", "-aq", "--filter",
                        "label=com.docker.compose.project=" + self.project]).stdout.split()
        if not all(re.fullmatch(r"[a-f0-9]{12,64}", cid) for cid in ids):
            raise InstallError("invalid_container_id")
        if not all(any(info["Id"].startswith(cid) for cid in ids) for info in (web, pg)):
            raise InstallError("incomplete_running_deployment")
        volumes = set()
        for cid in ids:
            info = json.loads(self.run(["docker", "inspect", cid]).stdout)[0]
            labels = info["Config"]["Labels"]
            if labels.get("com.docker.compose.project") != self.project or not info["Id"].startswith(cid):
                raise InstallError("wrong_running_deployment")
            host = info.get("HostConfig", {})
            if (host.get("Privileged") or host.get("PidMode") == "host" or host.get("Devices")
                    or set(host.get("CapAdd") or []) & {"ALL", "SYS_ADMIN", "SYS_PTRACE", "DAC_READ_SEARCH"}):
                raise InstallError("unsafe_container_privileges")
            for mount in info.get("Mounts", []):
                destination = Path(mount["Destination"])
                if overlap(destination, Path(TARGET)):
                    if info["Id"] != web["Id"] or destination != Path(TARGET) or not self.mount_present(info):
                        raise InstallError("unsafe_running_status_mount")
                    continue
                source = Path(mount["Source"]).resolve() if mount.get("Source") else None
                if source and any(overlap(source, path) for path in (self.private, self.public, self.config_dir, self.lib, self.updater)):
                    raise InstallError("backup_directory_exposed")
                if mount.get("Type") == "bind" and source:
                    if overlap(source, Path("/var/run/docker.sock").resolve()):
                        raise InstallError("unsafe_docker_socket_mount")
                    if self.docker_root is not None and overlap(source, self.docker_root):
                        raise InstallError("backup_directory_exposed")
                if mount.get("Type") == "volume":
                    if not mount.get("Name"):
                        raise InstallError("unresolved_volume")
                    volumes.add(mount["Name"])
        for name in sorted(volumes):
            info = json.loads(self.run(["docker", "volume", "inspect", name]).stdout)[0]
            if info.get("Name") != name or info.get("Driver") != "local" or info.get("Options"):
                raise InstallError("custom_volume_driver_requires_review")

    def image_matches(self, info, config):
        tag = config["services"]["guildwatch"].get("image") or self.project + "-guildwatch"
        current = self.run(["docker", "image", "inspect", "--format", "{{.Id}}", tag]).stdout.strip()
        if current != info["Image"]:
            raise InstallError("local_image_does_not_match_running_web")

    def mount_present(self, info):
        matches = [m for m in info.get("Mounts", []) if m.get("Destination") == TARGET]
        if not matches:
            return False
        if (len(matches) != 1 or matches[0].get("Type") != "bind"
                or matches[0].get("Source") != str(self.public) or matches[0].get("RW") is not False):
            raise InstallError("unsafe_running_status_mount")
        return True

    def healthy(self):
        for _ in range(20):
            if self.compose("exec", "-T", "guildwatch", "python", "-c", HEALTH,
                            check=False, timeout=15).returncode == 0:
                return
            time.sleep(2)
        raise InstallError("web_health_failed")

    def install(self):
        ensure_directory(self.config_dir, 0o700)
        ensure_directory(self.updater, 0o700)
        with exclusive(self.config_dir / ".backup-installer.lock"), exclusive(self.updater / "lock"):
            return self.install_locked()

    def install_locked(self):
        self.stage = "preflight"
        if self.run(["docker", "context", "show"]).stdout.strip() != "default":
            raise InstallError("nondefault_docker_context")
        # Protect the daemon's actual data-root as well as dedicated backup
        # and updater paths; an arbitrary bind of it exposes volume contents.
        root = Path(self.run(["docker", "info", "--format", "{{.DockerRootDir}}"]).stdout.strip())
        if not root.is_absolute() or root == Path("/"):
            raise InstallError("unresolved_docker_data_root")
        self.docker_root = root.resolve()
        self.systemctl("show", "--property=Version")
        self.run(["/usr/bin/python3", "-c", "import sys; assert sys.version_info >= (3, 11)"])
        raw = read_file(self.envfile, optional=True)
        before = json.loads(self.compose("config", "--format", "json").stdout)
        if before.get("name") != self.project:
            raise InstallError("wrong_compose_project")
        web = self.container("guildwatch")
        pg = self.container("postgres")
        if pg["State"].get("Health", {}).get("Status") != "healthy":
            raise InstallError("postgres_not_healthy")
        self.image_matches(web, before)
        config_hash = self.compose("config", "--hash", "guildwatch").stdout.split()
        if (len(config_hash) != 2 or config_hash[0] != "guildwatch"
                or config_hash[1] != web["Config"]["Labels"].get("com.docker.compose.config-hash")):
            raise InstallError("running_web_config_differs_from_checkout")
        self.compose("exec", "-T", "guildwatch", "python", "-c", SUPPORT)
        self.healthy()
        mounted = self.mount_present(web)
        validate_declared_storage(before, self.private, self.public, self.config_dir, self.lib, self.updater, self.docker_root)
        self.validate_live_storage(web, pg)
        labels = web["Config"]["Labels"]
        # Explicit COMPOSE_FILE entries take precedence. Otherwise preserve
        # the file set recorded on the deployed container; config comparison
        # catches changes to automatic/default overrides.
        _, entries = env_lines(raw)
        files = (entries["COMPOSE_FILE"][1].split(":") if "COMPOSE_FILE" in entries
                 else labels.get("com.docker.compose.project.config_files", "").split(","))
        new_env = compose_env(raw, files, self.checkout, self.project, self.public)
        host_env = self.config_dir / "backup.env"
        old_host_env = read_file(host_env, optional=True)
        host_values = {"GUILDWATCH_BACKUP_CHECKOUT": str(self.checkout),
                       "GUILDWATCH_BACKUP_DIRECTORY": str(self.private),
                       "GUILDWATCH_BACKUP_STATUS_DIRECTORY": str(self.public),
                       "COMPOSE_PROJECT_NAME": self.project,
                       "GUILDWATCH_DR_UPDATER_DIRECTORY": str(self.updater)}
        new_host_env = host_environment(old_host_env, host_values)
        # Read and validate all installation sources before replacing anything.
        scripts = {name: read_file(self.checkout / path) for name, path in HOST_FILES.items()}
        unit_data = {name: read_file(self.checkout / "deploy/systemd" / name) for name in UNITS}
        read_file(self.checkout / OVERRIDE)
        ensure_directory(self.private, 0o700)
        ensure_directory(self.public, 0o755)
        if not (self.private / "backup-status.json").exists() and any(self.private.glob("guildwatch-*.dump")):
            raise InstallError("unmanaged_backup_collection")
        for p in self.public.iterdir():
            if p.name not in ("status.json", "recovery.json", "external.json", "dr.json"):
                raise InstallError("status_directory_not_dedicated")
            read_file(p)
        without_status(before, self.private, self.public, False)
        # Validate a candidate environment file without publishing it.
        self.stage = "compose_validation"
        fd, candidate = tempfile.mkstemp(prefix=".gw-install-", dir=self.checkout)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(new_env)
            after = json.loads(self.compose("config", "--format", "json", candidate=candidate).stdout)
            validate_configs(before, after, self.private, self.public, self.project)
            validate_declared_storage(after, self.private, self.public, self.config_dir, self.lib, self.updater, self.docker_root)
            self.image_matches(web, after)
        finally:
            os.unlink(candidate)
        self.stage = "host_installation"
        ensure_directory(self.lib, 0o755)
        # /etc/systemd/system already exists; don't alter unrelated permissions.
        if not self.units.is_dir():
            raise InstallError("systemd_unit_directory_missing")
        for p in (host_env, *(self.lib / n for n in HOST_FILES), *(self.units / n for n in UNITS)):
            read_file(p, optional=True)
        for name, data in unit_data.items():
            existing = read_file(self.units / name, optional=True)
            if existing is not None and existing != data:
                raise InstallError("custom_systemd_unit_requires_review")
        changed = atomic_write(host_env, new_host_env, 0o600)
        for name, data in scripts.items():
            changed |= atomic_write(self.lib / name, data, 0o644 if name.endswith("_status.py") or name == "restic_transport.py" else 0o755)
        for name, data in unit_data.items():
            changed |= atomic_write(self.units / name, data, 0o644)
        # Reload even on reruns after a previously interrupted installation.
        self.systemctl("daemon-reload")
        for name in UNITS:
            if self.systemctl("show", "--property=DropInPaths", "--value", name).stdout.strip():
                raise InstallError("custom_systemd_dropin_requires_review")
            if self.systemctl("show", "--property=FragmentPath", "--value", name).stdout.strip() != str(self.units / name):
                raise InstallError("unexpected_systemd_unit_path")
        self.stage = "initial_backup"
        # A healthy existing backup must not trigger an extra dump on reruns.
        local_check = self.run(["/usr/bin/python3", str(self.lib / "scheduled-postgres-backup.py"),
                                "check", "--directory", str(self.private)], check=False, timeout=600)
        if local_check.returncode:
            self.systemctl("start", "guildwatch-backup.service", timeout=2500)
        # Replace any prior observation with the sanitized projection before mounting.
        self.stage = "initial_monitor"
        self.systemctl("start", "guildwatch-backup-monitor.service", timeout=650)
        self.stage = "initial_recovery"
        recovery_check = self.run(["/usr/bin/python3", str(self.lib / "scheduled-postgres-recovery.py"),
                                   "local-check", "--directory", str(self.private)], check=False, timeout=60)
        if recovery_check.returncode:
            self.systemctl("start", "guildwatch-recovery.service", timeout=2500)
        self.run(["/usr/bin/python3", str(self.lib / "scheduled-postgres-recovery.py"),
                  "prepare-status", "--directory", str(self.private), "--status-directory", str(self.public)])
        self.stage = "external_status_preparation"
        self.run(["/usr/bin/python3", str(self.lib / "external-postgres-backup.py"),
                  "prepare-status", "--directory", str(self.private), "--status-directory", str(self.public),
                  "--config-directory", str(self.config_dir)])
        self.stage = "dr_status_preparation"
        self.run(["/usr/bin/python3", str(self.lib / "disaster-recovery.py"),
                  "prepare-status", "--directory", str(self.private), "--status-directory", str(self.public),
                  "--config-directory", str(self.config_dir)])
        self.stage = "web_configuration"
        old_mode = stat.S_IMODE(self.envfile.stat().st_mode) if raw is not None else 0o600
        env_changed = atomic_write(self.envfile, new_env, 0o600)
        try:
            if not mounted:
                self.compose("up", "-d", "--no-build", "--pull", "never", "--no-deps", "guildwatch", timeout=180)
            running = self.container("guildwatch")
            if running["Image"] != web["Image"] or not self.mount_present(running):
                raise InstallError("unexpected_web_recreation")
            if self.container("postgres")["Id"] != pg["Id"]:
                raise InstallError("postgres_container_changed")
            self.validate_live_storage(running, pg)
            self.healthy()
        except (InstallError, OSError, ValueError, KeyError, subprocess.SubprocessError):
            if env_changed:
                # Restore only the previous environment and web configuration.
                # Never restore, stop or recreate PostgreSQL or delete archives.
                if raw is None:
                    self.envfile.unlink()
                    sync_directory(self.checkout)
                else:
                    atomic_write(self.envfile, raw, old_mode)
                self.compose("up", "-d", "--no-build", "--pull", "never", "--no-deps", "guildwatch",
                             check=False, timeout=180)
            raise InstallError("web_configuration_failed_review_required")
        self.stage = "timer_activation"
        self.systemctl("enable", "--now", *TIMERS)
        self.systemctl("start", "guildwatch-backup-monitor.service", timeout=650)
        self.systemctl("start", "guildwatch-recovery-monitor.service", timeout=90)
        for timer in TIMERS:
            self.systemctl("is-active", "--quiet", timer)
            self.systemctl("is-enabled", "--quiet", timer)
        try:
            dr_healthy = self.systemctl("start", "guildwatch-dr-monitor.service", check=False, timeout=90).returncode == 0
        except (OSError, subprocess.SubprocessError):
            dr_healthy = False
        # Optional external failures must not invalidate local backup installation.
        try:
            external_healthy = self.systemctl("start", "guildwatch-backup-alerts.service", check=False, timeout=120).returncode == 0
        except (OSError, subprocess.SubprocessError):
            external_healthy = False
        self.stage = "status_verification"
        self.compose("exec", "-T", "guildwatch", "python", "-c", VERIFY_STATUS)
        return {"status": "ok", "host_files_changed": bool(changed),
                "compose_environment_changed": env_changed, "initial_backup_created": bool(local_check.returncode),
                "web_recreated": not mounted, "initial_recovery_run": bool(recovery_check.returncode),
                "external_monitor_healthy": external_healthy, "dr_monitor_healthy": dr_healthy}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="existing Compose project name")
    parser.add_argument("--backup-directory", type=Path, default=Path("/var/backups/guildwatch/scheduled"))
    parser.add_argument("--status-directory", type=Path, default=Path("/var/lib/guildwatch-backup-status"))
    parser.add_argument("--updater-state-directory", type=Path, default=Path("/var/lib/guildsync-auto-update"))
    parser.add_argument("--apply", action="store_true", required=True,
                        help="explicitly authorize host installation and web-only recreation")
    args = parser.parse_args(argv)
    if os.geteuid() != 0 or sys.version_info < (3, 11) or not PROJECT.fullmatch(args.project):
        parser.error("requires root, Python 3.11+ and a valid existing Compose project")
    os.umask(0o077)
    installer = None
    try:
        installer = Installer(Path(__file__).resolve().parents[1], args.project,
                              args.backup_directory, args.status_directory, args.updater_state_directory)
        print(json.dumps(installer.install(), sort_keys=True))
    except (InstallError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "failed", "stage": installer.stage if installer else "preflight",
                          "reason": str(exc) if isinstance(exc, InstallError) else type(exc).__name__}),
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
