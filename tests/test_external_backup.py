import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock, MagicMock

import external_backup_status as web

ROOT = Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("external_backup",ROOT/"scripts/external-postgres-backup.py")
host=importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class ExternalBackupTests(unittest.TestCase):
    def setUp(self):
        old=os.umask(0o077)
        self.addCleanup(os.umask,old)
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.private=self.root/"private"
        self.public=self.root/"public"
        self.config=self.root/"config"
        for p in (self.private,self.public,self.config):
            p.mkdir(mode=0o700)
        self.public.chmod(0o755)
        self.archive=self.private/"guildwatch-20261215T000000Z-ABCDEFGH.dump"
        self.archive.write_bytes(b"private archive fixture")
        self.now=1800000000
        size,digest=host.backup.fingerprint(self.archive)
        self.source=dict(archive=self.archive.name,started=self.now-100,finished=self.now-90,bytes=size,sha256=digest)
        host.backup.write_state(self.private,dict(schema=1,status="ok",attempt_started=self.now-100,last_success=self.source))
        self.conf=dict(repository="rest:https://backup.example.test/guildwatch/",username="fixture",
                       password="fixture encryption value",server_password="fixture server value")
        self.alert=dict(url="https://notify.example.test/private-topic",token="fixture-token")
        self.clock=patch.object(host.time,"time",return_value=self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.reader=patch.object(web,"PATH",str(self.public/"external.json"))
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def put(self,name,value):
        host.save(self.config,name,value)

    def simulate(self,conf,file,size,digest):
        self.assertEqual(conf,self.conf)
        self.assertEqual(file.read(),self.archive.read_bytes())
        self.assertEqual(size,self.source["bytes"])
        self.assertEqual(digest,self.source["sha256"])
        with host.backup.lock(self.private):
            pass
        return "a"*64

    def successful(self):
        with patch.object(host,"transfer",side_effect=self.simulate):
            return host.run_offsite(self.private,self.conf)

    def test_disabled_no_network_and_no_secrets(self):
        with patch.object(host,"transfer") as transfer,patch.object(host,"send") as send:
            self.assertEqual(host.run_offsite(self.private,None),{"status":"disabled"})
            self.assertEqual(host.monitor(self.private,self.public,self.config)["alerts"],"disabled")
            transfer.assert_not_called()
            send.assert_not_called()
        self.assertEqual(web.read_external_status(self.now)["offsite"],"disabled")

    def test_config_strict_tls_and_private_permissions(self):
        self.put(host.OFFSITE_CONFIG,self.conf)
        self.assertEqual(host.config(self.config,host.OFFSITE_CONFIG),self.conf)
        for repo in ("rest:http://host/repo","/tmp/local","sftp:root@host:repo","rest:https://user:pass@host/repo","rest:https://host/repo?secret=x"):
            self.put(host.OFFSITE_CONFIG,dict(self.conf,repository=repo))
            self.assertTrue(host.config_or_invalid(self.config,host.OFFSITE_CONFIG)[1])
        self.put(host.OFFSITE_CONFIG,self.conf)
        (self.config/host.OFFSITE_CONFIG).chmod(0o644)
        self.assertTrue(host.config_or_invalid(self.config,host.OFFSITE_CONFIG)[1])
        self.put(host.ALERT_CONFIG,dict(self.alert,token="bad\nheader"))
        self.assertTrue(host.config_or_invalid(self.config,host.ALERT_CONFIG)[1])
        self.put(host.ALERT_CONFIG,dict(self.alert,url="http://host/topic"))
        self.assertTrue(host.config_or_invalid(self.config,host.ALERT_CONFIG)[1])
        self.put(host.ALERT_CONFIG,self.alert)
        self.assertEqual(host.config(self.config,host.ALERT_CONFIG),self.alert)

    def test_verified_export_no_secrets_or_snapshot_id(self):
        self.put(host.OFFSITE_CONFIG,self.conf)
        self.successful()
        with patch.object(host,"active",return_value=True):
            host.monitor(self.private,self.public,self.config)
        raw=(self.public/"external.json").read_text()
        data=web.read_external_status(self.now)
        self.assertEqual(data["offsite"],"ok")
        self.assertEqual(data["archive_bytes"],self.source["bytes"])
        for value in (str(self.private),self.archive.name,self.source["sha256"],"a"*64,*self.conf.values()):
            self.assertNotIn(value,raw)
        self.assertEqual((self.private/host.OFFSITE_STATE).stat().st_mode & 0o777,0o600)
        self.assertEqual((self.public/"external.json").stat().st_mode & 0o777,0o644)
        self.assertEqual(web.read_external_status(self.now+web.MAX_AGE+1)["observation"],"stale")

    def test_failure_retains_last_verified_snapshot(self):
        self.successful()
        old=host.read_offsite(self.private,self.now)["success"]
        with patch.object(host,"transfer",side_effect=host.ExternalError("verify_failed")):
            with self.assertRaisesRegex(host.ExternalError,"verify_failed"):
                host.run_offsite(self.private,self.conf)
        state=host.read_offsite(self.private,self.now)
        self.assertEqual(state["status"],"failed")
        self.assertEqual(state["success"],old)
        self.assertTrue(self.archive.is_file())

    def test_tampered_archive_and_busy_lock(self):
        self.archive.write_bytes(b"tampered")
        with patch.object(host,"transfer") as transfer:
            with self.assertRaisesRegex(host.ExternalError,"archive_invalid"):
                host.run_offsite(self.private,self.conf)
            transfer.assert_not_called()
        with host.lock(self.private,".offsite.lock"):
            with self.assertRaisesRegex(host.ExternalError,"already_running"):
                host.run_offsite(self.private,self.conf)
        self.assertEqual(self.archive.read_bytes(),b"tampered")

    def test_monitor_ages_and_new_destination(self):
        self.successful()
        with patch.object(host,"active",return_value=True):
            self.assertEqual(host.offsite_observation(self.private,self.conf,False,self.now+host.MAX_AGE+1)["offsite"],"stale")
            self.assertEqual(host.offsite_observation(self.private,dict(self.conf,repository="rest:https://other.test/repo/"),False,self.now)["offsite"],"not_run")
        with patch.object(host,"active",return_value=False):
            self.assertEqual(host.offsite_observation(self.private,self.conf,False,self.now)["offsite"],"timer_inactive")

    def test_dedup_retry_reminder_and_recovery(self):
        bad=dict(backup=True,recovery=False,offsite=None)
        good=dict(backup=False,recovery=False,offsite=None)
        with patch.object(host,"send",side_effect=OSError("private failure")):
            self.assertEqual(host.deliver(self.private,self.alert,bad,self.now,True)["pending"],1)
        with patch.object(host,"send") as send:
            self.assertEqual(host.deliver(self.private,self.alert,bad,self.now+1,True)["alerts"],"ok")
            host.deliver(self.private,self.alert,bad,self.now+2,True)
            send.assert_called_once_with(self.alert,"backup",True)
            host.deliver(self.private,self.alert,bad,self.now+host.REMINDER+1,True)
            self.assertEqual(send.call_count,2)
            host.deliver(self.private,self.alert,dict(bad,backup=None),self.now+host.REMINDER+2,True)
            self.assertEqual(send.call_count,2)
            host.deliver(self.private,self.alert,good,self.now+host.REMINDER+3,True)
            host.deliver(self.private,self.alert,good,self.now+host.REMINDER+4,True)
            self.assertEqual(send.call_count,3)
            send.assert_called_with(self.alert,"backup",False)

    def test_prepare_does_not_send_and_http_payload_is_redacted(self):
        self.put(host.ALERT_CONFIG,self.alert)
        with patch.object(host,"send") as send,patch.object(host,"active",return_value=False):
            host.monitor(self.private,self.public,self.config,notify=False)
            send.assert_not_called()
        opener=MagicMock()
        opener.open.return_value.__enter__.return_value.status=200
        with patch.object(host.urllib.request,"build_opener",return_value=opener) as factory:
            host.send(self.alert,"backup",True)
        request=opener.open.call_args.args[0]
        self.assertEqual(request.get_method(),"POST")
        self.assertEqual(request.get_header("Authorization"),"Bearer "+self.alert["token"])
        self.assertNotIn(self.alert["token"].encode(),request.data)
        self.assertNotIn(self.alert["url"].encode(),request.data)
        self.assertIsInstance(factory.call_args.args[1],host.NoRedirect)
        self.assertIsNone(host.NoRedirect().redirect_request(None,None,None,None,None,None))

    def test_invalid_export_does_not_render_untrusted_values(self):
        data=web.blank()
        data["checked_at"]=self.now
        data["repository"]="private-url"
        host.save(self.public,"external.json",data,0o644)
        result=web.read_external_status(self.now)
        self.assertEqual(result["observation"],"invalid")
        self.assertNotIn("repository",result)
        (self.public/"external.json").unlink()
        (self.public/"external.json").symlink_to(self.archive)
        self.assertEqual(web.read_external_status(self.now)["observation"],"invalid")

    @unittest.skipUnless(shutil.which("restic"),"requires actual restic binary")
    def test_real_restic_encrypted_roundtrip(self):
        # Local disposable repo only for the test. Production config rejects local repos.
        conf=dict(self.conf,repository=str(self.root/"restic-repository"))
        env=host.restic_env(conf)
        subprocess.run([host.RESTIC,"init"],env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
        result=host.run_offsite(self.private,conf)
        self.assertEqual(result["archive_bytes"],self.source["bytes"])
        state=host.read_offsite(self.private,self.now)
        self.assertEqual(state["status"],"ok")
        self.assertEqual(host.remote_digest(env,state["success"]["snapshot"],self.source["bytes"]),self.source["sha256"])
        wrong=dict(env,RESTIC_PASSWORD="wrong fixture value")
        with self.assertRaises(host.ExternalError):
            host.remote_digest(wrong,state["success"]["snapshot"],self.source["bytes"])
        self.assertTrue(self.archive.is_file())


    def test_credential_rotation_invalidates_offsite_evidence(self):
        self.successful()
        with patch.object(host,"active",return_value=True):
            for key in ("password","server_password"):
                changed=dict(self.conf,**{key:"rotated fixture value"})
                self.assertEqual(host.offsite_observation(self.private,changed,False,self.now)["offsite"],"not_run")

    def test_alert_token_rotation_does_not_inherit_acknowledgement(self):
        bad=dict(backup=True,recovery=False,offsite=None)
        with patch.object(host,"send") as send:
            host.deliver(self.private,self.alert,bad,self.now,True)
            host.deliver(self.private,dict(self.alert,token="rotated-fixture-token"),bad,self.now,True)
            self.assertEqual(send.call_count,2)

    def test_interrupted_offsite_attempt_immediate_alarm(self):
        self.successful()
        state=host.read_offsite(self.private,self.now)
        state["status"]="running"
        host.save(self.private,host.OFFSITE_STATE,state)
        with patch.object(host,"active",return_value=True):
            with host.lock(self.private,".offsite.lock"):
                self.assertEqual(host.offsite_observation(self.private,self.conf,False,self.now)["offsite"],"running")
            result=host.offsite_observation(self.private,self.conf,False,self.now)
            self.assertEqual(result["offsite"],"failed")
            self.assertEqual(result["offsite_error"],"interrupted")


    def test_public_duplicate_and_hardlink_rejected(self):
        host.monitor(self.private,self.public,self.config)
        path=self.public/"external.json"
        alias=self.root/"alias"
        os.link(path,alias)
        self.assertEqual(web.read_external_status(self.now)["observation"],"invalid")
        alias.unlink()
        raw=path.read_text().rstrip()
        path.write_text(raw[:-1]+',"offsite":"ok"}')
        self.assertEqual(web.read_external_status(self.now)["observation"],"invalid")
