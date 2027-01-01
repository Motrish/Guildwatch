"""Operator-paired, short-lived QA sessions for isolated test deployments only."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from flask import abort, g, redirect, render_template_string, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadSignature

from database import begin_raid_write
from security import audit

APPROVAL = "qa_browser_approval"
PREFIX = "qa:"
PAIR_SECONDS = 600
SESSION_SECONDS = 7 * 24 * 60 * 60
QA_EXPIRES = "qa_expires"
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


class _QaCookieInterface(SecureCookieSessionInterface):
    """Separate signing namespace and absolute browser expiry for paired QA."""
    salt = "guildwatch-qa-session-v1"

    def get_expiration_time(self, app, session):
        return datetime.fromtimestamp(session[QA_EXPIRES], tz=timezone.utc)


class QaSessionInterface(SecureCookieSessionInterface):
    """Keep regular Flask session signing and 12-hour lifetime unchanged."""
    qa_cookie = _QaCookieInterface()

    def open_session(self, app, request):
        regular = super().open_session(app, request)
        if regular is None or regular or not valid_request():
            return regular
        value = request.cookies.get(self.get_cookie_name(app))
        if not value:
            return regular
        serializer = self.qa_cookie.get_signing_serializer(app)
        if serializer is None:
            return regular
        try:
            data = serializer.loads(value, max_age=SESSION_SECONDS)
        except BadSignature:
            return regular
        if (isinstance(data, dict) and isinstance(data.get("sid"), str)
                and type(data.get(QA_EXPIRES)) is int
                and int(time.time()) < data[QA_EXPIRES] <= int(time.time()) + SESSION_SECONDS):
            return self.session_class(data)
        return regular

    def save_session(self, app, session, response):
        if (valid_request() and isinstance(session.get("sid"), str)
                and type(session.get(QA_EXPIRES)) is int
                and session[QA_EXPIRES] > int(time.time())):
            return self.qa_cookie.save_session(app, session, response)
        # Do not re-sign a QA cookie in the regular signing namespace.
        if QA_EXPIRES in session:
            session.clear()
        return super().save_session(app, session, response)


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



QA_LOG_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Guildwatch QA diagnostics</title>
<h1>Docker diagnostic events · QA only</h1>
<p><a href="{{ url_for('portal.dashboard') }}">Dashboard</a> · <a href="{{ url_for('portal.qa_logs') }}">Refresh</a></p>
<p>Read-only, allowlisted host log events. No raw log messages, credentials, command execution or container control. Collection status is not a service health verdict.</p>
{% if snapshot %}<p>Snapshot: {{ stamp(snapshot.generated) }} UTC</p>
{% for service, data in snapshot.services.items() %}<section><h2>{{ service }}</h2>
<p>{{ data.status }} · {{ data.lines }} sampled lines · {{ data.events|length }} classified events (latest 100)</p>
<table><thead><tr><th>UTC</th><th>Event</th></tr></thead><tbody>
{% for row in data.events|reverse %}<tr><td>{{ stamp(row.at) }}</td><td>{{ row.event }}</td></tr>{% else %}<tr><td colspan="2">No classified events in this sample.</td></tr>{% endfor %}
</tbody></table></section>{% endfor %}
{% else %}<p role="status">No fresh valid snapshot. Start or check the isolated host collector.</p>{% endif %}</html>"""


def qa_logs_allowed():
    user = getattr(g, "user", None)
    expiry = session.get(QA_EXPIRES)
    return bool(os.environ.get("GUILDWATCH_QA_LOGS_ENABLED") == "1" and valid_request()
                and type(expiry) is int and int(time.time()) < expiry <= int(time.time()) + SESSION_SECONDS
                and user and user["admin"] and valid_credential(user["credential"], user["subject"]))

def install(bp, connect, rate):
    @bp.app_context_processor
    def qa_log_context():
        return {"qa_logs_available": qa_logs_allowed()}

    @bp.get("/qa/logs")
    def qa_logs():
        if not qa_logs_allowed():
            abort(404)
        from qa_log_feed import read_snapshot
        def stamp(value):
            return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return render_template_string(QA_LOG_PAGE, snapshot=read_snapshot(), stamp=stamp)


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
        session[QA_EXPIRES]=now+SESSION_SECONDS
        session.permanent=True
        return redirect(url_for("portal.dashboard"),code=303)
