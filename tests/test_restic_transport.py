"""Real restic REST protocol round-trip over a local verified TLS fixture."""
import contextlib
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_external_backup import host

transport=host.transport


class RestFixture(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def serve(self):
        if self.headers.get("Authorization")!=self.server.expected_auth:
            self.send_error(403)
            return
        self.server.requests.append((self.command,self.path))
        if self.server.redirect:
            self.send_response(302)
            self.send_header("Location","http://127.0.0.1:1/leak")
            self.send_header("Content-Length","0")
            self.end_headers()
            return
        if not self.path.startswith("/repo/"):
            self.send_error(404)
            return
        relative=self.path[len("/repo"):]
        if not transport.allowed(self.command,relative):
            self.send_error(405)
            return
        root=self.server.repository
        if relative=="/config":
            path=root/"config"
        else:
            fields=relative.strip("/").split("/")
            path=root.joinpath(*fields)
            if fields[0]=="data" and len(fields)==2:
                path=root/"data"/fields[1][:2]/fields[1]
        if self.command=="POST":
            path.parent.mkdir(parents=True,exist_ok=True)
            data=self.rfile.read(int(self.headers["Content-Length"]))
            path.write_bytes(data)
            self.respond(200,b"")
        elif self.command=="DELETE":
            path.unlink(missing_ok=True)
            self.respond(200,b"")
        elif path.is_dir():
            paths=path.rglob("*") if path.name=="data" else path.iterdir()
            listing=[dict(name=f.name,size=f.stat().st_size) for f in paths if f.is_file()]
            self.respond(200,json.dumps(listing).encode(),"application/vnd.x.restic.rest.v2")
        elif path.is_file():
            data=path.read_bytes()
            match=re.fullmatch(r"bytes=(\d+)-(\d*)",self.headers.get("Range",""))
            if match:
                start=int(match[1])
                end=int(match[2]) if match[2] else len(data)-1
                self.respond(206,data[start:end+1],range_header=f"bytes {start}-{min(end,len(data)-1)}/{len(data)}")
            else:
                self.respond(200,data)
        else:
            self.respond(404,b"")

    def respond(self,status,data,mime="application/octet-stream",range_header=None):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        if range_header:
            self.send_header("Content-Range",range_header)
        self.end_headers()
        if self.command!="HEAD":
            self.wfile.write(data)

    do_GET=serve
    do_HEAD=serve
    do_POST=serve
    do_DELETE=serve


@contextlib.contextmanager
def tls_fixture(root, conf, repository):
    cert,key=root/"cert.pem",root/"key.pem"
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                    "-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1",
                    "-keyout",str(key),"-out",str(cert)],check=True,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert,key)
    with http.server.ThreadingHTTPServer(("127.0.0.1",0),RestFixture) as server:
        server.daemon_threads=True
        server.socket=tls.wrap_socket(server.socket,server_side=True)
        server.repository=repository
        server.expected_auth=transport.basic(conf["username"],conf["server_password"])
        server.requests=[]
        server.redirect=False
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            client_tls=ssl.create_default_context(cafile=str(cert))
            with patch.object(transport.ssl,"create_default_context",return_value=client_tls):
                yield server,dict(conf,repository=f"rest:https://127.0.0.1:{server.server_port}/repo/")
        finally:
            server.shutdown()
            thread.join(timeout=2)


class RestTransportTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.repository=self.root/"repository"
        self.conf=dict(repository=str(self.repository),username="fixture-user",
                       server_password="fixture-server-value",password="fixture-encryption-value")

    def test_relay_route_and_redirect_restrictions(self):
        with tls_fixture(self.root,self.conf,self.repository) as (upstream,conf):
            with transport.guarded_environment(conf,host.restic_env(conf)) as env:
                self.assertNotEqual(env["RESTIC_REST_PASSWORD"],conf["server_password"])
                port=int(env["RESTIC_REPOSITORY"].split(":")[-1].strip("/"))
                headers={"Authorization":transport.basic("relay",env["RESTIC_REST_PASSWORD"])}
                def request(method,path,authorized=True):
                    with contextlib.closing(http.client.HTTPConnection("127.0.0.1",port,timeout=5)) as client:
                        client.request(method,path,headers=headers if authorized else {})
                        response=client.getresponse()
                        response.read()
                        return response.status,response.getheader("Location")
                self.assertEqual(request("GET","/config",False)[0],403)
                self.assertEqual(request("DELETE","/snapshots/"+"a"*64)[0],405)
                self.assertEqual(request("GET","/../config")[0],405)
                self.assertEqual(upstream.requests,[])
                upstream.redirect=True
                self.assertEqual(request("GET","/config"),(502,None))
                self.assertEqual(upstream.requests,[("GET","/repo/config")])

    @unittest.skipUnless(shutil.which("restic"),"requires actual restic binary")
    def test_real_restic_through_https_relay(self):
        subprocess.run([host.RESTIC,"init"],env=host.restic_env(self.conf),check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
        archive=self.root/"archive.dump"
        archive.write_bytes(b"fixture database archive"*100)
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        with tls_fixture(self.root,self.conf,self.repository) as (upstream,conf):
            with archive.open("rb") as file:
                snapshot=host.transfer(conf,file,archive.stat().st_size,digest)
            self.assertRegex(snapshot,r"^[a-f0-9]{8,64}$")
            self.assertTrue(any(method=="POST" and path.startswith("/repo/snapshots/") for method,path in upstream.requests))
            self.assertTrue(all(method!="DELETE" or path.startswith("/repo/locks/") for method,path in upstream.requests))
            self.assertTrue(any(method=="GET" and "/data/" in path for method,path in upstream.requests))
