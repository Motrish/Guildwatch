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

    def test_retired_panels_absent(self):
        page=self.c.get("/settings/admin/diagnostics")
        self.assertEqual(page.status_code,200)
        for panel in ("backup-diagnostics","backup-history","recovery-diagnostics",
                      "external-backup-diagnostics","disaster-recovery-diagnostics"):
            self.assertNotIn(f'id="{panel}"',page.text)
        self.assertEqual(app.test_client().get("/settings/admin/diagnostics").status_code,403)
