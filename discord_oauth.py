"""Discord OAuth account linking and administrator-managed bot configuration."""
from database import execute_portable, begin_raid_write, raid_write_lock, named_rows
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from flask import abort, flash, g, redirect, render_template, request, session, url_for
from discord_support import snowflake, link_guild, link_member, account_link
from security import audit

API = "https://discord.com/api/v10"
AUTHORIZE = "https://discord.com/oauth2/authorize"
CALLBACK = "/auth/discord/callback"
SCHEMA = """
CREATE TABLE IF NOT EXISTS discord_oauth_flows (
 state TEXT PRIMARY KEY, sid TEXT NOT NULL, subject TEXT NOT NULL,
 verifier TEXT NOT NULL, fingerprint TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS discord_oauth_profiles (
 discord_id TEXT PRIMARY KEY REFERENCES discord_account_links(discord_id) ON DELETE CASCADE,
 avatar TEXT NOT NULL, server_id TEXT NOT NULL, verified INTEGER NOT NULL
);
"""

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def config(db):
    row = execute_portable(db,"SELECT value FROM portal_config WHERE name='discord_oauth'").fetchone()
    return json.loads(row[0]) if row else dict(client="", secret="", token=os.getenv("DISCORD_BOT_TOKEN",""), enabled=False, membership=True)

def ready(cfg):
    return bool(cfg["enabled"] and cfg["client"] and cfg["secret"])

def public_config(cfg):
    return dict(client=cfg["client"], has_secret=bool(cfg["secret"]), has_token=bool(cfg["token"]), enabled=cfg["enabled"], membership=cfg["membership"])

def fingerprint(cfg):
    return digest(json.dumps(cfg, sort_keys=True))

def api(path, authorization="", data=None):
    headers = {"Accept":"application/json", "User-Agent":"Guildwatch (https://github.com/Motrish/Guildwatch, 1)"}
    if authorization:
        headers["Authorization"] = authorization
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    with urlopen(Request(API+path, data=urlencode(data).encode() if data is not None else None, headers=headers), timeout=8) as response:
        return json.load(response)

def bot_api(cfg, path):
    if not cfg["token"]:
        raise ValueError("Missing bot token")
    return api(path, "Bot "+cfg["token"])

def bot_settings(connect):
    with connect() as db:
        return config(db)

def bot_invite(cfg, server_id=""):
    if not cfg["client"]:
        return ""
    args = dict(client_id=cfg["client"], scope="bot applications.commands", permissions="93184", integration_type="0")
    if snowflake(server_id,False):
        args.update(guild_id=server_id, disable_guild_select="true")
    return AUTHORIZE+"?"+urlencode(args)

def eligible_servers(db, uid):
    return [r[0] for r in execute_portable(db,"SELECT server_id FROM discord_config WHERE enabled=1") if link_guild(db,r[0]) and link_member(db,link_guild(db,r[0]),uid)]

def profile(db, link):
    if not link:
        return None
    row = execute_portable(db,"SELECT avatar,server_id,verified FROM discord_oauth_profiles WHERE discord_id=?", (link["discord_id"],)).fetchone()
    return dict(avatar=row[0], server_id=row[1], verified=row[2]) if row else None

def catalog(cfg, server_id=""):
    try:
        servers=bot_api(cfg,"/users/@me/guilds?limit=200")
        servers=[dict(id=s["id"],name=str(s["name"])[:100]) for s in servers if snowflake(s.get("id"),False)]
        channels=bot_api(cfg,"/guilds/"+server_id+"/channels") if any(s["id"]==server_id for s in servers) else []
        channels=[dict(id=c["id"],name=str(c["name"])[:100]) for c in channels if c.get("type")==0 and snowflake(c.get("id"),False)]
        return dict(servers=sorted(servers,key=lambda x:x["name"].casefold()),channels=sorted(channels,key=lambda x:x["name"].casefold()),error=False)
    except (OSError,ValueError,TypeError,KeyError):
        return dict(servers=[],channels=[],error=True)

