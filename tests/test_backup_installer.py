import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("backup_installer", ROOT / "scripts/install-postgres-backup.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        old_umask = os.umask(0o077)
        self.addCleanup(os.umask, old_umask)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        # The real CLI requires root-owned ancestors. CI fixtures live in /tmp.
        # Replace just that precondition, not file or mount checks.
        self.trust = patch.object(installer, "trusted_path", side_effect=lambda p: Path(p))
        self.trust.start()
        self.addCleanup(self.trust.stop)
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / "scripts").mkdir()
        for source in installer.HOST_FILES.values():
            (self.checkout / source).write_text("# fixture\n")
        (self.checkout / "deploy/systemd").mkdir(parents=True)
        for name in installer.UNITS:
            (self.checkout / "deploy/systemd" / name).write_text("# fixture\n")
        (self.checkout / installer.OVERRIDE).write_text("# fixture\n")
        (self.checkout / "compose.yaml").write_text("# fixture\n")
        (self.checkout / "custom.yaml").write_text("# fixture\n")
        self.raw = b"# keep this comment\nAPP_SETTING='fixture value'\nCOMPOSE_FILE=compose.yaml:custom.yaml\n"
        (self.checkout / ".env").write_bytes(self.raw)
        self.private = self.root / "private"
        self.public = self.root / "public"
        self.units = self.root / "units"
        self.units.mkdir()
        self.i = installer.Installer(self.checkout, "guildwatch", self.private, self.public,
                                      self.root / "updater", self.root / "etc", self.root / "lib", self.units)
        self.before = {"name": "guildwatch", "services": {
            "guildwatch": {"volumes": [{"type": "volume", "source": "assets", "target": "/data"}]},
            "postgres": {"volumes": [{"type": "volume", "source": "pgdata", "target": "/var/lib/postgresql/data"}]}
        }}
        self.after = copy.deepcopy(self.before)
        self.mount = {"type": "bind", "source": str(self.public), "target": installer.TARGET,
                      "read_only": True, "bind": {"create_host_path": False}}
        self.after["services"]["guildwatch"]["volumes"].append(self.mount)
        self.mounted = False
        self.backup_valid = False
        self.recovery_valid = False
        self.fail_recovery = False
        self.fail_external = False
        self.fail_up = False
        self.bad_config = False
        self.calls = []
        self.other_mounts = []
        self.volume_options = None
        self.other_id = "d"*64
        self.web_id = "a"*64
        self.pg_id = "b"*64
        self.image = "sha256:" + "c"*64
        self.run_patch = patch.object(self.i, "run", side_effect=self.fake_run)
        self.run_patch.start()
        self.addCleanup(self.run_patch.stop)

    def fake_run(self, args, check=True, timeout=60):
        self.calls.append(args)
        code, output = 0, ""
        if args[:3] == ["docker", "context", "show"]:
            output = "default\n"
        elif args[:2] == ["docker", "info"]:
            output = str(self.root / "docker-data") + "\n"
        elif args[:3] == ["docker", "ps", "-aq"]:
            output = "\n".join((self.web_id,self.pg_id,self.other_id))+"\n"
        elif args[:3] == ["docker", "volume", "inspect"]:
            output = json.dumps([dict(Name=args[-1],Driver="local",Options=self.volume_options)])
        elif args[:2] == ["docker", "inspect"]:
            web = args[-1] == self.web_id
            output = json.dumps([{
                "Id": args[-1], "Image": self.image,
                "Config": {"Labels": {
                    "com.docker.compose.project": "guildwatch",
                    "com.docker.compose.config-hash": "fixture-hash",
                    "com.docker.compose.service": "guildwatch" if web else "postgres",
                    "com.docker.compose.project.working_dir": str(self.checkout),
                    "com.docker.compose.project.config_files": str(self.checkout / "compose.yaml")+","+str(self.checkout / "custom.yaml"),
                }},
                "State": {"Running": True, "Health": {"Status": "healthy"}},
                "Mounts": self.other_mounts if args[-1]==self.other_id else
                          ([{"Type":"bind","Source":str(self.public),"Destination":installer.TARGET,"RW":False}]
                           if web and self.mounted else []),
            }])
        elif args[:3] == ["docker", "image", "inspect"]:
            output = self.image
        elif args[:2] == ["docker", "compose"]:
            if "config" in args and "--hash" in args:
                output = "guildwatch fixture-hash\n"
            elif "config" in args:
                candidate = "--env-file" in args
                config = self.after if candidate or self.mounted else self.before
                if candidate and self.bad_config:
                    config = copy.deepcopy(config)
                    config["services"]["postgres"]["privileged"] = True
                output = json.dumps(config)
            elif "ps" in args:
                output = self.web_id if args[-1] == "guildwatch" else self.pg_id
            elif "up" in args:
                if self.fail_up:
                    self.fail_up = False
                    code = 1
                else:
                    self.mounted = installer.OVERRIDE in (self.checkout / ".env").read_text()
            elif "exec" in args:
                pass
            else:
                raise AssertionError(args)
        elif args[0] == "/usr/bin/python3":
            if "check" in args:
                code = 0 if self.backup_valid else 1
            elif "local-check" in args:
                code = 0 if self.recovery_valid else 1
        elif args[:3] == ["systemctl", "show", "--property=FragmentPath"]:
            output = str(self.units / args[-1]) + "\n"
        elif args[:3] == ["systemctl", "start", "guildwatch-backup.service"]:
            self.backup_valid = True
        elif args[:3] == ["systemctl", "start", "guildwatch-recovery.service"]:
            if self.fail_recovery:
                code = 1
            else:
                self.recovery_valid = True
        elif args[:3] == ["systemctl", "start", "guildwatch-backup-alerts.service"]:
            code = int(self.fail_external)
        elif args[0] != "systemctl":
            raise AssertionError(args)
        if code and check:
            raise installer.InstallError("fixture_command_failed")
        return SimpleNamespace(returncode=code, stdout=output)

    def count(self, prefix):
        return sum(args[:len(prefix)] == prefix for args in self.calls)

    def test_repeat_install_preserves_configuration_and_skips_dump_and_recreate(self):
        first = self.i.install()
        self.assertTrue(first["initial_backup_created"])
        self.assertTrue(first["initial_recovery_run"])
        self.assertTrue(all((self.i.lib / n).is_file() for n in installer.HOST_FILES))
        self.assertIn(["systemctl", "enable", "--now", *installer.TIMERS], self.calls)
        self.assertTrue(first["web_recreated"])
        env = (self.checkout / ".env").read_bytes()
        self.assertIn(b"# keep this comment\nAPP_SETTING='fixture value'\n", env)
        self.assertIn(b"COMPOSE_FILE=compose.yaml:custom.yaml:deploy/compose.backup-status.yaml\n", env)
        self.assertEqual((self.checkout / ".env").stat().st_mode & 0o777, 0o600)
        # Existing backup data and private state must remain untouched.
        archive = self.private / "existing.dump"
        archive.write_bytes(b"fixture")
        second = self.i.install()
        self.assertFalse(second["host_files_changed"])
        self.assertFalse(second["compose_environment_changed"])
        self.assertFalse(second["initial_backup_created"])
        self.assertFalse(second["initial_recovery_run"])
        self.assertEqual(self.count(["systemctl","start","guildwatch-recovery.service"]), 1)
        self.assertFalse(second["web_recreated"])
        self.assertEqual((self.checkout / ".env").read_bytes(), env)
        self.assertEqual(archive.read_bytes(), b"fixture")
        self.assertEqual(self.count(["systemctl","start","guildwatch-backup.service"]), 1)
        ups = [a for a in self.calls if a[:2] == ["docker","compose"] and "up" in a]
        self.assertEqual(len(ups), 1)
        self.assertEqual(ups[0][-7:], ["up","-d","--no-build","--pull","never","--no-deps","guildwatch"])
        self.assertFalse(any("down" in a or "build" in a or "pull" in a for a in self.calls))

    def test_config_change_fails_before_installing_or_recreating(self):
        self.bad_config = True
        with self.assertRaisesRegex(installer.InstallError, "unexpected_compose_configuration_change"):
            self.i.install()
        self.assertEqual((self.checkout / ".env").read_bytes(), self.raw)
        self.assertFalse((self.i.config_dir / "backup.env").exists())
        self.assertEqual(self.count(["systemctl","start","guildwatch-backup.service"]), 0)

    def test_failed_web_recreation_restores_original_env_and_preserves_backup(self):
        self.fail_up = True
        with self.assertRaisesRegex(installer.InstallError, "web_configuration_failed_review_required"):
            self.i.install()
        self.assertEqual((self.checkout / ".env").read_bytes(), self.raw)
        self.assertTrue(self.backup_valid)
        self.assertFalse(self.mounted)
        self.assertEqual(self.count(["systemctl","enable","--now"]), 0)

    def test_existing_backup_configuration_conflict_is_rejected(self):
        self.i.config_dir.mkdir(mode=0o700)
        env = self.i.config_dir / "backup.env"
        env.write_bytes(b"COMPOSE_PROJECT_NAME=other\n")
        with self.assertRaisesRegex(installer.InstallError, "conflicting_existing_configuration"):
            self.i.install()
        self.assertEqual(env.read_bytes(), b"COMPOSE_PROJECT_NAME=other\n")

    def test_refuse_unrelated_status_files_and_unmanaged_archives(self):
        installer.ensure_directory(self.public, 0o755)
        (self.public / "private.txt").write_text("fixture")
        with self.assertRaisesRegex(installer.InstallError, "status_directory_not_dedicated"):
            self.i.install()
        (self.public / "private.txt").unlink()
        (self.private / "guildwatch-20261215T000000Z-ABCDEFGH.dump").write_bytes(b"fixture")
        with self.assertRaisesRegex(installer.InstallError, "unmanaged_backup_collection"):
            self.i.install()
        self.assertEqual((self.checkout / ".env").read_bytes(), self.raw)

    def test_busy_updater_does_not_change_env(self):
        self.i.updater.mkdir(mode=0o700)
        with installer.exclusive(self.i.updater / "lock"):
            with self.assertRaisesRegex(installer.InstallError, "installer_or_updater_busy"):
                self.i.install()
        self.assertEqual((self.checkout / ".env").read_bytes(), self.raw)

    def test_compose_mount_safety(self):
        for mutation in (
            lambda c: c["services"]["guildwatch"]["volumes"][-1].update(read_only=False),
            lambda c: c["services"]["guildwatch"]["volumes"][-1].update(bind={"create_host_path":True}),
            lambda c: c["services"]["guildwatch"]["volumes"][-1].update(bind={"propagation":"rshared"}),
            lambda c: c["services"]["guildwatch"]["volumes"][-1].update(source=str(self.private)),
            lambda c: c["services"]["postgres"]["volumes"].append(copy.deepcopy(self.mount)),
            lambda c: c["services"]["guildwatch"]["volumes"].append(
                {"type":"bind","source":str(self.root),"target":"/host"}),
        ):
            candidate = copy.deepcopy(self.after)
            mutation(candidate)
            with self.assertRaises(installer.InstallError):
                installer.validate_configs(self.before, candidate, self.private, self.public, "guildwatch")

    def test_env_preservation_and_ambiguous_values(self):
        self.assertEqual(installer.set_env(b"A=one\n# note\n", {"B":"two"}),
                         b"A=one\n# note\nB=two\n")
        for raw in (b"A=one\nA=two\n", b"A='multi\nline'\n", b"unrecognized\n"):
            with self.assertRaises(installer.InstallError):
                installer.env_lines(raw)
        with self.assertRaises(installer.InstallError):
            installer.host_environment(b"COMPOSE_PROJECT_NAME=foo # comment\n",
                                       {"COMPOSE_PROJECT_NAME":"foo"})

    def test_real_path_precondition_rejects_symlink_and_writable_ancestor(self):
        self.trust.stop()
        try:
            alias = self.root / "alias"
            alias.symlink_to(self.checkout)
            with self.assertRaises(installer.InstallError):
                installer.trusted_path(alias)
            # Exercise the actual writable-ancestor condition independently
            # of whether the test runner's /tmp itself is writable.
            self.root.chmod(0o777)
            try:
                with self.assertRaises(installer.InstallError):
                    installer.trusted_path(self.checkout)
            finally:
                self.root.chmod(0o700)
        finally:
            self.trust.start()


    def test_existing_custom_unit_is_not_overwritten(self):
        unit = self.units / installer.UNITS[0]
        unit.write_text("# local customization\n")
        with self.assertRaisesRegex(installer.InstallError, "custom_systemd_unit_requires_review"):
            self.i.install()
        self.assertEqual(unit.read_text(), "# local customization\n")
        self.assertEqual((self.checkout / ".env").read_bytes(), self.raw)


    def test_normalized_compose_false_boolean_may_be_omitted(self):
        for bind in ({}, {"create_host_path": False}, None):
            candidate = copy.deepcopy(self.after)
            mount = candidate["services"]["guildwatch"]["volumes"][-1]
            if bind is None:
                mount.pop("bind")
            else:
                mount["bind"] = bind
            installer.validate_configs(self.before, candidate, self.private, self.public, "guildwatch")


    def test_initial_recovery_failure_preserves_backup_and_prevents_web_change(self):
        self.fail_recovery = True
        with self.assertRaises(installer.InstallError):
            self.i.install()
        self.assertTrue(self.backup_valid)
        self.assertEqual((self.checkout / ".env").read_bytes(), self.raw)
        self.assertEqual(self.count(["systemctl","enable","--now"]), 0)


    def test_optional_external_failure_does_not_break_local_installation(self):
        self.fail_external = True
        result=self.i.install()
        self.assertEqual(result["status"],"ok")
        self.assertFalse(result["external_monitor_healthy"])
        self.assertTrue(self.backup_valid)
        self.assertTrue(self.recovery_valid)
        self.assertIn(["systemctl","enable","--now",*installer.TIMERS],self.calls)

    def test_reject_config_directory_mount(self):
        self.before["services"]["guildwatch"]["volumes"].append(
            {"type":"bind","source":str(self.i.config_dir),"target":"/config","read_only":True})
        with self.assertRaisesRegex(installer.InstallError,"backup_configuration_exposed"):
            self.i.install()


    def test_existing_orphan_mount_rejected_before_installation(self):
        self.other_mounts=[dict(Type="bind",Source=str(self.private),Destination="/private",RW=False)]
        with self.assertRaisesRegex(installer.InstallError,"backup_directory_exposed"):
            self.i.install()
        self.assertEqual(self.count(["systemctl","start","guildwatch-backup.service"]),0)

    def test_bind_based_named_volume_rejected(self):
        self.other_mounts=[dict(Type="volume",Name="custom",Source="/var/lib/docker/volumes/custom/_data",Destination="/data")]
        self.volume_options={"type":"none","o":"bind","device":str(self.private)}
        with self.assertRaisesRegex(installer.InstallError,"custom_volume_driver_requires_review"):
            self.i.install()

    def test_declared_storage_rejects_secrets_and_status_parent(self):
        config=copy.deepcopy(self.before)
        config["secrets"]={"bad":{"file":str(self.i.config_dir/"restic.json")}}
        with self.assertRaisesRegex(installer.InstallError,"backup_configuration_exposed"):
            installer.validate_declared_storage(config,self.private,self.public,self.i.config_dir,self.i.lib)
        config=copy.deepcopy(self.before)
        config["services"]["guildwatch"]["volumes"].append(
            {"type":"volume","source":"assets","target":"/run"})
        with self.assertRaisesRegex(installer.InstallError,"unsafe_status_mount"):
            installer.validate_declared_storage(config,self.private,self.public,self.i.config_dir,self.i.lib)


    def test_dr_units_and_host_files_installed_without_activating_capture(self):
        result=self.i.install()
        self.assertTrue(result["dr_monitor_healthy"])
        self.assertTrue((self.i.lib/"disaster-recovery.py").is_file())
        self.assertTrue((self.i.lib/"dr_status.py").is_file())
        self.assertIn(["systemctl","start","guildwatch-dr-monitor.service"],self.calls)
        self.assertEqual(self.count(["systemctl","start","guildwatch-dr.service"]),0)


    def test_updater_and_docker_data_root_cannot_be_exposed(self):
        for source in (self.i.updater, self.i.updater/"backups", self.root/"docker-data"):
            with self.subTest(source=source):
                original = copy.deepcopy(self.before)
                self.before["services"]["guildwatch"]["volumes"].append(
                    {"type":"bind","source":str(source),"target":"/exposed","read_only":True})
                with self.assertRaisesRegex(installer.InstallError,"backup_configuration_exposed"):
                    self.i.install()
                self.before = original
                self.other_mounts = [dict(Type="bind",Source=str(source),Destination="/exposed",RW=False)]
                with self.assertRaisesRegex(installer.InstallError,"backup_directory_exposed"):
                    self.i.install()
                self.other_mounts = []
        self.assertEqual(self.count(["systemctl","start","guildwatch-backup.service"]),0)
