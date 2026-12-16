import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import dr_status

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("disaster_recovery",ROOT/"scripts/disaster-recovery.py")
dr=importlib.util.module_from_spec(spec)
spec.loader.exec_module(dr)


class DisasterRecoveryTests(unittest.TestCase):
    def setUp(self):
        old=os.umask(0o077)
        self.addCleanup(os.umask,old)
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.private=self.root/"private"
        self.config=self.root/"config"
        self.private.mkdir(mode=0o700)
        self.config.mkdir(mode=0o700)
        self.now=1800000000

    def archive(self,path,items):
        with tarfile.open(path,"w") as archive:
            for name,data in items.items():
                member=tarfile.TarInfo(name)
                member.size=len(data)
                member.mode=0o600
                archive.addfile(member,io.BytesIO(data))

    def fixture(self):
        capture=self.root/"capture"
        capture.mkdir(mode=0o700)
        (capture/"database.dump").write_bytes(b"fixture database")
        (capture/"db-admin").write_bytes(b"a"*64)
        (capture/"db-app").write_bytes(b"b"*64)
        self.archive(capture/"assets.tar",{"icons/a.png":b"fixture image","other.txt":b"fixture asset"})
        self.archive(capture/"configuration.tar",{"paths.json":b'{"file-0000":"/private/example.env"}',
                     "file-0000":b"PRIVATE=fixture-only"})
        self.archive(capture/"source.tar",{"app.py":b"fixture source"})
        image=b'{"fixture":"image-config"}'
        digest=hashlib.sha256(image).hexdigest()
        self.archive(capture/"images.tar",{digest+".json":image})
        dr.write_json(capture/"compose.json",{"services":{"guildwatch":{},"postgres":{}}})
        manifest=dict(schema=1,revision="a"*40,created=self.now,images={"guildwatch":"sha256:"+digest,"postgres":"sha256:"+digest},
                      files={name:dr.file_record(capture/name) for name in dr.REQUIRED})
        return capture,manifest

    def test_roundtrip_manifest_and_private_extract(self):
        capture,manifest=self.fixture()
        package=self.root/dr.FILENAME
        record=dr.pack(capture,manifest,package)
        self.assertEqual(record,dr.file_record(package))
        restored=self.root/"restored"
        restored.mkdir(mode=0o700)
        actual,assets,configs=dr.unpack(package,restored)
        self.assertEqual(actual,manifest)
        self.assertEqual(set(assets),{"icons","icons/a.png","other.txt"})
        self.assertEqual(dr.asset_count(assets),2)
        self.assertEqual(dr.scan_tar(restored/"assets-safe.tar",directories=True),assets)
        self.assertEqual((restored/"db-app").stat().st_mode&0o777,0o600)
        self.assertEqual((restored/"config-verified/file-0000").read_bytes(),b"PRIVATE=fixture-only")
        self.assertIn("paths.json",configs)
        self.assertFalse(Path("/private/example.env").exists())

    def test_traversal_links_duplicates_and_special_files(self):
        for i,name in enumerate(("../escape","/absolute","a/../escape","a//b")):
            path=self.root/f"bad-{i}.tar"
            self.archive(path,{name:b"bad"})
            with self.assertRaises(dr.DRError):
                dr.scan_tar(path)
        path=self.root/"link.tar"
        with tarfile.open(path,"w") as archive:
            member=tarfile.TarInfo("link")
            member.type=tarfile.SYMTYPE
            member.linkname="/etc/passwd"
            archive.addfile(member)
        with self.assertRaises(dr.DRError):
            dr.scan_tar(path)
        path=self.root/"duplicate.tar"
        with tarfile.open(path,"w") as archive:
            for _ in range(2):
                member=tarfile.TarInfo("same")
                member.size=1
                archive.addfile(member,io.BytesIO(b"x"))
        with self.assertRaises(dr.DRError):
            dr.scan_tar(path)

    def test_tampered_member_and_missing_image_rejected(self):
        capture,manifest=self.fixture()
        (capture/"db-app").write_bytes(b"c"*64)
        package=self.root/dr.FILENAME
        dr.pack(capture,manifest,package)
        restored=self.root/"restored"
        restored.mkdir(mode=0o700)
        with self.assertRaises(dr.DRError):
            dr.unpack(package,restored)
        with self.assertRaises(dr.DRError):
            dr.verify_images(capture/"images.tar",{"sha256:"+"f"*64})

    def test_root_only_explicit_configuration(self):
        self.assertIsNone(dr.settings(self.config))
        dr.external.save(self.config,"dr.json",{"enabled":True,"extra_files":["/etc/example.conf"]})
        self.assertTrue(dr.settings(self.config)["enabled"])
        (self.config/"dr.json").chmod(0o644)
        with self.assertRaises(dr.backup.BackupError):
            dr.settings(self.config)
        (self.config/"dr.json").chmod(0o600)
        dr.external.save(self.config,"dr.json",{"enabled":True,"extra_files":["relative"]})
        with self.assertRaises(dr.DRError):
            dr.settings(self.config)

    def test_restic_key_not_captured(self):
        checkout=self.root/"checkout"
        checkout.mkdir(mode=0o700)
        compose=checkout/"compose.yaml"
        compose.write_text("fixture")
        updater=self.root/"updater"
        updater.mkdir(mode=0o700)
        (self.config/"restic.json").write_text("private encryption secret")
        with self.assertRaises(dr.DRError):
            dr.capture_config(checkout,self.config,updater,{"services":{}},
                {"com.docker.compose.project.config_files":str(compose)},[str(self.config/"restic.json")],
                self.root/"config.tar")

    def test_cleanup_rejects_foreign_container_marker(self):
        dr.external.save(self.private,".dr-containers.json",["production-web","production-db"])
        with patch.object(dr,"remove_container") as remove:
            with self.assertRaises(dr.DRError):
                dr.cleanup(self.private)
            remove.assert_not_called()

    def test_disabled_no_capture_and_monitor_status(self):
        with patch.object(dr,"capture") as capture:
            self.assertEqual(dr.run(self.private,self.root,"fixture",self.config,self.root,None,None),{"status":"disabled"})
            capture.assert_not_called()
        result=dr.observe(self.private,self.config,self.now)
        self.assertEqual(result["health"],"disabled")
        self.assertTrue(dr_status.valid(result,self.now))

    def test_status_credential_rotation_and_interrupted(self):
        opts={"enabled":True,"extra_files":[]}
        conf={"repository":"rest:https://example.test/backup/","password":"fixture",
              "username":"fixture","server_password":"fixture"}
        dr.external.save(self.config,"dr.json",opts)
        dr.external.save(self.config,"restic.json",conf)
        success=dict(snapshot="a"*64,created=self.now-100,verified=self.now-50,bytes=1000,
                     sha256="b"*64,assets=2,tables=79,duration_ms=1000)
        state=dict(schema=1,identity=dr.identity(conf,opts),attempt_at=self.now-100,status="ok",error="",success=success)
        dr.external.save(self.private,dr.STATE,state)
        with patch.object(dr.external,"active",return_value=True):
            result=dr.observe(self.private,self.config,self.now)
            self.assertEqual(result["health"],"ok")
            self.assertNotIn("snapshot",result)
            self.assertNotIn("sha256",result)
            state["status"]="running"
            state["attempt_at"]=self.now
            dr.external.save(self.private,dr.STATE,state)
            with dr.external.lock(self.private,dr.LOCK):
                self.assertEqual(dr.observe(self.private,self.config,self.now)["health"],"running")
            with patch.object(dr.time,"time",return_value=self.now-60):
                interrupted=dr.observe(self.private,self.config,self.now)
            self.assertEqual(interrupted["health"],"failed")
            self.assertEqual(interrupted["error"],"interrupted")
            self.assertTrue(dr_status.valid(interrupted,self.now))
            # A normal completion between the initial read and the lock
            # probe must not be reported as an interrupted operation.
            def completed_during_probe(*args):
                dr.external.save(self.private,dr.STATE,dict(state,status="ok"))
                return False
            with patch.object(dr.backup,"operation_running",side_effect=completed_during_probe):
                observed=dr.observe(self.private,self.config,self.now)
            self.assertEqual(observed["health"],"not_run")
            self.assertEqual(observed["error"],"")
            self.assertEqual(dr.observe(self.private,self.config,self.now)["health"],"ok")
            dr.external.save(self.config,"restic.json",dict(conf,password="new fixture"))
            self.assertEqual(dr.observe(self.private,self.config,self.now)["health"],"not_run")

    def test_status_allowlist_and_staleness(self):
        path=self.root/"dr.json"
        value=dict(dr_status.blank(),checked_at=self.now,health="ok",created=self.now-100,
                   verified=self.now-50,archive_bytes=123,tables=79,assets=2,duration_ms=100)
        dr.write_json(path,value)
        self.assertEqual(dr_status.read_dr_status(self.now,path)["health"],"ok")
        self.assertEqual(dr_status.read_dr_status(self.now+1201,path)["health"],"monitor_stale")
        path.write_text(json.dumps(dict(value,private_key="fixture")))
        self.assertEqual(dr_status.read_dr_status(self.now,path)["health"],"invalid")


    def test_asset_directory_preserved_and_file_parent_rejected(self):
        path=self.root/"directories.tar"
        with tarfile.open(path,"w") as archive:
            directory=tarfile.TarInfo("empty")
            directory.type=tarfile.DIRTYPE
            archive.addfile(directory)
        self.assertEqual(dr.scan_tar(path,directories=True),{"empty":{"directory":True}})
        self.assertEqual(dr.asset_count(dr.scan_tar(path,directories=True)),0)
        path=self.root/"collision.tar"
        self.archive(path,{"file":b"x","file/child":b"y"})
        with self.assertRaises(dr.DRError):
            dr.scan_tar(path,directories=True)

    def test_command_diagnostics_do_not_expose_arguments(self):
        import contextlib
        import subprocess
        output=io.StringIO()
        with patch.object(dr,"_command",side_effect=subprocess.CalledProcessError(1,["private-token"])):
            with contextlib.redirect_stderr(output), self.assertRaises(subprocess.CalledProcessError):
                dr.command(["docker","exec","private-container","psql","private-token"])
        self.assertIn('"dr_operation": "psql"',output.getvalue())
        self.assertNotIn("private-token",output.getvalue())
        self.assertNotIn("private-container",output.getvalue())


    def test_tar_end_marker_and_hidden_headers_rejected(self):
        path=self.root/"tail.tar"
        self.archive(path,{"one":b"x"})
        raw=path.read_bytes()
        path.write_bytes(raw[:1024]+b"x"*512+raw[1536:])
        with self.assertRaises(dr.DRError):
            dr.scan_tar(path)
        path.write_bytes(raw[:1024])
        with self.assertRaises(dr.DRError):
            dr.scan_tar(path)
        # Oversized PAX metadata does not reach tarfile's allocating parser.
        with tarfile.open(path,"w") as archive:
            member=tarfile.TarInfo("one")
            member.pax_headers={"comment":"x"*(dr.MAX_TAR_METADATA+1)}
            member.size=1
            archive.addfile(member,io.BytesIO(b"x"))
        with self.assertRaises(dr.DRError):
            dr.scan_tar(path)
        # Ordinary PAX metadata and long paths remain supported.
        long_name="a"*120+"/file"
        self.archive(path.parent/"long.tar",{long_name:b"x"})
        self.assertIn(long_name,dr.scan_tar(path.parent/"long.tar",directories=True))

    def test_fake_image_config_basename_rejected(self):
        data=b'{"fixture":true}'
        digest=hashlib.sha256(data).hexdigest()
        path=self.root/"bad-image.tar"
        self.archive(path,{"unrelated/"+digest+".json":data})
        with self.assertRaises(dr.DRError):
            dr.verify_images(path,{"sha256:"+digest})

    def test_password_authentication_requires_negative_control(self):
        import subprocess
        password="a"*64
        with patch.object(dr,"_command",return_value=b"guildwatch") as negative, patch.object(dr,"command") as positive:
            with self.assertRaises(dr.DRError):
                dr.verify_role_password("b"*64,"guildwatch",password)
            positive.assert_not_called()
            self.assertNotEqual(negative.call_args.kwargs["extra_env"]["PGPASSWORD"],password)
        with patch.object(dr,"_command",side_effect=subprocess.CalledProcessError(2,["psql"])), patch.object(dr,"command",return_value=b"guildwatch") as positive:
            dr.verify_role_password("b"*64,"guildwatch",password,"172.22.0.2")
            self.assertEqual(positive.call_args.kwargs["extra_env"]["PGPASSWORD"],password)
            self.assertIn("172.22.0.2",positive.call_args.args[0])

    def test_source_database_host_requires_private_compose_network(self):
        model={"networks":{"database":{"name":"fixture_database","internal":True}}}
        pg={"NetworkSettings":{"Networks":{"fixture_database":{"IPAddress":"172.22.0.2"}}}}
        self.assertEqual(dr.source_db_host(model,pg),"172.22.0.2")
        pg["NetworkSettings"]["Networks"]["fixture_database"]["IPAddress"]="127.0.0.1"
        with self.assertRaises(dr.DRError):
            dr.source_db_host(model,pg)
        pg["NetworkSettings"]["Networks"]["fixture_database"]["IPAddress"]="172.22.0.2"
        model["networks"]["database"]["internal"]=False
        with self.assertRaises(dr.DRError):
            dr.source_db_host(model,pg)

    def test_unstable_diagnostics_are_allowlisted_and_redacted(self):
        import io
        from contextlib import redirect_stderr
        output=io.StringIO()
        with redirect_stderr(output), self.assertRaisesRegex(dr.DRError,"unstable"):
            dr.fail_unstable("assets")
        self.assertEqual(json.loads(output.getvalue()),{"dr_check":"unstable_assets"})
        output=io.StringIO()
        with redirect_stderr(output), self.assertRaisesRegex(dr.DRError,"configuration"):
            dr.fail_unstable("not-allowed")
        self.assertEqual(output.getvalue(),"")

    def test_bounded_small_command_output(self):
        import sys
        self.assertEqual(dr._command([sys.executable,"-c","print('fixture')"]),b"fixture\n")
        with self.assertRaises(dr.DRError):
            dr._command([sys.executable,"-c","import sys; sys.stdout.buffer.write(b'x'*(4*1024**2+1))"])

    def test_updater_state_other_than_public_key_not_captured(self):
        checkout=self.root/"checkout"
        checkout.mkdir(mode=0o700)
        compose=checkout/"compose.yaml"
        compose.write_text("fixture")
        updater=self.root/"updater"
        updater.mkdir(mode=0o700)
        (updater/"failed").write_text("private fixture")
        with self.assertRaises(dr.DRError):
            dr.capture_config(checkout,self.config,updater,{"services":{}},
                {"com.docker.compose.project.config_files":str(compose)},[str(updater/"failed")],
                self.root/"config.tar")

    def test_mount_fingerprint_is_order_independent_but_security_sensitive(self):
        a={"Type":"volume","Name":"project_assets","Source":"/var/lib/docker/volumes/project_assets/_data",
           "Destination":"/data","Driver":"local","Mode":"rw","RW":True,"Propagation":""}
        b={"Type":"bind","Source":"/fixture/start.sh","Destination":"/opt/start.sh",
           "Driver":"","Mode":"ro","RW":False,"Propagation":"rprivate"}
        self.assertEqual(dr.mount_fingerprint({"Mounts":[a,b]}),
                         dr.mount_fingerprint({"Mounts":[b,a]}))
        changed=dict(a,RW=False)
        self.assertNotEqual(dr.mount_fingerprint({"Mounts":[a,b]}),
                            dr.mount_fingerprint({"Mounts":[changed,b]}))
        invalid=dict(a)
        invalid.pop("Destination")
        with self.assertRaises(dr.DRError):
            dr.mount_fingerprint({"Mounts":[invalid]})

    def test_explicit_checkout_extras_refused_but_declared_compose_retained(self):
        checkout=self.root/"checkout"
        checkout.mkdir(mode=0o700)
        compose=checkout/"compose.yaml"
        compose.write_text("fixture")
        private_git=checkout/".git"
        private_git.mkdir(mode=0o700)
        metadata=private_git/"config"
        metadata.write_text("private fixture")
        updater=self.root/"updater"
        updater.mkdir(mode=0o700)
        labels={"com.docker.compose.project.config_files":str(compose)}
        for path in (metadata,checkout,compose):
            with self.subTest(path=path), self.assertRaises(dr.DRError):
                dr.capture_config(checkout,self.config,updater,{"services":{}},
                    labels,[str(path)],self.root/"config.tar")
        extra=self.root/"proxy.conf"
        extra.write_text("fixture")
        work=self.root/"work"
        work.mkdir(mode=0o700)
        dr.capture_config(checkout,self.config,updater,{"services":{}},
            labels,[str(extra)],work/"config.tar")
        entries=dr.scan_tar(work/"config.tar",flat=True)
        self.assertIn("paths.json",entries)
        self.assertEqual(len(entries),3)


    def test_live_mount_identity_and_access_must_match_compose(self):
        import copy
        volume_names={k:"project_"+k for k in ("assets","pgdata","db_secrets","app_connection")}
        model={"volumes":{k:{"name":v} for k,v in volume_names.items()},"services":{}}
        services={"worker":None,"discord-bot":None}
        for service, targets in {
                "guildwatch":{"/data":"assets","/run/guildwatch":"app_connection"},
                "postgres":{"/var/lib/postgresql/data":"pgdata","/run/db-secrets":"db_secrets","/run/guildwatch":"app_connection"}}.items():
            model["services"][service]={"volumes":[dict(target=t,source=v,type="volume",read_only=(service=="guildwatch" and t=="/run/guildwatch")) for t,v in targets.items()]}
            services[service]={"Mounts":[dict(Destination=m["target"],Name=volume_names[m["source"]],Type="volume",RW=not m["read_only"]) for m in model["services"][service]["volumes"]]}
        def inspect(args, **kw):
            return json.dumps([{"Name":args[-1],"Driver":"local","Options":None}]).encode()
        with patch.object(dr,"command",side_effect=inspect):
            dr.verify_live_mounts(model,services)
            for mutation in (
                lambda c:c["postgres"]["Mounts"][0].update(Name="other_pgdata"),
                lambda c:c["guildwatch"]["Mounts"][1].update(RW=True),
                lambda c:c["postgres"]["Mounts"].pop(0),
            ):
                changed=copy.deepcopy(services)
                mutation(changed)
                with self.assertRaises(dr.DRError):
                    dr.verify_live_mounts(model,changed)

    def test_nonlocal_docker_context_rejected_before_dr_cleanup(self):
        with patch.object(dr,"command",return_value=b"other"),patch.object(dr,"cleanup") as cleanup:
            with self.assertRaises(dr.DRError):
                dr.run(self.private,self.root,"fixture",self.config,self.root,
                       {"enabled":True,"extra_files":[]},{"repository":"fixture"})
            cleanup.assert_not_called()
