"""Constrain restic's REST HTTP client to a single authenticated HTTPS origin.

restic's upstream HTTP client follows redirects. A private loopback relay
rejects every redirect and every non-REST route, sends upstream credentials
only to the configured HTTPS server, and never handles plaintext DB data.
"""
import base64
import contextlib
import hmac
import http.client
import http.server
import re
import secrets
import socket
import ssl
import threading
import urllib.parse

MAX_UPLOAD = 256 * 1024 * 1024
SOCKET_TIMEOUT = 30
BLOB = r"[a-f0-9]{64}"
LIST = re.compile(r"/(?:data|index|keys|locks|snapshots)/")
OBJECT = re.compile(r"/(data|index|keys|locks|snapshots)/(" + BLOB + r")")
PACK = re.compile(r"/data/([a-f0-9]{2})/(" + BLOB + r")")


def endpoint(value):
    p = urllib.parse.urlsplit(value)
    # No ambiguous path encoding, dot segments, or user information.
    parts = p.path[1:].removesuffix("/").split("/")
    if (p.scheme != "https" or not p.hostname or p.username is not None
            or p.password is not None or p.query or p.fragment or not p.path.startswith("/")
            or any(part in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._~-]+", part)
                   for part in parts)):
        raise ValueError("invalid restic endpoint")
    return p


def allowed(method, path):
    if path == "/config":
        return method in ("GET", "HEAD")
    if LIST.fullmatch(path):
        return method in ("GET", "HEAD")
    obj = OBJECT.fullmatch(path)
    pack = PACK.fullmatch(path)
    if pack and pack[1] != pack[2][:2]:
        return False
    if not (obj or pack):
        return False
    category = obj[1] if obj else "data"
    if method in ("GET", "HEAD"):
        return True
    if method == "POST":
        return category in ("data", "index", "snapshots", "locks")
    # restic removes its own transient repository locks. Never allow
    # deletion of a snapshot, pack, index, config, or key through this relay.
    return method == "DELETE" and category == "locks"


def basic(user, password):
    return "Basic " + base64.b64encode((user+":"+password).encode()).decode("ascii")


class LimitedReader:
    def __init__(self, source, remaining):
        self.source = source
        self.remaining = remaining

    def read(self, size=-1):
        if not self.remaining:
            return b""
        size = min(self.remaining, 65536 if size < 0 else size)
        data = self.source.read(size)
        if not data:
            raise OSError("incomplete relay request")
        self.remaining -= len(data)
        return data


class Relay(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 8

    def __init__(self, conf):
        self.target = endpoint(conf["repository"][5:])
        self.upstream_auth = basic(conf["username"], conf["server_password"])
        self.local_password = secrets.token_hex(32)
        self.local_auth = basic("relay", self.local_password)
        self.tls = ssl.create_default_context()
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(("127.0.0.1", 0), Handler)

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(SOCKET_TIMEOUT)
        return conn, addr

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # Never include upstream paths, headers, or exception text in logs.
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "GuildwatchBackupRelay"
    sys_version = ""

    def log_message(self, *args):
        pass

    def fail(self, status):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def relay(self):
        self.close_connection = True
        auth = self.headers.get_all("Authorization", [])
        if (len(auth) != 1 or not auth[0].isascii()
                or not hmac.compare_digest(auth[0], self.server.local_auth)):
            self.fail(403)
            return
        if not allowed(self.command, self.path):
            self.fail(405)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") is not None or len(lengths) > 1
                or (lengths and not re.fullmatch(r"[0-9]{1,10}", lengths[0]))):
            self.fail(400)
            return
        length = int(lengths[0]) if lengths else 0
        if (length > MAX_UPLOAD or (self.command != "POST" and length)
                or (self.command == "POST" and not lengths)):
            self.fail(413)
            return
        # The origin and path prefix are chosen by the trusted local operator,
        # not by a request header, absolute-form target, or upstream redirect.
        p = self.server.target
        headers = {"Authorization": self.server.upstream_auth, "Connection": "close",
                   "Accept-Encoding": "identity"}
        for name in ("Accept", "Content-Type", "Range"):
            values = self.headers.get_all(name, [])
            if len(values) > 1:
                self.fail(400)
                return
            if values:
                headers[name] = values[0]
        if self.command == "POST":
            headers["Content-Length"] = str(length)
        conn = http.client.HTTPSConnection(p.hostname, p.port or 443,
                                           timeout=SOCKET_TIMEOUT, context=self.server.tls)
        started = False
        try:
            conn.request(self.command, p.path.rstrip("/")+self.path,
                         body=LimitedReader(self.rfile, length) if self.command == "POST" else None,
                         headers=headers)
            response = conn.getresponse()
            # Do not forward Location or redirect to any host/scheme. Even
            # same-origin HTTP downgrades must not forward REST credentials.
            if 300 <= response.status < 400:
                self.fail(502)
                return
            safe_headers = {}
            for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                values = response.headers.get_all(name, [])
                if (len(values) > 1 or any(not v.isascii() or any(ord(c)<32 or ord(c)==127 for c in v) for v in values)
                        or (name == "Content-Length" and values and not re.fullmatch(r"[0-9]{1,19}", values[0]))):
                    self.fail(502)
                    return
                if values:
                    safe_headers[name] = values[0]
            self.send_response_only(response.status)
            started = True
            for name,value in safe_headers.items():
                self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                while chunk := response.read(65536):
                    self.wfile.write(chunk)
        except (OSError, ValueError, http.client.HTTPException):
            if not started:
                self.fail(502)
        finally:
            conn.close()

    do_GET = relay
    do_HEAD = relay
    do_POST = relay
    do_DELETE = relay


@contextlib.contextmanager
def guarded_environment(conf, env):
    # The local repository path is used only by the explicit in-process CI
    # fixture. Production configuration rejects all non-HTTPS backends.
    if not conf["repository"].startswith("rest:https://"):
        yield env
        return
    with Relay(conf) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            yield dict(env, RESTIC_REPOSITORY=f"rest:http://127.0.0.1:{server.server_port}/",
                       RESTIC_REST_USERNAME="relay", RESTIC_REST_PASSWORD=server.local_password)
        finally:
            server.shutdown()
            thread.join(timeout=2)
