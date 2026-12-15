"""Battle.net-only routes; local session authorization remains in portal.py."""
from database import execute_portable, begin_raid_write, raid_write_lock, named_rows
from database import consume_bnet_flow
import hmac
import json
import secrets
import sqlite3
import time
from urllib.error import HTTPError, URLError
from flask import abort, flash, g, redirect, render_template, request, session, url_for
import bnet_auth as auth
from blizzard_config import settings, validate, save
from armory import credentials
from battlenet import guild_slug, suggested_guild_slug, refresh_roster, revoke_verified
from security import audit
import privacy

def install_routes(bp, app, connect, one, rate, realm_identity, realm_parts, site_preferences, save_preferences, session_record, write_user):
    def config(db=None):
        if db is None:
            with connect() as connection:
                value=settings(connection)
        else:
            value=settings(db)
        if not value["origin"]:
            value["origin"]=app.config.get("BNET_ORIGIN","")
        return value

    def setup_allowed():
        token=request.form.get("token","")
        row=one("SELECT value FROM portal_config WHERE name='setup_token'")
        if not row:abort(403,"Setup-Code fehlt auf dem Server. Erzeuge einen neuen Code und lade die Einrichtung neu.")
        if not token or not hmac.compare_digest(row[0],auth.digest(token)):abort(403,"Setup-Code ungültig. Prüfe den einmaligen Code vom Docker-Host.")
        return auth.digest(token)

    def form_config():
        old=config()
        client=request.form.get("client_id","").strip() or old["client"]
        secret=request.form.get("client_secret","") or (old["secret"] if client==old["client"] else "")
        origin=request.form.get("origin","").strip() or old["origin"] or request.host_url.rstrip("/")
        try:
            value=validate(client,secret,origin)
            if origin!=request.host_url.rstrip("/"):raise ValueError()
        except ValueError:abort(400,"Gültige Blizzard-Zugangsdaten und exakte öffentliche HTTPS-Adresse erforderlich.")
        try:
            if not credentials(value,force=True):raise ValueError()
        except HTTPError as exc:
            app.logger.warning("Blizzard credential check HTTP %s",exc.code)
            if exc.code in (400,401,403):
                abort(400,"Blizzard hat die API-Zugangsdaten abgelehnt. Client-ID und Secret prüfen.")
            if exc.code==429:
                abort(429,"Blizzard-API-Limit erreicht. Später erneut versuchen.")
            abort(503,"Blizzard-API derzeit nicht verfügbar.")
        except (URLError,OSError):
            app.logger.warning("Blizzard credential check transport failure")
            abort(503,"Blizzard-API nicht erreichbar. DNS, Internetzugang und TLS auf dem Server prüfen.")
        except (ValueError,TypeError,KeyError,OverflowError):
            app.logger.warning("Blizzard credential check invalid response")
            abort(400,"Blizzard-Verbindungstest fehlgeschlagen. Ungültige API-Antwort.")
        return value

    def start(payload):
        cfg=config()
        try:
            cfg=validate(cfg["client"],cfg["secret"],cfg["origin"])
        except ValueError:abort(503,"Blizzard-API nicht eingerichtet.")
        if request.host_url.rstrip("/")!=cfg["origin"]:abort(400,"Battle.net benötigt die konfigurierte HTTPS-Adresse.")
        rate("oauth:"+str(request.remote_addr),40,600)
        binding=secrets.token_urlsafe(32);state=secrets.token_urlsafe(32)
        payload["config"]=auth.fingerprint(cfg)
        with connect() as db:
            begin_raid_write(db)
            execute_portable(db,"DELETE FROM bnet_auth_flow WHERE expires<=? OR binding=?",(int(time.time()),auth.digest(session.get("oauth_binding",""))))
            execute_portable(db,"INSERT INTO bnet_auth_flow VALUES (?,?,?,?)",(auth.digest(binding),auth.digest(state),json.dumps(payload),int(time.time())+600))
        session["oauth_binding"]=binding
        # Complete the local form submission before navigating to the identity
        # provider. Chromium also applies form-action to HTTP redirect chains.
        return render_template("bnet_continue.html",authorization_url=auth.authorization_url(cfg["origin"],state,cfg))

    def region():
        site=one("SELECT realm FROM guilds WHERE id=?",(g.site_id,)) if g.site_id else None
        value=realm_parts(site[0])["region"] if site else request.form.get("region","eu")
        value=value.lower()
        return value if value in ("eu","us") else ""

    def display(view,**kwargs):
        cfg=config()
        return render_template("portal.html",view=view,bnet_ready=bool(cfg["client"] and cfg["secret"] and cfg["origin"]),bnet_client=cfg["client"],bnet_origin=cfg["origin"] or request.host_url.rstrip("/"),**kwargs)

    @bp.route("/setup",methods=["GET","POST"])
    def setup():
        if one("SELECT 1 FROM users WHERE admin=1"):abort(404)
        existing=one("SELECT 1 FROM guilds LIMIT 1")
        if request.method=="GET":
            # Only expose readiness booleans, never the setup token or secret.
            return display("setup",existing=existing,
                           setup_code_ready=bool(one("SELECT 1 FROM portal_config WHERE name='setup_token'")),
                           setup_https=request.is_secure)
        if not request.is_secure:
            abort(400,"HTTPS erforderlich. Reverse Proxy und vertrauenswürdige Weiterleitungsheader prüfen.")
        rate("setup:"+str(request.remote_addr))
        token=setup_allowed()
        payload=dict(mode="setup",token=token,region=region())
        if not existing:
            name=request.form.get("name","").strip()
            realm=realm_identity(request.form.get("region"),request.form.get("ruleset"),request.form.get("faction"))
            raw=request.form.get("guild_slug","").strip().lower()
            slug=guild_slug(raw) if raw else suggested_guild_slug(name) if payload["region"] in ("eu","us") else ""
            if not 1<=len(name)<=200 or not realm:abort(400,"Gildenname, Region, Regelwerk und Fraktion sind erforderlich.")
            if request.form.get("guild_slug") and not slug:abort(400,"Ungültiger Gildenslug.")
            preferences=site_preferences()
            if preferences["registration"]=="guild" and (not slug or payload["region"] not in ("eu","us")):abort(400,"Für die Gildenregistrierung sind ein Blizzard-Gildenslug und eine unterstützte EU/US-Region erforderlich.")
            payload.update(name=name,realm=realm,slug=slug,preferences=preferences)
        cfg=config()
        if request.form.get("client_id") or request.form.get("client_secret") or request.form.get("origin"):
            value=form_config()
            with connect() as db:
                begin_raid_write(db)
                row=execute_portable(db,"SELECT value FROM portal_config WHERE name='setup_token'").fetchone()
                if not row or row[0]!=token or execute_portable(db,"SELECT 1 FROM users WHERE admin=1").fetchone():abort(403)
                save(db,value)
        elif not cfg["client"] or not cfg["secret"] or not cfg["origin"]:
            abort(400,"Blizzard-API konfigurieren.")
        return start(payload)

    @bp.route("/login",methods=["GET","POST"])
    def login():
        if g.user:return redirect(url_for("portal.dashboard"))
        if request.method=="POST":return start(dict(mode="login",region=region()))
        return display("login")

    @bp.route("/register",methods=["GET","POST"])
    def register():
        if g.preferences.get("registration")=="closed" or not one("SELECT 1 FROM users WHERE admin=1"):abort(403)
        return login()

    @bp.route("/recover",methods=["GET","POST"])
    def recover():
        if g.user:abort(403)
        if request.method=="POST":
            rate("recover:"+str(request.remote_addr))
            token=auth.digest(request.form.get("token",""))
            if not one("SELECT 1 FROM bnet_recovery WHERE digest=? AND expires>?",(token,int(time.time()))):abort(403)
            return start(dict(mode="recover",token=token,region=region()))
        return display("recover")

    @bp.post("/admin/blizzard")
    @bp.post("/settings/admin/blizzard")
    def blizzard_settings():
        if not g.user or not g.user["admin"]:abort(403)
        rate("blizzard-config:"+str(g.user["id"]),8,600)
        value=form_config()
        with connect() as db:
            user=write_user(db)
            if not user["admin"]:abort(403)
            old=config(db)
            # Subjects are scoped to the OAuth provider/client. No silent client switch.
            if old["client"]!=value["client"] and execute_portable(db,"SELECT 1 FROM bnet_identity LIMIT 1").fetchone():
                abort(409,"Client-ID kann bei verknüpften Konten nicht geändert werden.")
            save(db,value)
            audit(db,user["id"],"blizzard.settings")
        flash("Blizzard-Verbindung erfolgreich; Konfiguration gespeichert.")
        return redirect(url_for("portal.admin_section", section="blizzard"))

    @bp.post("/account/battlenet/start")
    @bp.post("/settings/account/battlenet/start")
    def battlenet_start():
        if not g.user:abort(403)
        r=request.form.get("region","")
        if r not in ("eu","us"):abort(400)
        return start(dict(mode="refresh",region=r,session=auth.digest(session["sid"])))

    @bp.post("/account/privacy/delete")
    @bp.post("/settings/account/privacy/delete")
    def privacy_delete():
        if not g.user:abort(403)
        if request.form.get("confirm") != "DELETE":abort(400)
        with connect() as db:
            user=write_user(db)
            if privacy.protected_account(db,user):abort(409)
        return start(dict(mode="delete",session=auth.digest(session["sid"])))

    @bp.get("/account/battlenet/callback")
    def battlenet_callback():
        cfg=config()
        if not cfg["origin"] or request.host_url.rstrip("/")!=cfg["origin"]:abort(403)
        state=request.args.get("state","");code=request.args.get("code","")
        binding=session.get("oauth_binding","")
        if not isinstance(binding,str) or not binding or not 0<len(state)<=200 or len(code)>4096:abort(403)
        with connect() as db:
            begin_raid_write(db)
            flow=consume_bnet_flow(db,auth.digest(binding),auth.digest(state),time.time())
            if not flow:abort(403)
        session.pop("oauth_binding",None)
        payload=json.loads(flow[1]);mode=payload["mode"]
        if payload["config"]!=auth.fingerprint(cfg):abort(403)
        if mode not in ("refresh","delete") and g.user:abort(403)
        target={"setup":"portal.setup","recover":"portal.recover","refresh":"portal.my_characters","delete":"portal.account"}.get(mode,"portal.login")
        if not code or request.args.get("error"):
            flash("Battle.net-Anmeldung abgebrochen.")
            return redirect(url_for(target))
        try:
            token=auth.exchange(code,cfg["origin"],cfg)
            subject,tag=auth.identity(token)
        except (OSError,ValueError,TypeError,KeyError):
            flash("Battle.net-Anmeldung fehlgeschlagen.")
            return redirect(url_for(target))
        if mode=="delete":
            # The user must return from a fresh OAuth authorization for the
            # same subject and the same still-valid local session.
            with connect() as db:
                user=write_user(db)
                if user["subject"]!=subject or auth.digest(session["sid"])!=payload["session"] or auth.fingerprint(config(db))!=payload["config"]:
                    abort(403)
                avatar=privacy.delete_account(db,user)
            session.clear()
            if avatar:
                from local_assets import purge_discord_avatar
                purge_discord_avatar(*avatar)
            flash("Guildwatch-Konto gelöscht.")
            return redirect(url_for("portal.home"),code=303)
        # Validate the account/session before a manual refresh can trigger shared
        # Blizzard requests. Repeat the check in the final write transaction.
        if mode=="refresh":
            with connect() as db:
                user=session_record(db)
                if not user or user["subject"]!=subject or auth.digest(session["sid"])!=payload["session"]:abort(403)
        r=payload.get("region","")
        people=None
        if r in ("eu","us"):
            try:people=auth.account_characters(token,r)
            except (OSError,ValueError,TypeError,KeyError):
                flash("Charakterdaten momentan nicht verfügbar.")
        if g.site_id:
            obj=one("SELECT * FROM guilds WHERE id=?",(g.site_id,))
            if obj:
                manual=mode=="refresh" and people is not None and realm_parts(obj["realm"])["region"].lower()==r
                if mode!="refresh" or manual:
                    # An explicit character refresh must not reuse the six-hour
                    # roster cache. The existing per-guild cooldown and shared
                    # API budget still apply.
                    status=refresh_roster(connect,obj,app.testing,force=manual)
                    if manual:
                        messages={
                            "imported":"Gildenmitgliederliste aktualisiert.",
                            "cooldown":"Gildenmitgliederliste wurde gerade abgerufen oder wird aktualisiert. Bitte frühestens nach 60 Sekunden erneut versuchen.",
                            "budget":"Blizzard-API-Limit erreicht. Gildenmitgliederliste nicht neu abgerufen.",
                            "unavailable":"Blizzard-Arsenal derzeit nicht erreichbar. Letzte Gildenmitgliederliste wird weiter verwendet.",
                            "invalid":"Blizzard-Gildenmitgliederliste konnte nicht validiert werden. Letzte Daten werden weiter verwendet.",
                            "changed":"Gildeneinstellungen wurden geändert. Bitte erneut aktualisieren.",
                            "disabled":"Blizzard-Gildenimport ist deaktiviert.",
                            "unconfigured":"Blizzard-API ist nicht eingerichtet.",
                            "unsupported":"Gildenregion wird nicht unterstützt.",
                        }
                        if status in messages:flash(messages[status])
        with connect() as db:
            begin_raid_write(db)
            if auth.fingerprint(config(db))!=payload["config"]:abort(403)
            existing=execute_portable(db,"SELECT user_id FROM bnet_identity WHERE subject=?",(subject,)).fetchone()
            site=execute_portable(db,"SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
            gid=site[0] if site else None
            if mode=="setup":
                if existing or execute_portable(db,"SELECT 1 FROM users WHERE admin=1").fetchone():abort(409)
                if not execute_portable(db,"DELETE FROM portal_config WHERE name='setup_token' AND value=?",(payload["token"],)).rowcount:abort(403)
                uid=auth.new_user(db,subject,tag,True)
                if "realm" in payload:
                    if execute_portable(db,"SELECT 1 FROM guilds LIMIT 1").fetchone():abort(409)
                    gid=secrets.token_urlsafe(15)
                    execute_portable(db,"INSERT INTO guilds(id,realm,name,owner,approved) VALUES (?,?,?,?,1)",(gid,payload["realm"],payload["name"],uid))
                    execute_portable(db,"INSERT INTO portal_config VALUES ('site_guild',?)",(gid,))
                    save_preferences(db,payload["preferences"])
                    if payload["slug"]:
                        execute_portable(db,"INSERT INTO bnet_rosters(guild_id,slug,enabled) VALUES (?,?,1)",(gid,payload["slug"]))
                    audit(db,uid,"site.setup",gid)
            elif mode=="recover":
                row=execute_portable(db,"SELECT user_id FROM bnet_recovery WHERE digest=? AND expires>?",(payload["token"],int(time.time()))).fetchone()
                if not row or (existing and existing[0]!=row[0]):abort(403)
                uid=row[0]
                revoke_verified(db,uid)
                execute_portable(db,"DELETE FROM bnet_character_specs WHERE user_id=?",(uid,))
                execute_portable(db,"DELETE FROM bnet_access WHERE user_id=?",(uid,))
                execute_portable(db,"DELETE FROM bnet_identity WHERE user_id=?",(uid,))
                execute_portable(db,"INSERT INTO bnet_identity VALUES (?,?)",(subject,uid))
                execute_portable(db,"DELETE FROM bnet_recovery WHERE user_id=?",(uid,))
                execute_portable(db,"DELETE FROM web_sessions WHERE user_id=?",(uid,))
                audit(db,uid,"bnet.recover")
            elif mode=="refresh":
                user=session_record(db)
                if not user or not existing or existing[0]!=user["id"] or auth.digest(session["sid"])!=payload["session"]:abort(403)
                uid=user["id"]
            elif mode=="login":
                if existing:uid=existing[0]
                else:
                    if not execute_portable(db,"SELECT 1 FROM users WHERE admin=1").fetchone():abort(403)
                    prefs=execute_portable(db,"SELECT value FROM portal_config WHERE name='site_preferences'").fetchone()
                    policy=json.loads(prefs[0]).get("registration","open") if prefs else "open"
                    if policy=="closed":abort(403)
                    if policy=="guild" and (not gid or people is None or not auth.matched_roster(db,gid,r,people)):
                        abort(403)
                    uid=auth.new_user(db,subject,tag)
            else:abort(403)
            if people is not None:
                if not auth.sync_characters(db,uid,r,people,gid):
                    flash("Charakter bereits einem anderen Konto zugeordnet. Zuordnungen unverändert.")
            if mode=="refresh":return redirect(url_for("portal.my_characters"))
            sid=secrets.token_urlsafe(32)
            execute_portable(db,"DELETE FROM web_sessions WHERE expires<=?",(int(time.time()),))
            if session.get("sid"):execute_portable(db,"DELETE FROM web_sessions WHERE digest=?",(auth.digest(session["sid"]),))
            execute_portable(db,"INSERT INTO web_sessions VALUES (?,?,?,?,?)",(auth.digest(sid),uid,int(time.time())+43200,1,auth.digest(subject)))
            audit(db,uid,"login.battlenet")
        messages=session.get("_flashes",[])
        session.clear();session["sid"]=sid;session.permanent=True
        if messages:session["_flashes"]=messages
        return redirect(url_for("portal.dashboard"))

    @bp.post("/account/battlenet/unlink")
    @bp.post("/settings/account/battlenet/unlink")
    def battlenet_unlink():
        with connect() as db:
            user=write_user(db)
            revoke_verified(db,user["id"])
            execute_portable(db,"DELETE FROM bnet_character_specs WHERE user_id=?",(user["id"],))
            execute_portable(db,"DELETE FROM bnet_access WHERE user_id=?",(user["id"],))
            execute_portable(db,"DELETE FROM bnet_main WHERE user_id=?",(user["id"],))
            audit(db,user["id"],"bnet.characters.clear")
        return redirect(url_for("portal.my_characters"))

    @bp.post("/account/battlenet/main")
    @bp.post("/settings/account/battlenet/main")
    def battlenet_main():
        gid=request.form.get("guild","")
        key=request.form.get("character","").casefold()
        with connect() as db:
            user=write_user(db)
            begin_raid_write(db) if isinstance(db,sqlite3.Connection) and not db.in_transaction else raid_write_lock(db)
            if not any(p["eligible"] and p["guild_id"]==gid and p["character_key"]==key
                       for p in auth.character_overview(db,user["id"],g.site_id)):abort(403)
            execute_portable(db,"INSERT INTO bnet_main VALUES (?,?,?) ON CONFLICT(guild_id,user_id) DO UPDATE SET character_key=excluded.character_key",(gid,user["id"],key))
            audit(db,user["id"],"bnet.main",gid)
        return redirect(url_for("portal.my_characters"))
