"""Bounded, non-destructive live QA for an operator-selected Guildwatch origin."""
import argparse
import datetime as dt
import getpass
import html.parser
import json
import os
import re
import ssl
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import (HTTPRedirectHandler, HTTPSHandler, ProxyHandler,
                            Request, build_opener)

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 2 * 1024 * 1024
DENIED = (403, 404)
MAX_REQUESTS = 150


def origin(value, allow_loopback_http=False):
    p = urlsplit(value)
    if (p.username is not None or p.password is not None or not p.hostname
            or p.path not in ("", "/") or p.query or p.fragment
            or not p.netloc.isascii() or any(c.isspace() for c in value)):
        raise ValueError("Supply an HTTPS origin without credentials, path or query")
    port = p.port
    if p.scheme != "https" and not (allow_loopback_http and p.scheme == "http"
                                   and p.hostname in ("localhost", "127.0.0.1", "::1")):
        raise ValueError("HTTPS required; HTTP is allowed only for explicit loopback testing")
    host = p.hostname.lower()
    if ":" in host:
        host = "[" + host + "]"
    default = 443 if p.scheme == "https" else 80
    return p.scheme + "://" + host + (":" + str(port) if port and port != default else "")


def same_origin(url, base):
    try:
        p = urlsplit(url)
        return origin(p.scheme + "://" + p.netloc, True) == base
    except ValueError:
        return False


def relative(url):
    p = urlsplit(url)
    return p.path or "/" + (("?" + p.query) if p.query else "") if not p.path else p.path + (("?" + p.query) if p.query else "")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass
class Reply:
    status: int
    headers: object
    body: bytes
    elapsed_ms: float
    blocked_redirect: bool = False


class ResponseTooLarge(ValueError):
    """Bounded response could not be fully inspected."""


class Client:
    def __init__(self, base, cookie="", timeout=8, delay=0.25):
        self.base = base
        self.cookie = cookie
        self.timeout = timeout
        self.delay = delay
        self.count = 0
        self.stopped = False
        # Ignore ambient HTTP proxies and never auto-follow redirects or persist cookies.
        self.opener = build_opener(ProxyHandler({}), NoRedirect(),
                                   HTTPSHandler(context=ssl.create_default_context()))

    def get(self, paths):
        allowed = set(paths)
        current = paths[0]
        started = time.monotonic()
        elapsed = 0.0
        for _ in range(4):
            if (self.stopped or self.count >= MAX_REQUESTS
                    or current not in allowed or not current.startswith("/")
                    or current.startswith("//") or "\\" in current):
                raise RuntimeError("Request budget or route policy exceeded")
            url = self.base + current
            if not same_origin(url, self.base):
                raise RuntimeError("Origin policy exceeded")
            if self.count:
                time.sleep(self.delay)
            self.count += 1
            hop_started = time.monotonic()
            headers = {"User-Agent": "Guildwatch-Live-QA/1", "Accept": "*/*",
                       "Accept-Encoding": "identity"}
            if self.cookie:
                headers["Cookie"] = "session=" + self.cookie
            try:
                response = self.opener.open(Request(url, headers=headers, method="GET"),
                                            timeout=self.timeout)
            except HTTPError as exc:
                response = exc
            with response:
                status = response.code
                if status == 429:
                    self.stopped = True
                if status in (301, 302, 303, 307, 308):
                    elapsed += time.monotonic()-hop_started
                    target = urljoin(url, response.headers.get("Location", ""))
                    dest = relative(target)
                    if (not same_origin(target, self.base) or dest not in allowed
                            or dest == current or urlsplit(target).fragment):
                        return Reply(status, response.headers, b"",
                                     elapsed*1000, True)
                    current = dest
                    continue
                # Bound body and total receive time; urllib socket timeout is per read.
                chunks = []
                size = 0
                while True:
                    if time.monotonic()-started > self.timeout*2:
                        raise TimeoutError("Response deadline exceeded")
                    chunk = response.read(min(65536, LIMIT+1-size))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > LIMIT:
                        raise ResponseTooLarge("Response exceeds size limit")
                return Reply(status, response.headers, b"".join(chunks),
                             (elapsed+time.monotonic()-hop_started)*1000)
        raise RuntimeError("Redirect limit exceeded")


