"""Operator-paired, short-lived QA sessions for isolated test deployments only."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from flask import abort, g, redirect, render_template_string, request, session, url_for

from database import begin_raid_write
from security import audit

APPROVAL = "qa_browser_approval"
PREFIX = "qa:"
PAIR_SECONDS = 600
SESSION_SECONDS = 7200
CODE = re.compile(r"[A-Za-z0-9_-]{32}")


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def configured_origin():
    if os.environ.get("GUILDWATCH_QA_LOGIN_ENABLED") != "1":
        return None
    if os.environ.get("GUILDWATCH_DEPLOYMENT_ENV") != "test":
        return None
    origin = os.environ.get("GUILDWATCH_QA_LOGIN_ORIGIN", "")
    try:
        parts = urlsplit(origin)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or origin != "https://" + parts.netloc
                or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?", parts.netloc)
                or (parts.port is not None and not 1 <= parts.port <= 65535)):
            return None
    except ValueError:
        return None
    public = os.environ.get("GUILDWATCH_PUBLIC_ORIGIN", "")
    if public and public.rstrip("/") != origin:
        return None
    return origin


def valid_request():
    origin = configured_origin()
    return bool(origin and request.is_secure and request.host_url.rstrip("/") == origin)


def credential(subject, origin):
    return PREFIX + digest(origin + "\n" + subject)


def valid_credential(value, subject):
    return bool(isinstance(value,str) and value.isascii() and valid_request()
                and hmac.compare_digest(value, credential(subject, configured_origin())))


def approve(connect, code, user_id=None):
    """CLI only. The code identifies a browser, not a bearer login token."""
    origin = configured_origin()
    if not origin or not CODE.fullmatch(code):
        raise SystemExit("QA mode/origin invalid, or malformed pairing code.")
    with connect() as db:
        begin_raid_write(db)
        if not db.execute("SELECT 1 FROM portal_config WHERE name='site_guild'").fetchone():
            raise SystemExit("Configure the isolated test guild first.")
        if user_id is None:
            rows = db.execute("SELECT u.id FROM users u JOIN bnet_identity b ON b.user_id=u.id WHERE u.admin=1 ORDER BY u.id").fetchall()
            if len(rows) != 1:
                raise SystemExit("Exactly one linked admin required; specify --user-id for an existing test account.")
            user_id = rows[0][0]
        if not db.execute("SELECT 1 FROM users u JOIN bnet_identity b ON b.user_id=u.id WHERE u.id=%s", (user_id,)).fetchone():
            raise SystemExit("Existing Battle.net-linked test account required.")
        value = json.dumps(dict(code=digest(code), user_id=user_id, origin=origin, expires=int(time.time())+PAIR_SECONDS))
        db.execute("INSERT INTO portal_config(name,value) VALUES (%s,%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (APPROVAL,value))
        audit(db,user_id,"qa.login.approve")
    return user_id


def revoke(connect):
    """Operator-only revocation; no normal Battle.net sessions are affected."""
    with connect() as db:
        begin_raid_write(db)
        db.execute("DELETE FROM portal_config WHERE name=%s",(APPROVAL,))
        count=db.execute("DELETE FROM web_sessions WHERE credential LIKE %s",(PREFIX+"%",)).rowcount
        audit(db,None,"qa.login.revoke")
    return count


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Guildwatch QA pairing</title>
<h1>Guildwatch QA pairing</h1>
<p>Isolated test deployment only. No Battle.net credentials required.</p>
<p>Ask the test-host operator to approve this browser using the code below. Valid for 10 minutes.</p>
<pre id="qa-code">{{ code }}</pre>
<form method="post"><input type="hidden" name="csrf" value="{{ csrf }}"><button>Complete approved login</button></form>
<p>This request does not authenticate you until the operator explicitly approves it.</p></html>"""


def install(bp, connect, rate):
    @bp.route("/qa/login", methods=["GET","POST"])
    def qa_login():
        if not valid_request():
            abort(404)
        if g.user:
            abort(409,"Log out before starting QA pairing.")
        now=int(time.time())
        pairing=session.get("qa_pair")
        if (not isinstance(pairing,dict) or not isinstance(pairing.get("code"),str)
                or not CODE.fullmatch(pairing["code"]) or type(pairing.get("expires")) is not int
                or pairing["expires"]<=now):
            if request.method=="POST":
                abort(403,"QA pairing expired.")
            pairing=dict(code=secrets.token_urlsafe(24),expires=now+PAIR_SECONDS)
            session["qa_pair"]=pairing
        if request.method=="GET":
            session.setdefault("csrf",secrets.token_urlsafe(24))
            return render_template_string(PAGE,code=pairing["code"],csrf=session["csrf"])
        rate("qa-pair:"+digest(pairing["code"]),maximum=12,window=600)
        with connect() as db:
            begin_raid_write(db)
            row=db.execute("SELECT value FROM portal_config WHERE name=%s FOR UPDATE",(APPROVAL,)).fetchone()
            if not row:
                abort(403,"QA pairing has not been approved.")
            approval=json.loads(row[0])
            origin=configured_origin()
            if (approval["expires"]<=now or approval["origin"]!=origin
                    or not hmac.compare_digest(approval["code"],digest(pairing["code"]))):
                abort(403,"QA pairing invalid or expired.")
            user=db.execute("SELECT u.id,b.subject FROM users u JOIN bnet_identity b ON b.user_id=u.id WHERE u.id=%s",(approval["user_id"],)).fetchone()
            if not user:
                abort(403)
            db.execute("DELETE FROM portal_config WHERE name=%s",(APPROVAL,))
            sid=secrets.token_urlsafe(32)
            db.execute("DELETE FROM web_sessions WHERE expires<=%s",(now,))
            db.execute("INSERT INTO web_sessions VALUES (%s,%s,%s,%s,%s)",(digest(sid),user[0],now+SESSION_SECONDS,1,credential(user[1],origin)))
            audit(db,user[0],"qa.login.paired")
        session.clear()
        session["sid"]=sid
        session.permanent=True
        return redirect(url_for("portal.dashboard"),code=303)
