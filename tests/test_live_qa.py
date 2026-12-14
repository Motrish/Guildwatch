import argparse
import email.message
import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from scripts import live_qa as qa


class Handler(BaseHTTPRequestHandler):
    requests=[]
    def log_message(self,*args):
        pass
    def do_GET(self):
        type(self).requests.append((self.path,self.headers.get("Cookie")))
        if self.path=="/redirect":
            self.send_response(302)
            self.send_header("Location","https://external.invalid/collect")
        elif self.path=="/alias":
            self.send_response(302)
            self.send_header("Location","/health")
        elif self.path=="/unknown":
            self.send_response(302)
            self.send_header("Location","/not-allowed")
        elif self.path=="/limited":
            self.send_response(429)
        else:
            self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        if self.path=="/large":
            self.wfile.write(b"x"*(qa.LIMIT+1))
        else:
            self.wfile.write(b'{"status":"ok","version":"0.9.0-dev.1"}')
    def do_POST(self):
        raise AssertionError("Unexpected write")


class LiveQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
        cls.base="http://127.0.0.1:"+str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        Handler.requests.clear()

    def report(self):
        return qa.Report(argparse.Namespace(commit="",role="anonymous"))

    def test_origin_policy(self):
        self.assertEqual(qa.origin("https://EXAMPLE.org:443/"),"https://example.org")
        for value in ("http://example.org","https://user:pass@example.org",
                      "https://example.org/path","https://example.org/?secret=x",
                      "https://example.org/#x","http://127.0.0.1"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                qa.origin(value)
        self.assertEqual(qa.origin(self.base,True),self.base)
        self.assertFalse(qa.same_origin("https://example.org.attacker.invalid/a","https://example.org"))

    def test_redirect_boundaries_and_session(self):
        client=qa.Client(self.base,"TEST_SESSION",delay=0)
        reply=client.get(("/redirect",))
        self.assertTrue(reply.blocked_redirect)
        self.assertEqual(Handler.requests,[("/redirect","session=TEST_SESSION")])
        self.assertTrue(client.get(("/unknown",)).blocked_redirect)
        self.assertEqual(client.get(("/alias","/health")).status,200)
        self.assertEqual(Handler.requests[-1],("/health","session=TEST_SESSION"))
        anon=qa.Client(self.base,delay=0)
        anon.get(("/health",))
        self.assertIsNone(Handler.requests[-1][1])

    def test_rate_limit_stops_further_requests(self):
        client=qa.Client(self.base,delay=0)
        self.assertEqual(client.get(("/limited",)).status,429)
        with self.assertRaises(RuntimeError):
            client.get(("/health",))
        self.assertEqual(len(Handler.requests),1)

    def test_response_bound(self):
        with self.assertRaises(ValueError):
            qa.Client(self.base,delay=0).get(("/large",))

    def test_asset_parser_ignores_user_links_but_detects_assets(self):
        p=qa.Assets("https://example.org")
        p.feed('<a href="https://wowhead.com/item=1">Item</a><img src="/static/a.png">'
               '<img srcset="/a.png 1x, https://cdn.invalid/b.png 2x">'
               '<script src="//cdn.invalid/a.js"></script><base href="/"><img src="data:image/png;base64,abc">')
        self.assertEqual(p.external,2)
        self.assertTrue(p.base_tag)

    def test_report_does_not_store_http_body_or_cookie(self):
        with tempfile.TemporaryDirectory() as temp:
            report=self.report()
            client=qa.Client(self.base,"SECRET_SESSION",delay=0)
            qa.check(report,client,[33],"Health",("/health",))
            out=Path(temp)/"report"
            report.write(out)
            data=json.loads((out/"report.json").read_text())
            self.assertEqual(data["summary"]["PASS"],1)
            raw=(out/"report.json").read_text()+(out/"report.md").read_text()
            self.assertNotIn("SECRET_SESSION",raw)
            self.assertNotIn("0.9.0-dev.1",raw)
            self.assertNotIn(self.base,raw)
            with self.assertRaises(FileExistsError):
                report.write(out)

    def test_ics_structure(self):
        report=self.report()
        h=email.message.Message()
        h["Content-Type"]="text/calendar"
        body=b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:a\r\nDTSTART:20261214T180000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        qa.calendar(report,qa.Reply(200,h,body,1))
        self.assertEqual(report.summary()["PASS"],1)
        qa.calendar(report,qa.Reply(200,h,body.replace(b"UID:a",b"X:a"),1))
        self.assertEqual(report.summary()["FAIL"],1)

    def test_closed_copy_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"copy.db"
            with sqlite3.connect(path) as db:
                for name in ("snapshots","guilds","guild_keys","discord_config","portal_config"):
                    db.execute("CREATE TABLE "+name+" (id INTEGER PRIMARY KEY)")
            before=path.read_bytes()
            args=argparse.Namespace(backup_copy=str(path),benchmark=False,compose_check=False)
            report=self.report()
            qa.local_checks(args,report)
            self.assertEqual(report.summary()["PASS"],1)
            self.assertEqual(path.read_bytes(),before)
            Path(str(path)+"-wal").touch()
            report=self.report()
            qa.local_checks(args,report)
            self.assertEqual(report.summary()["FAIL"],1)

    def test_private_expectations_and_defaults(self):
        args=qa.parse_args(["--url","https://example.org"])
        self.assertEqual(args.role,"anonymous")
        self.assertFalse(args.browser or args.guild_pages or args.benchmark or args.compose_check)
        with patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                qa.parse_args(["--url","https://example.org","--expect-private"])
            with self.assertRaises(SystemExit):
                qa.parse_args(["--url","https://example.org","--guild-id","g1","--expect-private","--guild-pages"])
            with self.assertRaises(SystemExit):
                qa.parse_args(["--url",self.base,"--allow-loopback-http","--role","member"])
