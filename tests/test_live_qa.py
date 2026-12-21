import argparse
import email.message
import json
import tempfile
import threading
import time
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

    def test_csp_duplicate_directive_cannot_mask_unsafe_first_directive(self):
        required = ("default-src 'self'; script-src 'self'; object-src 'none'; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
                    "connect-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self'")
        for policy, expected in ((required, "PASS"),
                                 ("script-src *; " + required, "FAIL"),
                                 ("SCRIPT-SRC *; " + required, "FAIL"),
                                 (required + "; script-src *", "FAIL")):
            h = email.message.Message()
            h["Content-Security-Policy"] = policy
            report = self.report()
            qa.headers(report, qa.Reply(200,h,b"",1), True)
            self.assertEqual(next(x for x in report.data["results"] if x["check"] == "CSP")["status"], expected)

    def header_findings(self, fields, https=True):
        h = email.message.Message()
        for name, value in fields:
            h[name] = value
        report = self.report()
        qa.headers(report, qa.Reply(200, h, b"", 1), https)
        return {x["check"]: x["status"] for x in report.data["results"]}, report

    def test_security_headers_accept_actual_application_policy(self):
        policy = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                  "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
                  "media-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                  "form-action 'self'; base-uri 'none'")
        findings, report = self.header_findings([
            ("Content-Security-Policy", policy),
            ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"), ("Cache-Control", "private, no-store"),
            ("Strict-Transport-Security", "max-age=31536000"),
            ("Set-Cookie", "session=SECRET_VALUE; Secure; HttpOnly; SameSite=Lax; Path=/"),
        ])
        self.assertEqual(set(findings.values()), {"PASS"})
        self.assertNotIn("SECRET_VALUE", json.dumps(report.data))

    def test_csp_fetch_directive_overrides_cannot_weaken_parent_policy(self):
        policy = ("default-src 'self'; script-src 'self'; object-src 'none'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
                  "connect-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self'")
        for extra, expected in (
            ("script-src-elem https://external.invalid", "FAIL"),
            ("script-src-attr 'unsafe-inline'", "FAIL"),
            ("script-src-elem 'self'", "PASS"),
            ("script-src-attr 'none'", "PASS"),
            ("style-src https://external.invalid", "FAIL"),
            ("style-src 'self' 'unsafe-inline'", "PASS"),
            ("style-src-elem https://external.invalid", "FAIL"),
            ("style-src-attr 'unsafe-inline'", "PASS"),
            ("worker-src blob:", "FAIL"),
            ("frame-src *", "FAIL"),
            ("child-src https://external.invalid", "FAIL"),
            ("manifest-src https://external.invalid", "FAIL"),
            ("worker-src 'none'", "PASS"),
            ("script-src-elem", "PASS"),
        ):
            with self.subTest(extra=extra):
                findings, report = self.header_findings([
                    ("Content-Security-Policy", policy + "; " + extra)])
                self.assertEqual(findings["CSP"], expected)
                self.assertNotIn("external.invalid", json.dumps(report.data))

    def test_hsts_requires_single_unambiguous_valid_max_age(self):
        for values, expected in (
            (["max-age=31536000"], "PASS"),
            (["MAX-AGE=63072000; includeSubDomains; preload"], "PASS"),
            (["max-age=0"], "FAIL"),
            (["max-age=31536000garbage"], "FAIL"),
            (["max-age=31536000; max-age=0"], "FAIL"),
            (["max-age=0; max-age=31536000"], "FAIL"),
            (["max-age=31536000", "max-age=0"], "FAIL"),
            (["max-age=31536000, max-age=0"], "FAIL"),
            (["max-age=" + "9"*5000], "FAIL"),
        ):
            with self.subTest(expected=expected, lengths=list(map(len, values))):
                findings, _ = self.header_findings([
                    ("Strict-Transport-Security", value) for value in values])
                self.assertEqual(findings["HSTS"], expected)

    def test_scalar_security_headers_reject_duplicates_in_either_order(self):
        for check, field, safe, conflicting in (
            ("Frame protection", "X-Frame-Options", "DENY", "SAMEORIGIN"),
            ("MIME protection", "X-Content-Type-Options", "nosniff", "invalid"),
            ("Referrer privacy", "Referrer-Policy", "no-referrer", "unsafe-url"),
        ):
            with self.subTest(field=field):
                for values in ((safe, conflicting), (conflicting, safe), (safe, safe)):
                    findings, _ = self.header_findings([(field, v) for v in values])
                    self.assertEqual(findings[check], "FAIL")
                findings, _ = self.header_findings([(field, safe)])
                self.assertEqual(findings[check], "PASS")

    def test_cache_control_requires_private_no_store_without_conflicting_directives(self):
        for values, expected in (
            (["private, no-store"], "PASS"),
            (["PRIVATE", "no-store"], "PASS"),
            (["private, no-store, max-age=0, must-revalidate"], "PASS"),
            (["private, no-store, public"], "FAIL"),
            (["private, no-store", "public"], "FAIL"),
            (["public", "private, no-store"], "FAIL"),
            (["private, no-store, s-maxage=600"], "FAIL"),
            (["private, no-store, max-age=600"], "FAIL"),
            (["private, no-store, immutable"], "FAIL"),
            (["private"], "FAIL"),
        ):
            with self.subTest(values=values):
                findings, _ = self.header_findings([("Cache-Control", v) for v in values])
                self.assertEqual(findings["Private no-store"], expected)

    def test_session_cookie_conflicting_attributes_cannot_pass(self):
        for attrs, expected in (
            ("Secure; HttpOnly; SameSite=Lax; Path=/", "PASS"),
            ("Secure; HttpOnly; SameSite=Lax; SameSite=None", "FAIL"),
            ("Secure; HttpOnly; SameSite=None; SameSite=Lax", "FAIL"),
            ("Secure; HttpOnly; SameSite=Lax; SameSite=Lax", "FAIL"),
            ("Secure; HttpOnly; SameSite=Lax; Path=/; Path=/other", "FAIL"),
        ):
            with self.subTest(attrs=attrs):
                findings, report = self.header_findings([("Set-Cookie", "session=SECRET; " + attrs)])
                self.assertEqual(findings["Session cookie flags"], expected)
                self.assertNotIn("SECRET", json.dumps(report.data))

    def test_p0_staging_requires_explicit_isolation_and_pins(self):
        base = ["--url","https://example.org","--p0-staging","--expect-private",
                "--guild-id","g1","--commit","a"*40,"--expected-version","1.0"]
        with patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                qa.parse_args(base)
            with self.assertRaises(SystemExit):
                qa.parse_args(base + ["--confirm-isolated","--guild-pages"])
        self.assertTrue(qa.parse_args(base + ["--confirm-isolated"]).p0_staging)

    def test_p0_staging_version_mismatch_stops_before_cookie_requests(self):
        args = qa.parse_args(["--url","https://example.org","--p0-staging","--confirm-isolated",
                              "--expect-private","--guild-id","g1","--commit","a"*40,
                              "--expected-version","wrong","--role","member"])
        report = self.report()
        qa.run_http(args,self.base,report,"SECRET_SESSION")
        self.assertEqual(Handler.requests,[("/health",None)])
        self.assertGreater(report.summary()["FAIL"],0)


    def test_http_redirect_probe_requires_anonymous_isolated_https_p0(self):
        base = ["--url", "https://example.org", "--p0-staging", "--confirm-isolated",
                "--expect-private", "--guild-id", "g1", "--commit", "a"*40, "--expected-version", "1.0"]
        self.assertTrue(qa.parse_args(base + ["--check-http-redirect"]).check_http_redirect)
        self.assertFalse(qa.parse_args(base).check_http_redirect)
        with patch("sys.stderr"):
            for args in (["--url", "https://example.org"],
                         base + ["--role", "member"],
                         base[2:] + ["--url", self.base, "--allow-loopback-http"]):
                with self.assertRaises(SystemExit):
                    qa.parse_args(args + ["--check-http-redirect"])

    def test_http_redirect_checks_exact_location_and_no_cookies_without_following(self):
        from unittest.mock import MagicMock
        from urllib.error import HTTPError
        base = "https://example.org:8443"
        for status, locations, cookies, expected in (
            (301, [base+"/login"], [], True),
            (308, [base+"/login"], [], True),
            (200, [], [], False),
            (500, [], [], False),
            (429, [], [], False),
            (302, ["http://example.org/login"], [], False),
            (302, ["https://other.invalid/login"], [], False),
            (302, [base+"/login?secret=hidden"], [], False),
            (302, [base+"/login", base+"/login"], [], False),
            (302, [base+"/login"], ["session=SECRET_VALUE"], False),
        ):
            with self.subTest(status=status, locations=len(locations), cookies=bool(cookies)):
                report = self.report()
                headers = email.message.Message()
                for location in locations:
                    headers["Location"] = location
                for cookie in cookies:
                    headers["Set-Cookie"] = cookie
                opener = MagicMock()
                if status == 200:
                    response = opener.open.return_value
                    response.__enter__.return_value = response
                    response.code = status
                    response.headers = headers
                else:
                    opener.open.side_effect = HTTPError("http://example.org/login", status, "", headers, None)
                with patch.object(qa, "build_opener", return_value=opener) as factory:
                    self.assertEqual(qa.check_http_redirect(report, base), expected)
                self.assertIsInstance(factory.call_args.args[0], qa.ProxyHandler)
                self.assertEqual(factory.call_args.args[0].proxies, {})
                self.assertIsInstance(factory.call_args.args[1], qa.NoRedirect)
                opener.open.assert_called_once()
                if status == 200:
                    response.read.assert_not_called()
                    response.__exit__.assert_called_once()
                req = opener.open.call_args.args[0]
                self.assertEqual(req.full_url, "http://example.org/login")
                self.assertEqual(req.get_method(), "GET")
                self.assertIsNone(req.get_header("Cookie"))
                self.assertIsNone(req.get_header("Authorization"))
                finding = report.data["results"][0]
                self.assertEqual(finding["status"], "PASS" if expected else "FAIL")
                self.assertNotIn("SECRET_VALUE", json.dumps(report.data))
                self.assertNotIn("example.org", json.dumps(report.data))
                self.assertNotIn("hidden", json.dumps(report.data))

    def test_http_redirect_transport_error_records_only_exception_type(self):
        report = self.report()
        from unittest.mock import MagicMock
        opener = MagicMock()
        opener.open.side_effect = OSError("private-host SECRET")
        with patch.object(qa, "build_opener", return_value=opener):
            self.assertFalse(qa.check_http_redirect(report, "https://example.org"))
        self.assertEqual(report.summary()["FAIL"], 1)
        self.assertNotIn("SECRET", json.dumps(report.data))

    def test_http_redirect_failure_stops_after_https_health(self):
        args = qa.parse_args(["--url", "https://example.org", "--p0-staging", "--confirm-isolated",
                              "--expect-private", "--guild-id", "g1", "--commit", "a"*40,
                              "--expected-version", "0.9.0-dev.1", "--check-http-redirect"])
        report = self.report()
        with patch.object(qa, "check_http_redirect", return_value=False) as probe:
            qa.run_http(args, self.base, report, "")
        probe.assert_called_once_with(report, self.base)
        self.assertEqual(Handler.requests, [("/health", None)])
        self.assertEqual(report.data["results"][-1]["status"], "FAIL")

    def test_p0_staging_checks_both_route_variants_and_never_grants_live_acceptance(self):
        args = argparse.Namespace(p0_staging=True, guild_id="g1", expect_loot_disabled=True)
        for role in ("anonymous","outsider","member","raidlead","admin"):
            report = self.report()
            with patch.object(qa,"check") as checked:
                qa.p0_read_checks(args, report, object(), role)
            calls = [c.args for c in checked.call_args_list]
            for path in ("/settings/roles","/guild/g1/roles",
                         "/settings/guild/access","/guild/g1/settings/access"):
                call = next(c for c in calls if c[4][0] == path)
                self.assertEqual(call[5], (200,) if role == "admin" else qa.DENIED)
                if role != "admin":
                    self.assertEqual(call[4], (path,))
            for path in ("/guild/modules/loot","/guild/g1/modules/loot"):
                self.assertEqual(next(c for c in calls if c[4] == (path,))[5], qa.DENIED)
            self.assertEqual(report.summary()["MANUAL"], 2)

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

    def test_private_expectations_and_defaults(self):
        args=qa.parse_args(["--url","https://example.org"])
        self.assertEqual(args.role,"anonymous")
        self.assertFalse(args.browser or args.guild_pages or args.compose_check)
        with patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                qa.parse_args(["--url","https://example.org","--expect-private"])
            with self.assertRaises(SystemExit):
                qa.parse_args(["--url","https://example.org","--guild-id","g1","--expect-private","--guild-pages"])
            with self.assertRaises(SystemExit):
                qa.parse_args(["--url",self.base,"--allow-loopback-http","--role","member"])

    def test_pacing_excluded_from_all_redirect_hops(self):
        client=qa.Client(self.base,delay=.25)
        client.get(("/health",))
        started=time.monotonic()
        result=client.get(("/alias","/health"))
        wall=(time.monotonic()-started)*1000
        self.assertEqual(result.status,200)
        self.assertGreaterEqual(wall-result.elapsed_ms,450)
        self.assertGreater(result.elapsed_ms,0)

    def test_single_guild_pages_without_id(self):
        args=qa.parse_args(["--url","https://example.org","--guild-pages"])
        self.assertIsNone(args.guild_id)
        calls=[]
        def checked(report, client, issues, name, paths, *a, **kw):
            calls.append((name,paths))
            return None
        with patch.object(qa,"check",side_effect=checked):
            qa.run_http(args,args.url,self.report(),"")
        self.assertIn(("Guild overview",("/guild/overview","/guild/overview")),calls)
        self.assertIn(("Roster",("/guild/roster","/guild/roster")),calls)
        self.assertIn(("Recipes",("/guild/recipes","/guild/recipes")),calls)

    def test_response_bound_is_reported_without_body(self):
        report=self.report()
        qa.check(report,qa.Client(self.base,delay=0),[38],"Recipes",("/large",))
        finding=report.data["results"][0]
        self.assertEqual(finding["status"],"FAIL")
        self.assertEqual(finding["limit_bytes"],qa.LIMIT)
        self.assertIn("inspection limit",finding["detail"])

    def test_named_user_hardening_and_negative_cases(self):
        from subprocess import CompletedProcess
        for uid,readonly,caps,security,expected in [
            ("10001",True,["ALL"],["no-new-privileges:true"],"PASS"),
            ("0",True,["ALL"],["no-new-privileges:true"],"FAIL"),
            ("10001",False,["ALL"],["no-new-privileges:true"],"FAIL"),
            ("10001",True,[],["no-new-privileges:true"],"FAIL"),
            ("10001",True,["ALL"],[],"FAIL"),
        ]:
            with self.subTest(uid=uid,readonly=readonly,caps=caps,security=security):
                report=self.report()
                outputs=["","a"*64,"\n".join(json.dumps(x) for x in [True,readonly,caps,security,"guildsync"]),uid]
                with patch.object(qa.subprocess,"run",side_effect=[CompletedProcess([],0,stdout=o) for o in outputs]) as runner:
                    qa.local_checks(argparse.Namespace(compose_check=True),report)
                    self.assertEqual(runner.call_args.args[0],("docker","exec","a"*64,"id","-u"))
                self.assertEqual(report.data["results"][0]["status"],expected)

    def test_single_guild_raid_series_uses_canonical_route(self):
        for extra in ([],["--guild-id","g1"]):
            args=qa.parse_args(["--url","https://example.org","--guild-pages","--role","admin",*extra])
            calls=[]
            def checked(report, client, issues, name, paths, *a, **kw):
                calls.append((name,paths))
                if name=="Existing authenticated session":
                    return qa.Reply(200,email.message.Message(),b"",1)
                return None
            with patch.object(qa,"check",side_effect=checked):
                qa.run_http(args,args.url,self.report(),"TEST_SESSION")
            expected=("/guild/events/series","/guild/g1/series") if extra else ("/guild/events/series",)
            self.assertIn(("Raid series",expected),calls)

    def test_service_checks_report_restarts_and_database_exposure(self):
        from subprocess import CompletedProcess
        for db_ports, bot_state, expected in [
            ({}, "running", ("PASS","PASS","PASS","PASS")),
            ({"5432/tcp":[{"HostIp":"0.0.0.0","HostPort":"5432"}]}, "restarting",
             ("FAIL","PASS","PASS","FAIL")),
        ]:
            with self.subTest(db_ports=db_ports, bot_state=bot_state):
                report=self.report()
                outputs=[]
                for idx,fields in enumerate([
                    ["running","healthy",0,0,db_ports],
                    ["running",None,0,0,{}],
                    ["running",None,0,0,{}],
                    [bot_state,None,1 if bot_state=="restarting" else 0,7,{}],
                ]):
                    outputs.extend([str(idx+1)*64,"\n".join(json.dumps(x) for x in fields)])
                with patch.object(qa.subprocess,"run",side_effect=[
                    CompletedProcess([],0,stdout=o) for o in outputs
                ]) as runner:
                    qa.service_checks(argparse.Namespace(service_check=True,expect_discord=True),report)
                self.assertEqual(tuple(x["status"] for x in report.data["results"]),expected)
                self.assertEqual(report.data["results"][3]["restart_count"],7)
                self.assertEqual(report.data["results"][0]["published_ports"],bool(db_ports))
                self.assertNotIn("HostIp",json.dumps(report.data))
                self.assertNotIn("HostPort",json.dumps(report.data))
                for call in runner.call_args_list:
                    self.assertIn(call.args[0][1],("compose","inspect"))

    def test_service_checks_required_optional_and_duplicate_containers(self):
        from subprocess import CompletedProcess
        for required,expected in [(False,"SKIP"),(True,"FAIL")]:
            report=self.report()
            with patch.object(qa.subprocess,"run",side_effect=[
                CompletedProcess([],0,stdout=o) for o in ["","a"*64+"\n"+"b"*64,"",""]
            ]):
                qa.service_checks(argparse.Namespace(service_check=True,expect_discord=required),report)
            self.assertEqual([x["status"] for x in report.data["results"]],["FAIL","FAIL","FAIL",expected])
        report=self.report()
        with patch.object(qa.subprocess,"run") as runner:
            qa.service_checks(argparse.Namespace(service_check=False,expect_discord=False),report)
        runner.assert_not_called()
        self.assertEqual(report.data["results"],[])
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            qa.parse_args(["--url","https://example.org","--expect-discord"])
