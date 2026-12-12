"""Battle.net-only browser authentication. OAuth tokens remain in memory."""
import hashlib
import os
import time
import secrets
from urllib.parse import urlencode
from urllib.request import Request
from armory import read_json
from battlenet import configured, redirect_uri, exchange, account_characters

SCHEMA = """
CREATE TABLE IF NOT EXISTS bnet_identity (
    subject TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS bnet_auth_flow (
    binding TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    payload TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bnet_recovery (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    digest TEXT NOT NULL UNIQUE,
    expires INTEGER NOT NULL
);
"""

def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def authorization_url(origin, state):
    return "https://oauth.battle.net/authorize?" + urlencode({
        "client_id": os.environ["BLIZZARD_CLIENT_ID"],
        "response_type": "code", "scope": "openid wow.profile",
        "redirect_uri": redirect_uri(origin), "state": state,
    })

def identity(token):
    info = read_json(Request("https://oauth.battle.net/userinfo", headers={
        "Authorization": "Bearer " + token, "Accept": "application/json",
    }))
    subject = info.get("sub")
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255 or any(ord(c) < 33 or ord(c) > 126 for c in subject):
        raise ValueError("Invalid Battle.net subject")
    tag = info.get("battletag")
    if not isinstance(tag, str) or not 1 <= len(tag) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in tag):
        tag = "Battle.net"
    return subject, tag

def create_recovery_token(connect, username):
    token = secrets.token_urlsafe(32)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if not row:
            raise SystemExit("User not found")
        db.execute("INSERT INTO bnet_recovery VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET digest=excluded.digest,expires=excluded.expires",
                   (row[0], digest(token), int(time.time()) + 900))
    return token
