"""Shared Blizzard settings. Explicit connections are authoritative."""
import json
from database import execute_portable
from env_compat import setting
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

def validate(client, secret, origin):
    if not isinstance(client,str) or not 1<=len(client)<=256 or any(not 33<=ord(c)<=126 or c==":" for c in client):
        raise ValueError("Invalid client ID")
    if not isinstance(secret,str) or not 1<=len(secret)<=512 or any(not 33<=ord(c)<=126 for c in secret):
        raise ValueError("Invalid client secret")
    p=urlsplit(origin)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.path or p.query or p.fragment or len(origin)>300 or any(ord(c)<33 for c in origin):
        raise ValueError("Invalid HTTPS origin")
    return dict(client=client,secret=secret,origin=origin)

def settings(db=None):
    if db is not None:
        row=execute_portable(db,"SELECT value FROM portal_config WHERE name='blizzard_settings'").fetchone()
        if row:
            return json.loads(row[0])
    else:
        if setting("GUILDWATCH_DB_BACKEND","sqlite") != "sqlite" or setting("GUILDWATCH_DATABASE_URL") or setting("GUILDWATCH_DATABASE_URL_FILE"):
            raise RuntimeError("Explicit database connection required for Blizzard settings")
        path=Path(setting("GUILDWATCH_DB","/data/calendar.db"))
        if path.is_file():
            try:
                with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=4) as connection:
                    row=connection.execute("SELECT value FROM portal_config WHERE name='blizzard_settings'").fetchone()
                    if row:return json.loads(row[0])
            except sqlite3.Error:
                pass
            finally:
                if 'connection' in locals():connection.close()
    return dict(client=os.getenv("BLIZZARD_CLIENT_ID",""),secret=os.getenv("BLIZZARD_CLIENT_SECRET",""),origin=os.getenv("GUILDWATCH_PUBLIC_ORIGIN") or os.getenv("GUILDWATCH_PASSKEY_ORIGIN",""))

def configured():
    s=settings()
    return bool(s["client"] and s["secret"])

def save(db, config):
    execute_portable(db,"INSERT INTO portal_config VALUES ('blizzard_settings',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps(config),))


def public_origin(config, environ=None):
    """Use configured origin, never a deployment-specific hostname."""
    origin = (config.get("origin") or setting("GUILDWATCH_PUBLIC_URL", environ=environ)).rstrip("/")
    if not origin:
        return ""
    return validate("origin-check", "origin-check", origin)["origin"]


def settings_for(connect):
    with connect() as db:
        return settings(db)


def configured_for(connect):
    cfg = settings_for(connect)
    return bool(cfg["client"] and cfg["secret"])
