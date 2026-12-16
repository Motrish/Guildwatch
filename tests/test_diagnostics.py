import json
import re
import time
import unittest
from unittest.mock import patch
import test_portal as fixture
from app import app,connect
from diagnostics import collect,record

class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        fixture.PortalTest.login(self)
        with connect() as db:db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
    def test_metrics_and_admin_only(self):
        now=int(time.time())
        with connect() as db:
            db.execute("UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,%s,%s)",(now-100,now-90,json.dumps([dict(name="Main")])))
            db.execute("INSERT INTO armory_cache VALUES ('eu','main',%s,'[]')",(now-100,))
            db.execute("INSERT INTO armory_attempt VALUES ('eu','main',%s)",(now-90,))
            db.execute("INSERT INTO portal_config VALUES ('discord_oauth',%s)",(json.dumps(dict(client="id",secret="private-oauth-secret",token="private-bot-token",enabled=True,membership=True)),))
            record(db,"g1","discord_gateway","ok",now-10)
            record(db,"g1","discord_board","ok",now-30)
            record(db,"g1","discord_board","error",now-20)
            data=collect(db,"g1")
            self.assertTrue(data["discord_recent"])
            self.assertEqual(data["counts"][0]["unresolved"],1)
            self.assertEqual(data["counts"][0]["fresh"],1)
            self.assertEqual(data["states"]["discord_board"]["succeeded"],now-30)
        page=self.c.get("/settings/admin/diagnostics")
        self.assertEqual(page.status_code,200)
        self.assertNotIn("private-oauth-secret",page.text)
        self.assertNotIn("private-bot-token",page.text)
        self.assertEqual(app.test_client().get("/settings/admin/diagnostics").status_code,403)
        csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
        with patch("battlenet.refresh_roster",return_value="budget") as refresh:
            self.assertEqual(self.c.post("/settings/admin/diagnostics",data=dict(csrf=csrf,action="roster")).status_code,303)
            self.assertEqual(self.c.post("/settings/admin/diagnostics",data=dict(csrf=csrf,action="roster")).status_code,429)
            refresh.assert_called_once()
            self.assertTrue(refresh.call_args.kwargs["force"])
        with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)
        self.assertEqual(self.c.post("/settings/admin/diagnostics",data=dict(csrf=csrf,action="roster")).status_code,403)

    def test_backup_card_admin_only(self):
        now=int(time.time())
        payload=dict(checked_at=now,last_success_at=now-60,last_started_at=now-90,
                     archive_bytes=1048576,next_scheduled_at=now+3600,
                     attempt="ok",integrity="verified",error="")
        with patch("diagnostics.read_backup_status",return_value=payload) as reader:
            page=self.c.get("/settings/admin/diagnostics")
            self.assertEqual(page.status_code,200)
            self.assertIn('id="backup-diagnostics"',page.text)
            self.assertIn("1.0 MiB",page.text)
            self.assertIn("SHA-256 geprüft",page.text)
            reader.assert_called_once()
            self.assertEqual(app.test_client().get("/settings/admin/diagnostics").status_code,403)
            with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
            self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)
            self.assertEqual(reader.call_count,1)


    def test_backup_history_statistics_admin_only(self):
        now=int(time.time())
        payload=dict(checked_at=now,last_success_at=now-60,last_started_at=now-90,
                     archive_bytes=1048576,next_scheduled_at=now+3600,
                     attempt="failed",integrity="unknown",error="last_attempt_failed",
                     history_since=now-90,history=[
                         dict(started=now-90,finished=now-60,duration_ms=30000,
                              bytes=1048576,status="ok",error=""),
                         dict(started=now-10,finished=now-9,duration_ms=1000,
                              bytes=0,status="failed",error="dump")])
        with patch("diagnostics.read_backup_status",return_value=payload) as reader:
            page=self.c.get("/settings/admin/diagnostics")
            self.assertEqual(page.status_code,200)
            self.assertIn('id="backup-history"',page.text)
            self.assertIn("50.0%",page.text)
            self.assertIn("Datenbanksicherung",page.text)
            self.assertIn("30.0 s",page.text)
            self.assertIn("1.0 MiB",page.text)
            self.assertIn("Noch keine vollständige 30-Tage-Historie",page.text)
            with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
            self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)
            reader.assert_called_once()


    def test_recovery_history_admin_only(self):
        now=int(time.time())
        row=dict(started=now-120,finished=now-100,duration_ms=20000,
                 archive_bytes=1048576,backup_at=now-300,tables=79,status="ok",error="")
        payload=dict(checked_at=now,next_at=now+3600,health="ok",last=row,
                     running=0,since=now-120,history=[row])
        with patch("diagnostics.read_recovery_status",return_value=payload) as reader:
            page=self.c.get("/settings/admin/diagnostics")
            self.assertEqual(page.status_code,200)
            self.assertIn('id="recovery-diagnostics"',page.text)
            self.assertIn("Recovery-Prüfung erfolgreich",page.text)
            self.assertIn("20.0 s",page.text)
            self.assertIn("1.0 MiB",page.text)
            self.assertIn("Lesbare Tabellen",page.text)
            self.assertIn("79",page.text)
            self.assertEqual(app.test_client().get("/settings/admin/diagnostics").status_code,403)
            with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
            self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)
            reader.assert_called_once()


    def test_external_backup_admin_only(self):
        from external_backup_status import blank
        now=int(time.time())
        payload=dict(blank(),observation="current",checked_at=now,offsite="ok",
                     verified_at=now-20,backup_at=now-100,attempt_at=now-30,
                     archive_bytes=1048576,duration_ms=20000,alerts="failed",pending=1)
        with patch("diagnostics.read_external_status",return_value=payload) as reader:
            page=self.c.get("/settings/admin/diagnostics")
            self.assertEqual(page.status_code,200)
            self.assertIn('id="external-backup-diagnostics"',page.text)
            self.assertIn("Benachrichtigung fehlgeschlagen",page.text)
            self.assertIn("1.0 MiB",page.text)
            self.assertEqual(app.test_client().get("/settings/admin/diagnostics").status_code,403)
            with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
            self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)
            reader.assert_called_once()


    def test_disaster_recovery_admin_only(self):
        from dr_status import blank
        now=int(time.time())
        payload=dict(blank(),checked_at=now,health="ok",created=now-120,verified=now-60,
                     attempt_at=now-120,archive_bytes=1048576,assets=12,tables=79,duration_ms=30000)
        with patch("diagnostics.read_dr_status",return_value=payload) as reader:
            page=self.c.get("/settings/admin/diagnostics")
            self.assertEqual(page.status_code,200)
            self.assertIn('id="disaster-recovery-diagnostics"',page.text)
            self.assertIn("DR-Prüfung erfolgreich",page.text)
            self.assertIn("Geprüfte Asset-Dateien",page.text)
            self.assertEqual(app.test_client().get("/settings/admin/diagnostics").status_code,403)
            with connect() as db:db.execute("UPDATE users SET admin=0 WHERE id=1")
            self.assertEqual(self.c.get("/settings/admin/diagnostics").status_code,403)
            reader.assert_called_once()
