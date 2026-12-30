"""PostgreSQL integration regression for opt-in operator-paired QA access."""
import json
import re
import time
import unittest
from unittest.mock import patch

from app import app, connect
import qa_login
from test_portal import PortalFixture, fixture_session

ORIGIN = "https://qa.guildwatch.example"
PATH = "/qa/login"


class QaLoginTests(PortalFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        env=patch.dict("os.environ",{"GUILDWATCH_QA_LOGIN_ENABLED":"1","GUILDWATCH_DEPLOYMENT_ENV":"test",
            "GUILDWATCH_QA_LOGIN_ORIGIN":ORIGIN,"GUILDWATCH_PUBLIC_ORIGIN":ORIGIN})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.clear_setup_config)
        self.addCleanup(qa_login.revoke,connect)
        with connect() as db:
            db.execute("INSERT INTO portal_config(name,value) VALUES ('site_guild','g1') ON CONFLICT(name) DO UPDATE SET value=excluded.value")
            db.execute("INSERT INTO bnet_identity VALUES ('fixture-leader',1)")
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (2,'member','',0)")
            db.execute("INSERT INTO bnet_identity VALUES ('fixture-member',2)")
            db.execute("DELETE FROM portal_config WHERE name=%s",(qa_login.APPROVAL,))

    def pair(self,client):
        result=client.get(PATH,base_url=ORIGIN)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.headers["Cache-Control"],"private, no-store")
        return (re.search(r'id="qa-code">([^<]+)',result.text).group(1),
                re.search(r'name="csrf" value="([^"]+)',result.text).group(1))

    def redeem(self,client,csrf):
        return client.post(PATH,data={"csrf":csrf},base_url=ORIGIN)

    def test_default_off_and_non_test_origin(self):
        for env in ({"GUILDWATCH_QA_LOGIN_ENABLED":"0"},{"GUILDWATCH_DEPLOYMENT_ENV":"production"},
                    {"GUILDWATCH_QA_LOGIN_ORIGIN":"http://qa.guildwatch.example"},
                    {"GUILDWATCH_PUBLIC_ORIGIN":"https://other.example"}):
            with patch.dict("os.environ",env):
                self.assertEqual(self.c.get(PATH,base_url=ORIGIN).status_code,404)
                self.assertEqual(self.c.post(PATH,base_url=ORIGIN).status_code,404)
                with self.assertRaises(SystemExit):
                    qa_login.approve(connect,"A"*32)
        self.assertEqual(self.c.get(PATH,base_url="https://other.example").status_code,404)
        self.assertEqual(self.c.get(PATH,base_url=ORIGIN.replace("https:","http:")).status_code,404)

    def test_approval_browser_bound_csrf_and_single_use(self):
        code,csrf=self.pair(self.c)
        self.assertEqual(self.redeem(self.c,csrf).status_code,403)
        self.assertEqual(qa_login.approve(connect,code),1)
        self.assertEqual(self.redeem(self.c,"invalid").status_code,400)
        other=app.test_client()
        _,other_csrf=self.pair(other)
        self.assertEqual(self.redeem(other,other_csrf).status_code,403)
        # Keep a copy of the pre-redemption signed pairing cookie to exercise replay.
        stale=app.test_client()
        stale.set_cookie("session",self.c.get_cookie("session",domain="qa.guildwatch.example").value,domain="qa.guildwatch.example")
        self.assertEqual(self.redeem(self.c,csrf).status_code,303)
        self.assertEqual(self.c.get("/settings/admin",base_url=ORIGIN).status_code,302)
        self.assertEqual(self.redeem(stale,csrf).status_code,403)
        with connect() as db:
            row=db.execute("SELECT user_id,credential,expires FROM web_sessions WHERE credential LIKE %s",("qa:%",)).fetchone()
            self.assertEqual(row[0],1)
            self.assertTrue(row[1].startswith(qa_login.PREFIX))
            self.assertLessEqual(row[2],int(time.time())+qa_login.SESSION_SECONDS)
            self.assertGreater(row[2],int(time.time()))
            self.assertEqual(db.execute("SELECT count(*) FROM security_audit WHERE action='qa.login.paired'").fetchone()[0],1)

    def test_approval_and_pairing_expiry(self):
        code,csrf=self.pair(self.c)
        qa_login.approve(connect,code)
        with connect() as db:
            data=json.loads(db.execute("SELECT value FROM portal_config WHERE name=%s",(qa_login.APPROVAL,)).fetchone()[0])
            data["expires"]=0
            db.execute("UPDATE portal_config SET value=%s WHERE name=%s",(json.dumps(data),qa_login.APPROVAL))
        self.assertEqual(self.redeem(self.c,csrf).status_code,403)
        qa_login.approve(connect,code)
        with self.c.session_transaction(base_url=ORIGIN) as s:
            pair=dict(s["qa_pair"]);pair["expires"]=0;s["qa_pair"]=pair
        self.assertEqual(self.redeem(self.c,csrf).status_code,403)

    def test_non_admin_no_privilege_escalation(self):
        code,csrf=self.pair(self.c)
        self.assertEqual(qa_login.approve(connect,code,user_id=2),2)
        self.assertEqual(self.redeem(self.c,csrf).status_code,303)
        self.assertEqual(self.c.get("/settings/admin",base_url=ORIGIN).status_code,403)
        with connect() as db:
            self.assertEqual(db.execute("SELECT admin FROM users WHERE id=2").fetchone()[0],0)

    def test_disable_and_revoke_leave_real_sessions_intact(self):
        code,csrf=self.pair(self.c)
        qa_login.approve(connect,code)
        self.assertEqual(self.redeem(self.c,csrf).status_code,303)
        regular=app.test_client()
        with regular.session_transaction(base_url=ORIGIN) as s:
            s["sid"]=fixture_session()
        with patch.dict("os.environ",{"GUILDWATCH_QA_LOGIN_ENABLED":"0"}):
            self.assertEqual(self.c.get("/settings/admin",base_url=ORIGIN).status_code,403)
            self.assertEqual(regular.get("/settings/admin",base_url=ORIGIN).status_code,302)
            self.assertEqual(qa_login.revoke(connect),1)
        self.assertEqual(self.c.get("/settings/admin",base_url=ORIGIN).status_code,403)
        self.assertEqual(regular.get("/settings/admin",base_url=ORIGIN).status_code,302)

    def test_expired_session_and_wrong_origin(self):
        code,csrf=self.pair(self.c)
        qa_login.approve(connect,code)
        self.assertEqual(self.redeem(self.c,csrf).status_code,303)
        with patch.dict("os.environ",{"GUILDWATCH_QA_LOGIN_ORIGIN":"https://other.example","GUILDWATCH_PUBLIC_ORIGIN":"https://other.example"}):
            self.assertEqual(self.c.get("/settings/admin",base_url=ORIGIN).status_code,403)
        with connect() as db:
            db.execute("UPDATE web_sessions SET expires=0 WHERE credential LIKE %s",("qa:%",))
        self.assertEqual(self.c.get("/settings/admin",base_url=ORIGIN).status_code,403)