class Assets(html.parser.HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.external = 0
        self.base_tag = False

    def check(self, value):
        value = (value or "").strip()
        if not value or value.startswith(("#", "data:")):
            return
        try:
            if not same_origin(urljoin(self.base + "/", value), self.base):
                self.external += 1
        except ValueError:
            self.external += 1

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base":
            self.base_tag = True
        if tag in ("script", "img", "iframe", "embed", "audio", "video", "source", "track", "input"):
            self.check(a.get("src"))
        if tag == "object":
            self.check(a.get("data"))
        if tag == "video":
            self.check(a.get("poster"))
        if tag == "link" and set((a.get("rel") or "").lower().split()) & {
                "stylesheet", "icon", "preload", "modulepreload", "prefetch",
                "preconnect", "dns-prefetch", "manifest", "apple-touch-icon"}:
            self.check(a.get("href"))
        if tag in ("img", "source"):
            # External absolute/network-relative candidates, including mixed data srcsets.
            for candidate in re.findall(r"(?:https?:)?//[^\s,]+", a.get("srcset") or "", re.I):
                self.check(candidate)
        for value in re.findall(r"url\(\s*['\"]?([^)'\"\s]+)", a.get("style") or "", re.I):
            self.check(value)

    handle_startendtag = handle_starttag


class Report:
    def __init__(self, args):
        self.data = {"schema": 1, "utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                     "operator_supplied_commit": args.commit or None,
                     "observed_version": None, "profile": args.role,
                     "p0_staging_operator_attested": bool(getattr(args, "p0_staging", False)),
                     "mode": "bounded GET-only; optional isolated local checks",
                     "results": []}

    def add(self, issues, name, status, detail, **metrics):
        self.data["results"].append({"issues": issues, "check": name, "status": status,
                                     "detail": detail, **metrics})

    def summary(self):
        return {s: sum(x["status"] == s for x in self.data["results"])
                for s in ("PASS", "FAIL", "SKIP", "MANUAL")}

    def write(self, directory):
        # Never replace a prior report or include response bodies, paths, cookies or headers.
        directory.mkdir(mode=0o700, parents=False, exist_ok=False)
        self.data["summary"] = self.summary()
        lines = ["# Guildwatch Live-QA", "", "UTC: " + self.data["utc"],
                 "Version: " + (self.data["observed_version"] or "unknown"),
                 "Operator-supplied commit: " + (self.data["operator_supplied_commit"] or "unknown"),
                 "Profile: " + self.data["profile"], "",
                 "PASS is evidence for one check, not acceptance of an entire issue.",
                 "SKIP and MANUAL are not PASS. GET may refresh application caches or sessions.",
                 "", "## Summary", "",
                 ", ".join(k + ": " + str(v) for k, v in self.summary().items()),
                 "", "## Findings", ""]
        for x in self.data["results"]:
            lines.append("- **" + x["status"] + "** #" +
                         ", #".join(map(str, x["issues"])) + " — " + x["check"] +
                         ": " + x["detail"])
            metrics = {k:v for k,v in x.items() if k not in ("issues","check","status","detail")}
            if metrics:
                lines.append("  Metrics: " + json.dumps(metrics, ensure_ascii=False))
        for filename, content in (("report.json", json.dumps(self.data, indent=2, ensure_ascii=False)),
                                  ("report.md", "\n".join(lines)+"\n")):
            fd = os.open(directory / filename, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)


def check(report, client, issues, name, paths, expected=(200,), html=False):
    if client.stopped:
        report.add(issues, name, "SKIP", "HTTP 429 received; no further requests in this profile")
        return None
    try:
        reply = client.get(paths)
    except ResponseTooLarge:
        report.add(issues, name, "FAIL", "Response exceeds QA inspection limit", limit_bytes=LIMIT)
        return None
    except (OSError, URLError, ValueError, RuntimeError) as exc:
        report.add(issues, name, "FAIL", "Transport or response-policy error: " + type(exc).__name__)
        return None
    ok = reply.status in expected and not reply.blocked_redirect
    if html and reply.status == 200:
        ok = ok and "text/html" in reply.headers.get("Content-Type", "").lower()
    report.add(issues, name, "PASS" if ok else "FAIL",
               "Expected HTTP " + "/".join(map(str, expected)) +
               ("; redirect blocked" if reply.blocked_redirect else ""),
               http_status=reply.status, elapsed_ms=round(reply.elapsed_ms, 2), body_bytes=len(reply.body))
    if ok and html and reply.status == 200:
        parser = Assets(client.base)
        parser.feed(reply.body.decode("utf-8", errors="replace"))
        report.add([45], name + " markup assets",
                   "PASS" if not parser.external and not parser.base_tag else "FAIL",
                   "Static HTML only; runtime network coverage requires browser mode",
                   external_references=parser.external, unexpected_base_tag=parser.base_tag)
    return reply if ok else None


def hsts_policy_ok(headers):
    values = headers.get_all("Strict-Transport-Security", [])
    if len(values) != 1:
        return False
    # Accept only the expected HSTS policy and known flag directives. Reject
    # ambiguous repeated fields/directives and malformed or unbounded numbers.
    seen = set()
    max_age = None
    for raw in values[0].split(";"):
        directive = raw.strip()
        if not directive:
            continue
        name, sep, value = directive.partition("=")
        name = name.strip().lower()
        if name in seen:
            return False
        seen.add(name)
        if name == "max-age":
            value = value.strip()
            match = re.fullmatch(r'([0-9]{1,20})|"([0-9]{1,20})"', value)
            if not sep or not match:
                return False
            max_age = int(match.group(1) or match.group(2))
        elif name not in ("includesubdomains", "preload") or sep:
            return False
    return max_age is not None and max_age >= 31536000


def headers(report, reply, https):
    h = reply.headers
    csp = {}
    policies = h.get_all("Content-Security-Policy", [])
    unique_directives = True
    for directive in (policies[0] if len(policies) == 1 else "").split(";"):
        words = directive.split()
        if words:
            name = words[0].lower()
            if name in csp:
                unique_directives = False
            csp.setdefault(name, set(words[1:]))
    required = {"default-src":{"'self'"}, "script-src":{"'self'"},
                "object-src":{"'none'"}, "frame-ancestors":{"'none'"},
                "base-uri":{"'none'"}, "form-action":{"'self'"},
                "connect-src":{"'self'"}, "img-src":{"'self'","data:"},
                "font-src":{"'self'"}, "media-src":{"'self'"}}
    # script-src can inherit default-src. No external, wildcard or unsafe script sources.
    csp_ok = len(policies) == 1 and unique_directives and all(bool(csp.get(k, csp.get("default-src", set()) if k == "script-src" else set()))
                 and csp.get(k, csp.get("default-src", set()) if k == "script-src" else set()) <= v
                 for k,v in required.items())
    # More-specific CSP fetch directives override their parent/default source
    # list. Check each explicitly present override against the app's local-only
    # policy; inline styles (but not scripts) are intentional. An empty list
    # or 'none' is more restrictive and safe here.
    local = {"'self'", "'none'"}
    style = local | {"'unsafe-inline'"}
    overrides = {
        "script-src-elem": local, "script-src-attr": local,
        "style-src": style, "style-src-elem": style, "style-src-attr": style,
        "child-src": local, "frame-src": local, "worker-src": local,
        "manifest-src": local, "prefetch-src": local,
    }
    csp_ok = csp_ok and all(csp[k] <= allowed for k, allowed in overrides.items() if k in csp)
    cache = {v.strip().lower() for field in h.get_all("Cache-Control", []) for v in field.split(",")}
    # Multiple list-valued Cache-Control fields are combined, not ignored.
    # Fail closed on contradictory public/cacheable/unknown directives.
    cache_ok = {"private", "no-store"} <= cache <= {
        "private", "no-store", "no-cache", "max-age=0", "s-maxage=0",
        "must-revalidate", "proxy-revalidate",
    }
    def single_header(name, expected):
        return [v.strip().lower() for v in h.get_all(name, [])] == [expected]
    checks = [("CSP", csp_ok), ("Frame protection", single_header("X-Frame-Options", "deny")),
              ("MIME protection", single_header("X-Content-Type-Options", "nosniff")),
              ("Referrer privacy", single_header("Referrer-Policy", "no-referrer")),
              ("Private no-store", cache_ok)]
    if https:
        checks.append(("HSTS", hsts_policy_ok(h)))
    else:
        report.add([85], "HSTS", "SKIP", "Explicit loopback HTTP mode")
    for name, ok in checks:
        report.add([85,45], name, "PASS" if ok else "FAIL", "Expected application security policy")
    cookies = [c for c in h.get_all("Set-Cookie", []) if c.lower().startswith("session=")]
    if not cookies:
        report.add([34,85], "Session cookie flags", "SKIP", "No session cookie emitted by this response")
    else:
        flags = [[part.strip().lower() for part in c.split(";")[1:] if part.strip()] for c in cookies]
        def good_flags(parts):
            names = [part.partition("=")[0].strip() for part in parts]
            return (len(names) == len(set(names)) and "httponly" in parts
                    and "samesite=lax" in parts and ("secure" in parts or not https))
        good = all(good_flags(parts) for parts in flags)
        report.add([34,85], "Session cookie flags", "PASS" if good else "FAIL",
                   "HttpOnly, SameSite=Lax and Secure on HTTPS")


def json_body(reply):
    if not reply or "application/json" not in reply.headers.get("Content-Type", "").lower():
        return None
    try:
        return json.loads(reply.body)
    except (ValueError, UnicodeError):
        return None


def calendar(report, reply):
    if not reply:
        return
    lines = reply.body.decode("utf-8", errors="replace").splitlines()
    unfolded = []
    for line in lines:
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    uids = [l[4:] for l in unfolded if l.startswith("UID:")]
    n = unfolded.count("BEGIN:VEVENT")
    ok = ("text/calendar" in reply.headers.get("Content-Type","").lower()
          and bool(unfolded) and unfolded[0]=="BEGIN:VCALENDAR"
          and unfolded[-1]=="END:VCALENDAR" and n==unfolded.count("END:VEVENT")
          and len(uids)==n and len(set(uids))==n and all(uids)
          and sum(l.startswith("DTSTART:") for l in unfolded)==n)
    report.add([44,80], "Public ICS structure", "PASS" if ok else "FAIL",
               "Structure and unique UIDs in one snapshot; stability across edits requires isolated test",
               events=n)


def p0_read_checks(args, report, client, role):
    """Probe each canonical and legacy path independently; never submit a form."""
    if not getattr(args, "p0_staging", False):
        return
    guild = "/guild/" + args.guild_id
    owner_only = [
        ("Roles", ("/settings/roles", guild + "/roles")),
        ("Invitations", ("/settings/guild/access", guild + "/settings/access")),
        ("Calendar access", ("/settings/guild/calendar-access", guild + "/settings/calendar-access")),
    ]
    for name, paths in owner_only:
        for i, path in enumerate(paths):
            allowed = role == "admin"
            # Allow the known equivalent route as a redirect only for positive checks.
            routes = (path, paths[1-i]) if allowed else (path,)
            check(report, client, [37,79,85,179], name + " " + ("canonical" if i == 0 else "legacy"),
                  routes, (200,) if allowed else DENIED, html=allowed)
    if role in ("anonymous", "outsider"):
        for name, path in (
            ("Private guild canonical", "/guild"),
            ("Private roster canonical", "/guild/roster"),
            ("Private recipes canonical", "/guild/recipes"),
            ("Private roster legacy", guild + "/roster"),
            ("Private recipes legacy", guild + "/recipes"),
            ("Private calendar API", "/api/v1/guilds/" + args.guild_id + "/events"),
            ("Private public-feed URL", guild + "/calendar.ics"),
        ):
            check(report, client, [35,37,79,85], name, (path,), DENIED)
    if getattr(args, "expect_loot_disabled", False):
        for path, label in (("/guild/modules/loot", "canonical"), (guild + "/modules/loot", "legacy")):
            check(report, client, [106,85], "Disabled loot " + label, (path,), DENIED)
    report.add([179], "Matrix mutation and GUI locks", "MANUAL",
               "GET checks do not prove either HTTP 409 mutation lock or GUI lock; inspect CI and isolated owner rehearsal")
    report.add([105,106,79], "Stateful acceptance", "MANUAL",
               "Use disposable accounts and fixtures for export/delete, module/worker effects and actual token revocation")


def check_http_redirect(report, base, timeout=8):
    """Probe only the selected canonical hostname on port 80; never follow or send cookies."""
    hostname = urlsplit(base).hostname
    http_host = "[" + hostname + "]" if ":" in hostname else hostname
    http_url = "http://" + http_host + "/login"
    expected_location = base + "/login"
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        try:
            response = opener.open(Request(http_url, headers={
                "User-Agent": "Guildwatch-Live-QA/1", "Accept": "*/*",
            }, method="GET"), timeout=timeout)
        except HTTPError as exc:
            response = exc
        with response:
            status = response.code
            locations = response.headers.get_all("Location", [])
            exact_target = locations == [expected_location]
            sets_cookie = bool(response.headers.get_all("Set-Cookie", []))
        ok = status in (301, 302, 303, 307, 308) and exact_target and not sets_cookie
        report.add([85], "Plain HTTP redirect", "PASS" if ok else "FAIL",
                   "Port 80 GET /login must redirect exactly to canonical HTTPS /login without setting cookies; not followed",
                   http_status=status, canonical_target=exact_target, sets_cookie=sets_cookie)
        return ok
    except (OSError, URLError, ValueError, RuntimeError) as exc:
        report.add([85], "Plain HTTP redirect", "FAIL",
                   "Transport or response-policy error: " + type(exc).__name__)
        return False


def run_http(args, base, report, cookie):
    anon = Client(base, delay=args.delay)
    reply = check(report, anon, [33,71,82], "Health", ("/health",))
    data = json_body(reply)
    version = data.get("version") if isinstance(data, dict) else None
    valid = (isinstance(data, dict) and data.get("status")=="ok"
             and isinstance(version,str) and re.fullmatch(r"[0-9A-Za-z.+-]{1,64}",version))
    report.add([33,82], "Health contract", "PASS" if valid else "FAIL",
               "JSON status=ok and a bounded version field")
    if valid:
        report.data["observed_version"] = version
    if args.expected_version:
        report.add([82], "Expected version", "PASS" if valid and version==args.expected_version else "FAIL",
                   "Compare deployed health version to operator expectation")
    if getattr(args, "p0_staging", False) and (not valid or version != args.expected_version):
        report.add([85], "Staging target preflight", "FAIL", "Health/version mismatch; no further probes")
        return anon, []
    if getattr(args, "check_http_redirect", False):
        # HTTPS health and expected version have already passed. The plain HTTP
        # probe is anonymous, not part of the authenticated client, and has no redirects.
        time.sleep(args.delay)
        if not check_http_redirect(report, base):
            report.add([85], "Staging target preflight", "FAIL", "HTTP redirect failed; no further HTTP probes")
            return anon, []
        time.sleep(args.delay)
    for name, paths in (("Landing DE", ("/?lang=de",)), ("Landing EN", ("/?lang=en",))):
        page = check(report, anon, [33,72,73], name, paths, html=True)
        if page and name == "Landing DE":
            headers(report, page, base.startswith("https:"))
    for name, paths in (("Anonymous dashboard", ("/dashboard",)),
                        ("Anonymous account", ("/account","/settings/account")),
                        ("Anonymous characters", ("/my-characters","/settings/my-characters")),
                        ("Anonymous admin", ("/admin","/settings/admin")),
                        ("Anonymous diagnostics", ("/admin/diagnostics","/settings/admin/diagnostics")),
                        ("Anonymous audit", ("/security-audit","/settings/admin/security-audit"))):
        check(report, anon, [34,37,85,106], name, paths, DENIED)
    check(report, anon, [75,85], "Retired upload endpoint", ("/api/v1/sync/qa-probe",), (410,))
    check(report, anon, [45,85], "Invalid local asset signature",
          ("/assets/local/qa/invalid",), (404,))
    events = check(report, anon, [37,73], "Public calendar API", ("/api/v1/events",))
    if events:
        payload = json_body(events)
        report.add([73], "Public API contract",
                   "PASS" if isinstance(payload,dict) and isinstance(payload.get("snapshots"),list) else "FAIL",
                   "Public snapshot collection shape only; hidden-event content not inferred")
    guild = "/guild/" + args.guild_id if args.guild_id else "/guild"
    if args.expect_private:
        for name, paths in (("Anonymous private guild", (guild,"/guild")),
                            ("Anonymous private roster", (guild+"/roster","/guild/roster")),
                            ("Anonymous private recipes", (guild+"/recipes","/guild/recipes")),
                            ("Anonymous private events API", ("/api/v1/guilds/"+args.guild_id+"/events",)),
                            ("Anonymous private ICS", (guild+"/calendar.ics",))):
            check(report, anon, [35,37,73,79], name, paths, DENIED)
    if args.public_ics:
        calendar(report, check(report, anon, [44,80], "Public ICS", (guild+"/calendar.ics",)))
    p0_read_checks(args, report, anon, "anonymous")
    browser_pages = [("Landing", ("/?lang=de",))]
    active = anon
    if cookie and not anon.stopped:
        active = Client(base, cookie, delay=args.delay)
        session_page = check(report, active, [34], "Existing authenticated session", ("/dashboard",), html=True)
        if session_page:
            p0_read_checks(args, report, active, args.role)
            browser_pages = [("Dashboard", ("/dashboard",))]
            headers(report, session_page, base.startswith("https:"))
            for name, paths in (("Account", ("/account","/settings/account")),
                                ("My characters", ("/my-characters","/settings/my-characters"))):
                check(report, active, [35,40,41,105], name, paths, html=True)
                browser_pages.append((name,paths))
            for name, paths in (("Admin", ("/admin","/settings/admin")),
                                ("Diagnostics", ("/admin/diagnostics","/settings/admin/diagnostics")),
                                ("Audit", ("/security-audit","/settings/admin/security-audit"))):
                check(report, active, [37,71,106], name, paths,
                      (200,) if args.role=="admin" else DENIED, html=args.role=="admin")
                if args.role=="admin":
                    browser_pages.append((name,paths))
            if args.role=="outsider" and args.expect_private:
                check(report, active, [35,37], "Outsider private guild", (guild,"/guild"), DENIED)
                check(report, active, [37], "Outsider private API",
                      ("/api/v1/guilds/"+args.guild_id+"/events",), DENIED)
        else:
            report.add([34,37,106], "Authenticated coverage", "SKIP", "Session not established; no role checks follow")
            return active, []
    elif args.role != "anonymous":
        report.add([34,37], "Authenticated coverage", "SKIP", "Anonymous profile rate-limited; no session used")
        return anon, []
    if args.guild_pages and args.role!="outsider" and not active.stopped:
        routes = [("Guild overview", (guild+"/overview","/guild/overview"), [35,38]),
                  ("Raid calendar", (guild,"/guild"), [40,44]),
                  ("Calendar month", (guild+"/month","/guild/month"), [44,46]),
                  ("Roster", (guild+"/roster","/guild/roster"), [35,37]),
                  ("Recipes", (guild+"/recipes","/guild/recipes"), [38]),
                  ("Loot", (guild+"/modules/loot","/guild/modules/loot"), [70])]
        if args.role in ("admin","raidlead"):
            routes.append(("Raid series", ("/guild/events/series",guild+"/series") if args.guild_id else ("/guild/events/series",), [64]))
        if args.character:
            name = quote(args.character, safe="")
            char = guild+"/character/"+name
            alias = "/guild/character/"+name
            for tab in ("specializations","professions","history"):
                query = "?tab="+tab
                routes.append(("Character "+tab, (char+query,alias+query), [38,39,70]))
            if args.role in ("member","raidlead","admin"):
                routes.append(("Own wishlist", (guild+"/wishlist/"+name,"/guild/wishlist/"+name), [69]))
        for name, paths, issues in routes:
            page = check(report, active, issues, name, paths, html=True)
            if page:
                browser_pages.append((name, paths))
        report.add([35,38,39,69,70], "Character data accuracy", "MANUAL",
                   "Compare actual Armory/game data and expected visibility; HTTP 200 is not correctness")
    else:
        report.add([35,38,39,44,64,69,70], "Guild page coverage", "SKIP",
                   "Use --guild-pages with a guild ID and optional owned character; GET may refresh caches")
    if args.samples and not active.stopped:
        # Sequential smoke timings, not a load test; no performance target asserted.
        # Prioritize representative guild pages when explicitly selected,
        # rather than spending the sample budget on admin/account pages.
        priority = ("Guild overview", "Roster", "Recipes", "Raid calendar", "Dashboard")
        pages = sorted(browser_pages, key=lambda p: priority.index(p[0]) if p[0] in priority else len(priority)) if args.guild_pages else browser_pages
        for name, paths in pages[:5]:
            times = []
            for _ in range(args.samples):
                try:
                    response = active.get(paths)
                    if response.status != 200 or response.blocked_redirect:
                        break
                    times.append(response.elapsed_ms)
                except (OSError, ValueError, RuntimeError):
                    break
            if times:
                ordered = sorted(times)
                p95 = ordered[(95*len(ordered)+99)//100-1]
                report.add([86,176], name+" sequential timings", "PASS" if len(times)==args.samples else "FAIL",
                           "Small sequential sample, excludes intentional delays; no cold-cache or concurrent load claim",
                           count=len(times), median_ms=round(statistics.median(times),2),
                           p95_ms=round(p95,2))
            else:
                report.add([86,176], name+" sequential timings", "FAIL", "No successful timing sample")
    return active, browser_pages


def browser_checks(args, base, report, client, pages):
    if not args.browser or client.stopped or not pages:
        report.add([45,46], "Runtime browser checks", "SKIP", "Optional browser mode not selected or HTTP coverage blocked")
        return
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        report.add([45,46], "Runtime browser checks", "SKIP", "Install optional Playwright and Chromium")
        return
    budget = 300
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for width in (375,768,1280):
                    context = browser.new_context(viewport={"width":width,"height":850},
                                                  service_workers="block", has_touch=width==375)
                    try:
                        if not hasattr(context,"route_web_socket"):
                            report.add([45,46],"Runtime browser checks","SKIP","Playwright with WebSocket interception required")
                            return
                        context.route_web_socket("**/*",lambda ws:ws.close())
                        if client.cookie:
                            context.add_cookies([{"name":"session","value":client.cookie,
                                                  "url":base+"/","httpOnly":True,
                                                  "secure":base.startswith("https:"),"sameSite":"Lax"}])
                        for name, paths in pages:
                            if budget<=0 or client.stopped:
                                report.add([45,46],"Remaining browser pages","SKIP","Browser request budget or rate limit reached")
                                return
                            counters = {"external":0,"mutation":0,"other":0,"failed_resource":0}
                            allowed = set(paths)
                            def route_request(route):
                                nonlocal budget
                                req = route.request
                                url = req.url
                                if req.method not in ("GET","HEAD"):
                                    counters["mutation"]+=1
                                    route.abort()
                                    return
                                if not same_origin(url,base):
                                    counters["external"]+=1
                                    route.abort()
                                    return
                                path = urlsplit(url).path
                                static = path.startswith(("/static/","/assets/local/")) or path in ("/site/logo.png","/favicon.ico")
                                if budget<=0 or client.stopped or not (relative(url) in allowed or static):
                                    counters["other"]+=1
                                    route.abort()
                                    return
                                budget-=1
                                route.continue_()
                            context.route("**/*",route_request)
                            page = context.new_page()
                            def response_seen(response):
                                if response.status==429:
                                    client.stopped=True
                                if response.status>=400 and response.request.resource_type!="document":
                                    counters["failed_resource"]+=1
                            page.on("response",response_seen)
                            try:
                                response=page.goto(base+paths[0],wait_until="load",timeout=12000)
                                dimensions=page.evaluate("({w:document.documentElement.clientWidth,s:document.documentElement.scrollWidth})")
                                ok=bool(response and response.status==200 and dimensions["w"]>0
                                        and dimensions["s"]<=dimensions["w"]+1
                                        and not any(counters.values()))
                                report.add([45,46],name+" browser "+str(width)+"px",
                                           "PASS" if ok else "FAIL",
                                           "Initial load only; external and non-read requests blocked; no clicks",
                                           viewport=width,document_width=dimensions["w"],
                                           scroll_width=dimensions["s"],**counters)
                            except Exception as exc:
                                report.add([45,46],name+" browser "+str(width)+"px","FAIL",
                                           "Browser navigation error: "+type(exc).__name__,**counters)
                            finally:
                                page.close()
                                context.unroute("**/*",route_request)
                    finally:
                        context.close()
            finally:
                browser.close()
    except Exception as exc:
        report.add([45,46],"Browser runtime","FAIL","Browser unavailable or failed: "+type(exc).__name__)


def local_checks(args, report):
    if args.compose_check:
        def command(*args):
            return subprocess.run(args,cwd=ROOT,capture_output=True,text=True,timeout=15,check=True).stdout.strip()
        try:
            command("docker","compose","config","--quiet")
            container=command("docker","compose","ps","-q","guildwatch")
            if not re.fullmatch(r"[0-9a-f]{12,64}",container):
                raise ValueError("Expected one running web container")
            template="{{json .State.Running}}\n{{json .HostConfig.ReadonlyRootfs}}\n{{json .HostConfig.CapDrop}}\n{{json .HostConfig.SecurityOpt}}\n{{json .Config.User}}"
            fields=[json.loads(line) for line in command("docker","inspect","--format",template,container).splitlines()]
            running,readonly,caps,security,user=fields
            # Resolve the configured named user in the running container.
            # Do not pass --user: id must run with Docker's default user.
            uid=command("docker","exec",container,"id","-u") if running is True else ""
            configured=str(user).split(":")[0]
            non_root=bool(configured and uid.isdigit() and int(uid)>0
                          and (not configured.isdigit() or int(configured)==int(uid)))
            dropped="ALL" in (caps or [])
            no_new_privileges=any(x in ("no-new-privileges","no-new-privileges:true","no-new-privileges=true") for x in (security or []))
            good=(running is True and readonly is True and dropped and no_new_privileges and non_root)
            report.add([33,75,85],"Compose web container hardening","PASS" if good else "FAIL",
                       "Docker inspection and id -u with configured user; read-only rootfs, dropped capabilities, no-new-privileges",
                       running=running is True, readonly=readonly is True, cap_drop_all=dropped,
                       no_new_privileges=no_new_privileges, non_root=non_root,
                       uid=int(uid) if uid.isdigit() else None)
        except (OSError,subprocess.SubprocessError,ValueError,TypeError) as exc:
            report.add([33,75,85],"Compose web container hardening","FAIL","Inspection failed: "+type(exc).__name__)
    else:
        report.add([33,75,85],"Compose inspection","SKIP","Optional local Docker inspection not selected")



def service_checks(args, report):
    if not args.service_check:
        return
    def command(*argv):
        return subprocess.run(argv,cwd=ROOT,capture_output=True,text=True,timeout=15,check=True).stdout.strip()

    template = (
        "{{json .State.Status}}\n"
        "{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}}\n"
        "{{json .State.ExitCode}}\n{{json .RestartCount}}\n{{json .HostConfig.PortBindings}}"
    )
    for service in ("postgres", "guildwatch", "worker", "discord-bot"):
        issues = [33, 75, 176] if service != "discord-bot" else [41, 71, 176]
        optional = service == "discord-bot" and not args.expect_discord
        name = "Compose " + service + " service"
        try:
            container = command("docker","compose","--profile","discord","ps","--all","-q",service)
            if not container:
                report.add(issues,name,"SKIP" if optional else "FAIL",
                           "Optional service not created" if optional else "Required service absent")
                continue
            if not re.fullmatch(r"[0-9a-f]{12,64}",container):
                raise ValueError("Expected exactly one container")
            state, health, exit_code, restarts, ports = [
                json.loads(line) for line in command("docker","inspect","--format",template,container).splitlines()
            ]
            if (state not in ("created","running","paused","restarting","removing","exited","dead")
                    or health not in (None,"starting","healthy","unhealthy")
                    or type(exit_code) is not int or exit_code < 0
                    or type(restarts) is not int or restarts < 0
                    or (ports is not None and not isinstance(ports,dict))):
                raise ValueError("Unexpected container state")
            published = bool(ports and any(ports.values()))
            metrics = {"state":state,"health":health,"exit_code":exit_code,"restart_count":restarts}
            if service == "postgres":
                metrics["published_ports"] = published
                ok = state == "running" and health == "healthy" and not published
                detail = "Database process running, healthcheck healthy, no published host ports"
            else:
                ok = state == "running" and health not in ("starting","unhealthy")
                detail = "Process state only; integration readiness and worker job success require separate evidence"
            if optional and state in ("created","exited"):
                report.add(issues,name,"SKIP","Optional bot not running; use --expect-discord if required",**metrics)
            else:
                report.add(issues,name,"PASS" if ok else "FAIL",detail,**metrics)
        except (OSError,subprocess.SubprocessError,ValueError,TypeError) as exc:
            report.add(issues,name,"FAIL","Inspection failed: "+type(exc).__name__)


MANUAL = [
    ([33,83,84],"Fresh-host setup, one-time token and independent installation/recovery"),
    ([34,35,37,79],"Real OAuth login/logout/recovery, membership and rank transitions, legacy-key revocation and role matrix"),
    ([38,39,40,69,70,72],"Compare actual Armory professions/talents, spec defaults, BiS/history and translation completeness"),
    ([41,42,43,61,62,63,66],"Real Discord OAuth, buttons, icons, opt-in role/nickname/DM changes and deduplication"),
    ([44,64,65,68,80],"Create/edit/signup/limits/waitlist/series/DST/raid groups; verify persistent IDs and ICS across changes"),
    ([45,46,74],"Runtime navigation and assets beyond initial load, real touch/keyboard devices, all themes"),
    ([54],"Authenticated Warcraft Logs Forever API probe from Control Center; no automatic API credential use"),
    ([55,56,57,58,59,60,67],"Development pending per roadmap; no live acceptance claimed"),
    ([71,73],"Compare diagnostics to actual jobs and confirm hidden/private content with known fixtures"),
    ([85,105,106],"Full security audit, isolated CSRF/negative write tests, privacy export/deletion and module/worker toggles"),
    ([75,76,77,78,80,107],"Isolated upgrade, legacy config and hostname migration, rollback; no production cutover"),
    ([47],"Signed update/negative signature tests and isolated upgrade/restart/rollback; external data protection is operator responsibility"),
    ([86,176],"Representative host benchmarks, concurrent HTTP load only on isolated instance, optimize measured bottlenecks"),
    ([102,109],"Operator branch-protection evidence and safe branch cleanup review; no GitHub mutation"),
    ([82,83,87,108],"Reviewed release artifact, signed release, docs verification and explicit operator approval"),
]


def parse_args(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url",required=True,help="Exact operator-controlled HTTPS origin")
    p.add_argument("--allow-loopback-http",action="store_true",help="Only for local CI/test server")
    p.add_argument("--role",choices=("anonymous","outsider","member","raidlead","admin"),default="anonymous",
                   help="Non-anonymous prompts for an existing test session cookie; no login performed")
    p.add_argument("--guild-id")
    p.add_argument("--p0-staging", action="store_true", help="Extra isolated private-guild P0 read probes")
    p.add_argument("--confirm-isolated", action="store_true", help="Attest separate test instance, accounts and data; not verified by this tool")
    p.add_argument("--check-http-redirect", action="store_true", help="Isolated anonymous P0 probe: port 80 /login must redirect to canonical HTTPS /login")
    p.add_argument("--expect-loot-disabled", action="store_true", help="Probe both loot routes when disabled on staging")
    p.add_argument("--expect-private",action="store_true")
    p.add_argument("--public-ics",action="store_true",help="Check explicitly enabled public feed")
    p.add_argument("--guild-pages",action="store_true",help="Opt into pages that may refresh Armory/cache data")
    p.add_argument("--character",help="Existing own test character; only used with --guild-pages")
    p.add_argument("--browser",action="store_true",help="Optional bounded Playwright initial-load tests")
    p.add_argument("--samples",type=int,choices=range(0,6),default=0,help="Optional sequential timings, maximum five samples")
    p.add_argument("--delay",type=float,default=0.25,help="HTTP delay 0.25–5 seconds")
    p.add_argument("--compose-check",action="store_true",help="Inspect current checkout's Compose web service; no changes")
    p.add_argument("--service-check",action="store_true",help="Inspect Compose database, web, worker and optional bot service states")
    p.add_argument("--expect-discord",action="store_true",help="Require the optional Discord service to be running with --service-check")
    p.add_argument("--expected-version")
    p.add_argument("--commit",help="Operator-supplied deployed commit SHA, not remotely attested")
    p.add_argument("--output",type=Path,default=Path("guildwatch-qa-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")))
    args=p.parse_args(argv)
    if args.p0_staging and not (args.confirm_isolated and args.expect_private and args.guild_id
                                and args.commit and len(args.commit) == 40 and args.expected_version
                                and not args.guild_pages):
        p.error("--p0-staging requires --confirm-isolated, --expect-private, --guild-id, full SHA, --expected-version and no --guild-pages")
    if args.expect_loot_disabled and not args.p0_staging:
        p.error("--expect-loot-disabled requires --p0-staging")
    if args.expect_discord and not args.service_check:
        p.error("--expect-discord requires --service-check")
    try:
        args.url=origin(args.url,args.allow_loopback_http)
    except ValueError as exc:
        p.error(str(exc))
    if args.check_http_redirect and not (args.p0_staging and args.role == "anonymous"
                                         and args.url.startswith("https://") and args.confirm_isolated):
        p.error("--check-http-redirect requires isolated anonymous HTTPS --p0-staging")
    if not 0.25<=args.delay<=5:
        p.error("--delay must be between 0.25 and 5")
    if args.guild_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",args.guild_id):
        p.error("Invalid guild ID")
    if (args.expect_private or args.public_ics) and not args.guild_id:
        p.error("Guild ID required for selected checks")
    if args.expect_private and args.public_ics:
        p.error("Private guild and public ICS expectations are mutually exclusive")
    if args.expect_private and args.guild_pages and args.role in ("anonymous","outsider"):
        p.error("Private positive page checks require an authorized test role")
    if args.character and (not args.guild_pages or len(args.character)>200 or
                           any(c in "/\\" or ord(c)<32 for c in args.character)):
        p.error("Character requires guild pages and a valid name")
    if args.commit and not re.fullmatch(r"[0-9a-fA-F]{7,64}",args.commit):
        p.error("Commit must be a hexadecimal SHA")
    if args.expected_version and not re.fullmatch(r"[0-9A-Za-z.+-]{1,64}",args.expected_version):
        p.error("Invalid expected version")
    if args.output.exists() or not args.output.parent.is_dir():
        p.error("Output must be a new directory under an existing parent")
    if args.role!="anonymous" and not args.url.startswith("https:"):
        p.error("Session-cookie checks require HTTPS")
    return args


def main(argv=None):
    args=parse_args(argv)
    cookie=""
    if args.role!="anonymous":
        if not sys.stdin.isatty():
            raise SystemExit("Interactive terminal required for test session cookie")
        cookie=getpass.getpass("Existing test session cookie VALUE (not a password): ")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,4096}",cookie):
            raise SystemExit("Invalid session cookie format")
    report=Report(args)
    client,pages=run_http(args,args.url,report,cookie)
    browser_checks(args,args.url,report,client,pages)
    local_checks(args,report)
    service_checks(args,report)
    for issues,detail in MANUAL:
        report.add(issues,"Remaining acceptance","MANUAL",detail)
    report.write(args.output)
    print(json.dumps(report.summary()))
    print("Reports written to new directory:",args.output)
    return 1 if report.summary()["FAIL"] else 0


if __name__=="__main__":
    sys.exit(main())