def consume_flow(db,state,sid,subject,expected_fingerprint,now):
    raid_write_lock(db)
    named_rows(db)
    flow=execute_portable(db,"SELECT * FROM discord_oauth_flows WHERE state=?",(state,)).fetchone()
    if not flow or flow["sid"]!=sid or flow["subject"]!=subject or flow["expires"]<=now or not hmac.compare_digest(flow["fingerprint"],expected_fingerprint):
        return None
    if execute_portable(db,"DELETE FROM discord_oauth_flows WHERE state=? AND sid=? AND subject=? AND expires>?",(state,sid,subject,now)).rowcount!=1:
        return None
    return flow

def install(bp, app, connect, rate, write_user, require_login):
    def origin():
        from blizzard_config import settings
        with connect() as db:
            value=settings(db)["origin"] or app.config.get("BNET_ORIGIN")
        if not value or not value.startswith("https://") or request.host_url.rstrip("/")!=value:
            abort(400,"Discord benötigt die konfigurierte öffentliche HTTPS-Adresse.")
        return value

    def back(message):
        flash(message)
        return redirect(url_for("portal.account",_anchor="discord-account"))

    @bp.post("/admin/discord")
    @bp.post("/settings/admin/discord")
    def discord_oauth_settings():
        if not g.user or not g.user["admin"] or not g.site_id:
            abort(403)
        rate("discord-admin:"+str(g.user["id"]),12,600)
        with connect() as db:
            old=config(db)
        client=request.form.get("client_id","").strip()
        secret=request.form.get("client_secret","") or (old["secret"] if client==old["client"] else "")
        token=request.form.get("bot_token","") or old["token"]
        cfg=dict(client=client,secret=secret,token=token,enabled="enabled" in request.form,membership="membership" in request.form)
        if not snowflake(client,False) or not re.fullmatch(r"[!-~]{1,512}",secret) or not re.fullmatch(r"[!-~]{1,512}",token):
            abort(400,"Gültige Discord Application-ID, Client-Secret und Bot-Token erforderlich.")
        origin()
        try:
            if str(bot_api(cfg,"/oauth2/applications/@me")["id"])!=client:
                raise ValueError()
        except (OSError,ValueError,KeyError,TypeError):
            abort(400,"Discord-Verbindungstest fehlgeschlagen: Bot-Token und Application-ID prüfen.")
        with connect() as db:
            user=write_user(db)
            if not user["admin"]:abort(403)
            if config(db)!=old:abort(409,"Discord-Konfiguration wurde geändert.")
            execute_portable(db,"INSERT INTO portal_config VALUES ('discord_oauth',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps(cfg),))
            execute_portable(db,"DELETE FROM discord_oauth_flows")
            execute_portable(db,"DELETE FROM discord_link_codes")
            audit(db,user["id"],"discord.oauth.settings")
        flash("Discord-Konfiguration gespeichert. Bei geändertem Bot-Token den Bot-Dienst neu starten.")
        return redirect(url_for("portal.admin_section", section="discord",_anchor="discord-integration"))

    @bp.post("/account/discord/link")
    @bp.post("/settings/account/discord/link")
    def discord_link_account():
        require_login()
        rate("discord-oauth:"+str(g.user["id"]),8,600)
        redirect_uri=origin()+CALLBACK
        state=secrets.token_urlsafe(32)
        verifier=secrets.token_urlsafe(48)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        with connect() as db:
            user=write_user(db)
            cfg=config(db)
            if not ready(cfg) or not eligible_servers(db,user["id"]):
                return back("Discord-Integration oder Gildenzugang nicht verfügbar.")
            if account_link(db,user["id"]):
                return back("Trenne zunächst die bestehende Discord-Verknüpfung.")
            sid=digest(session["sid"])
            execute_portable(db,"DELETE FROM discord_oauth_flows WHERE expires<=? OR sid=?",(int(time.time()),sid))
            execute_portable(db,"INSERT INTO discord_oauth_flows VALUES (?,?,?,?,?,?)",(digest(state),sid,user["subject"],verifier,fingerprint(cfg),int(time.time())+600))
        scope="identify guilds.members.read" if cfg["membership"] else "identify"
        url=AUTHORIZE+"?"+urlencode(dict(client_id=cfg["client"],response_type="code",redirect_uri=redirect_uri,scope=scope,state=state,code_challenge=challenge,code_challenge_method="S256",prompt="consent"))
        return render_template("discord_continue.html",authorization_url=url)

    @bp.get(CALLBACK)
    def discord_oauth_callback():
        require_login()
        redirect_uri=origin()+CALLBACK
        state=request.args.get("state","")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",state):
            abort(400,"Ungültiger Discord OAuth-State.")
        with connect() as db:
            user=write_user(db)
            cfg=config(db)
            flow=consume_flow(db,digest(state),digest(session["sid"]),user["subject"],fingerprint(cfg),time.time())
            if not flow or not ready(cfg):
                abort(400,"Discord-Anfrage ungültig oder abgelaufen.")
            servers=eligible_servers(db,user["id"])
            subject=user["subject"]
        if request.args.get("error"):
            return back("Discord-Autorisierung abgebrochen.")
        code=request.args.get("code","")
        if not code or len(code)>2048 or not servers:
            return back("Discord-Autorisierung oder Gildenzugang ungültig.")
        token=""
        try:
            token=api("/oauth2/token",data=dict(client_id=cfg["client"],client_secret=cfg["secret"],grant_type="authorization_code",code=code,redirect_uri=redirect_uri,code_verifier=flow["verifier"]))["access_token"]
            identity=api("/users/@me","Bearer "+token)
            did=identity["id"]
            if not snowflake(did,False):raise ValueError()
            username="".join(c for c in str(identity.get("global_name") or identity["username"])[:80] if c.isprintable()) or "Discord"
            avatar=identity.get("avatar") or ""
            if not re.fullmatch(r"(?:a_)?[0-9a-f]{32}",avatar):avatar=""
            verified=""
            if cfg["membership"]:
                for server in servers:
                    try:
                        api("/users/@me/guilds/"+server+"/member","Bearer "+token)
                        verified=server
                        break
                    except HTTPError as exc:
                        if exc.code!=404:raise
                if not verified:return back("Du bist kein Mitglied des verbundenen Gilden-Discords.")
            with connect() as db:
                user=write_user(db)
                current=eligible_servers(db,user["id"])
                if user["subject"]!=subject or config(db)!=cfg or not current or (cfg["membership"] and verified not in current):
                    return back("Gildenzugang oder Konfiguration wurde geändert.")
                if execute_portable(db,"SELECT 1 FROM discord_account_links WHERE subject=? OR discord_id=?",(subject,did)).fetchone():
                    return back("Dieses Discord- oder Battle.net-Konto ist bereits verknüpft.")
                from raid_signup import guest_cleanup
                guest_cleanup(db,did,uid=user["id"],limit=app.config["GUILD_STORAGE_LIMIT"])
                execute_portable(db,"INSERT INTO discord_account_links VALUES (?,?,?,?)",(subject,did,username,int(time.time())))
                execute_portable(db,"INSERT INTO discord_oauth_profiles VALUES (?,?,?,?)",(did,avatar,verified,int(time.time())))
                execute_portable(db,"DELETE FROM discord_link_codes WHERE discord_id=?",(did,))
                audit(db,user["id"],"discord.oauth.link",link_guild(db,verified) if verified else None)
        except (OSError,ValueError,KeyError,TypeError):
            return back("Discord-Verbindung fehlgeschlagen. Bitte erneut versuchen.")
        finally:
            if token:
                try:api("/oauth2/token/revoke",data=dict(client_id=cfg["client"],client_secret=cfg["secret"],token=token,token_type_hint="access_token"))
                except (OSError,ValueError,TypeError):pass
        return back("Discord-Konto erfolgreich verknüpft.")
