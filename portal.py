"""Guildwatch portal. All read and write permissions are enforced server-side."""
import datetime as dt
import calendar
import io
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import os
from urllib.parse import urlsplit
from security import SCHEMA as SECURITY_SCHEMA, audit, quota
import raid_signup
import dashboard_layout
from bnet_auth import SCHEMA as BNET_AUTH_SCHEMA, migrate as migrate_auth, auto_access, character_overview
from bnet_portal import install_routes
from blizzard_config import settings as blizzard_config
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from flask import Blueprint, abort, flash, get_flashed_messages, g, jsonify, redirect, render_template, request, session, url_for, Response
from wow_assets import initialize as initialize_assets, install_assets, FALLBACK
from characters import group_characters, role_labels, raid_role_groups
from discord_support import SCHEMA as DISCORD_SCHEMA, snowflake, account_link, unlink_account, link_guild
import discord_oauth
import warcraft_logs
import privacy
import raid_series
import raid_plan
import diagnostics
import wishlist
import discord_nickname_sync
import discord_rank_sync
import discord_dm_reminders
import guild_rank_names
import rank_permissions

REGIONS=("EU","US","KR","TW","CN")
RULESETS=("PvE","PvP","RP-PvE","RP-PvP","Hardcore")
FACTIONS=("Alliance","Horde")

def realm_identity(region,ruleset,faction):
    if region in REGIONS and ruleset in RULESETS and faction in FACTIONS:
        return "Forever:"+region+":"+ruleset+":"+faction
    return None

def realm_parts(value):
    parts=value.split(":")
    if len(parts)==4 and parts[0]=="Forever" and realm_identity(*parts[1:])==value:
        return dict(region=parts[1],ruleset=parts[2],faction=parts[3])
    return dict(region="",ruleset="",faction="")

def realm_label(value):
    p=realm_parts(value)
    if not p["ruleset"]:return "Forever · noch nicht erkannt" if value=="Forever" else value
    return " · ".join((p["region"],p["ruleset"],"Allianz" if p["faction"]=="Alliance" else "Horde"))

def install(app, connect):
    from localization import SCHEMA as LANGUAGE_SCHEMA, ui, wow, item_catalog_row, format_number
    from jinja2 import pass_context
    # Request-specific filters must not be constant-folded by Jinja.
    app.jinja_env.filters["ui"]=pass_context(lambda context,value:ui(value))
    app.jinja_env.filters["wow"]=pass_context(lambda context,value:wow(value))
    app.jinja_env.filters["localized_number"]=pass_context(lambda context,value:format_number(value))
    app.jinja_env.filters['realm_label']=realm_label
    app.jinja_env.filters['raid_role_groups']=raid_role_groups
    from characters import SPECS, RAID_ROLES, SELECTABLE_SPECS, canonical_spec, web_raid_groups, ROLE_EMOJI_IDS
    app.jinja_env.globals.update(raid_specs=SPECS,raid_roles=RAID_ROLES,selectable_specs=SELECTABLE_SPECS,canonical_spec=canonical_spec,web_raid_groups=web_raid_groups,role_emoji_ids=ROLE_EMOJI_IDS)
    bp = Blueprint("portal", __name__)
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS portal_config (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE NOT NULL, password TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS guilds (id TEXT PRIMARY KEY, realm TEXT NOT NULL COLLATE NOCASE, name TEXT NOT NULL COLLATE NOCASE, owner INTEGER REFERENCES users(id), approved INTEGER NOT NULL DEFAULT 0, visibility TEXT NOT NULL DEFAULT 'private', timezone TEXT NOT NULL DEFAULT 'Europe/Berlin', description INTEGER NOT NULL DEFAULT 1, names INTEGER NOT NULL DEFAULT 0, counts INTEGER NOT NULL DEFAULT 1, classes INTEGER NOT NULL DEFAULT 0, statuses INTEGER NOT NULL DEFAULT 0, levels INTEGER NOT NULL DEFAULT 0, history INTEGER NOT NULL DEFAULT 0, calendar INTEGER NOT NULL DEFAULT 0, UNIQUE(realm,name));
        CREATE TABLE IF NOT EXISTS guild_keys (id INTEGER PRIMARY KEY, guild_id TEXT NOT NULL REFERENCES guilds(id), digest TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, label TEXT NOT NULL, created INTEGER NOT NULL, used INTEGER, revoked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS dashboard_calendar (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            mode TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS disabled_modules (
            guild_id TEXT NOT NULL, module TEXT NOT NULL, PRIMARY KEY(guild_id,module));
        CREATE TABLE IF NOT EXISTS guild_roles (
            guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK(role IN ('officer','raid_leader')),
            PRIMARY KEY(guild_id,user_id));
        CREATE TABLE IF NOT EXISTS event_signups (
            guild_id TEXT NOT NULL, event_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            character_key TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, status INTEGER NOT NULL, spec TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(guild_id,event_id,user_id), UNIQUE(guild_id,event_id,character_key));
        CREATE TABLE IF NOT EXISTS members (guild_id TEXT NOT NULL, user_id INTEGER NOT NULL, key_id INTEGER NOT NULL, PRIMARY KEY(guild_id,user_id));
        CREATE TABLE IF NOT EXISTS hidden_events (guild_id TEXT NOT NULL, event_id TEXT NOT NULL, PRIMARY KEY(guild_id,event_id));
        CREATE TABLE IF NOT EXISTS raid_role_visibility (guild_id TEXT PRIMARY KEY REFERENCES guilds(id), visible INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS guild_view_data (guild_id TEXT NOT NULL REFERENCES guilds(id), module TEXT NOT NULL, exported INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(guild_id,module));
        CREATE TABLE IF NOT EXISTS guild_view_visibility (guild_id TEXT NOT NULL REFERENCES guilds(id), module TEXT NOT NULL, visible INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(guild_id,module));
        CREATE TABLE IF NOT EXISTS roster_visibility (guild_id TEXT PRIMARY KEY REFERENCES guilds(id), visible INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS recipe_visibility (guild_id TEXT PRIMARY KEY REFERENCES guilds(id), visible INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS personal_feeds (digest TEXT PRIMARY KEY, guild_id TEXT NOT NULL, user_id INTEGER NOT NULL, character TEXT NOT NULL, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts (bucket TEXT PRIMARY KEY, start INTEGER NOT NULL, count INTEGER NOT NULL);
        """)
        db.executescript(guild_rank_names.SCHEMA)
        db.executescript(rank_permissions.SCHEMA)
        dashboard_layout.migrate(db)
        from armory import SCHEMA as ARMORY_SCHEMA
        db.executescript(ARMORY_SCHEMA)
        from armory_v2 import SCHEMA as ARMORY_V2_SCHEMA
        db.executescript(ARMORY_V2_SCHEMA)
        from armory_ui import SCHEMA as ARMORY_UI_SCHEMA
        db.executescript(ARMORY_UI_SCHEMA)
        db.execute("DELETE FROM armory_sections WHERE section IN ('achievements','collections/mounts','collections/pets','collections/toys')")
        from battlenet import SCHEMA as BNET_SCHEMA
        db.executescript(BNET_SCHEMA)
        db.executescript(BNET_AUTH_SCHEMA)
        initialize_assets(db)
        db.execute("BEGIN IMMEDIATE")
        if "spec" not in {r[1] for r in db.execute("PRAGMA table_info(event_signups)")}:db.execute("ALTER TABLE event_signups ADD COLUMN spec TEXT NOT NULL DEFAULT ''")
        db.commit()
        db.executescript(DISCORD_SCHEMA)
        db.executescript(discord_oauth.SCHEMA)
        raid_series.migrate(db)
        db.executescript(raid_signup.GUEST_SCHEMA)
        db.executescript(raid_plan.SCHEMA)
        db.executescript(diagnostics.SCHEMA)
        db.executescript(wishlist.SCHEMA)
        db.executescript(discord_nickname_sync.SCHEMA)
        db.executescript(discord_rank_sync.SCHEMA)
        db.executescript(discord_dm_reminders.SCHEMA)
        db.execute("DELETE FROM discord_link_codes")
        db.executescript(SECURITY_SCHEMA)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS character_claims (guild_id TEXT NOT NULL REFERENCES guilds(id),character_key TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),name TEXT NOT NULL,PRIMARY KEY(guild_id,character_key));
        CREATE TABLE IF NOT EXISTS account_calendars (digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),mode TEXT NOT NULL,created INTEGER NOT NULL);
        """)
        # Archive unmatched manual links before removing them from active access.
        db.execute("""CREATE TABLE IF NOT EXISTS archived_character_links (
            guild_id TEXT NOT NULL, character_key TEXT NOT NULL, user_id INTEGER NOT NULL,
            name TEXT NOT NULL, PRIMARY KEY(guild_id, character_key,user_id))""")
        db.execute("""INSERT OR IGNORE INTO archived_character_links
            SELECT c.guild_id,c.character_key,c.user_id,c.name FROM character_claims c
            WHERE NOT EXISTS (SELECT 1 FROM bnet_claims b WHERE b.guild_id=c.guild_id
            AND b.character_key=c.character_key AND b.user_id=c.user_id)""")
        db.execute("""DELETE FROM character_claims AS c WHERE NOT EXISTS (
            SELECT 1 FROM bnet_claims b WHERE b.guild_id=c.guild_id
            AND b.character_key=c.character_key AND b.user_id=c.user_id)""")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ginvite_visibility'").fetchone():
            db.execute("INSERT OR IGNORE INTO roster_visibility SELECT guild_id,visible FROM ginvite_visibility")
        migrate_auth(db)
        db.executescript(LANGUAGE_SCHEMA)
        db.execute("INSERT OR IGNORE INTO portal_config VALUES ('session_secret',?)",(secrets.token_hex(32),))
        for realm,name in db.execute("SELECT realm,guild FROM snapshots").fetchall():
            db.execute("INSERT OR IGNORE INTO guilds(id,realm,name) VALUES (?,?,?)",(secrets.token_urlsafe(15),realm,name))
        app.secret_key = db.execute("SELECT value FROM portal_config WHERE name='session_secret'").fetchone()[0]
    from local_assets import install_local_assets
    install_local_assets(app,connect)
    from armory_ui import install_ui_assets
    install_ui_assets(app,connect)
    app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SECURE=True,SESSION_COOKIE_SAMESITE="Lax",PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=12))

    app.config.setdefault("BNET_ORIGIN",os.environ.get("GUILDWATCH_PUBLIC_ORIGIN") or os.environ.get("GUILDWATCH_PASSKEY_ORIGIN",""))
    app.config.setdefault("GUILD_STORAGE_LIMIT",16*1024*1024)
    def session_record(db):
        sid=session.get("sid")
        if not isinstance(sid,str) or len(sid)>100:return None
        db.row_factory=sqlite3.Row
        row=db.execute("SELECT u.*,s.credential,b.subject FROM web_sessions s JOIN users u ON u.id=s.user_id JOIN bnet_identity b ON b.user_id=u.id WHERE s.digest=? AND s.expires>? AND s.verified=1",(digest(sid),int(time.time()))).fetchone()
        if not row or row["credential"]!=digest(row["subject"]):return None
        return row
    def write_user(db):
        db.execute("BEGIN IMMEDIATE")
        user=session_record(db)
        if not user:abort(403)
        return user
    guild_roles = {
        "member": ("Mitglied", "Gildenzugang und eigene Terminantworten"),
        "officer": ("Offizier", "Gildenzugang und eigene Terminantworten"),
        "raid_leader": ("Raidleitung", "Webtermine und ihre Sichtbarkeit verwalten"),
    }
    delegated_roles = {"events": "raid_leader"}

    def has_guild_permission(db, obj, user, permission, admin_only=False):
        if not obj or not user:
            return False
        if user["admin"]:
            return True
        if admin_only:
            return False
        if obj["owner"] == user["id"]:
            return True
        if permission in rank_permissions.EVENT_WRITES:
            if rank_permissions.allows(db,obj["id"],user["id"],"events_read") is False:return False
            decision=rank_permissions.allows(db,obj["id"],user["id"],permission,2)
            if decision is not None:return decision
            permission="events"
        elif permission=="guild_visibility":
            return rank_permissions.allows(db,obj["id"],user["id"],permission,2) is True
        if rank_permissions.revision(db,obj["id"]):return False
        required_role = delegated_roles.get(permission)
        if not required_role or not obj["approved"]:
            return False
        site=db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
        if not site or site[0]!=obj["id"] or not member_of(db,obj["id"],user["id"]):return False
        access=auto_access(db,obj["id"],user["id"])
        prefs=db.execute("SELECT value FROM portal_config WHERE name='site_preferences'").fetchone()
        field={"events":"calendar_ranks","claims":"officer_ranks"}.get(permission)
        ranks=json.loads(prefs[0]).get(field,[]) if prefs and field else []
        if access and access[0] in ranks:return True
        return db.execute("SELECT 1 FROM guild_roles WHERE guild_id=? AND user_id=? AND role=?",(obj["id"],user["id"],required_role)).fetchone() is not None

    def write_owner(db,gid,action,admin_only=False,permission=None):
        user=write_user(db)
        obj=db.execute("SELECT * FROM guilds WHERE id=?",(gid,)).fetchone()
        if not has_guild_permission(db, obj, user, permission, admin_only): abort(404)
        audit(db,user["id"],action,gid)
        return obj
    def rows(sql, params=()):
        with connect() as db:
            db.row_factory=sqlite3.Row
            return db.execute(sql,params).fetchall()
    def one(sql, params=()):
        result=rows(sql,params)
        return result[0] if result else None
    def digest(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()
    def key_for(token,kind):
        if not isinstance(token,str) or len(token)>160: return None
        return one("SELECT k.*,g.realm,g.name,g.approved FROM guild_keys k JOIN guilds g ON g.id=k.guild_id WHERE digest=? AND kind=? AND revoked=0 AND approved=1",(digest(token),kind))
    def guild(gid):
        obj=one("SELECT * FROM guilds WHERE id=?",(gid,))
        if obj is None: abort(404)
        return obj
    def owner(obj):
        return bool(g.user and (g.user["admin"] or g.user["id"]==obj["owner"]))
    def can_manage(obj, permission):
        if owner(obj):
            return True
        if not permission or not g.user or obj["id"] != g.site_id:
            return False
        with connect() as db:
            return has_guild_permission(db, obj, g.user, permission)

    def rank_read(obj,key,legacy=True):
        with connect() as db:
            decision=rank_permissions.allows(db,obj["id"],g.user["id"] if g.user else None,key)
        return legacy if decision is None else decision

    def event_access(obj):
        return rank_read(obj,"events_read",True)

    def manage(gid, permission=None):
        obj=guild(gid)
        if not can_manage(obj, permission): abort(404)
        return obj
    def can_view(obj):
        if owner(obj): return True
        if not obj["approved"]: return False
        if obj["visibility"] in ("public","unlisted"): return True
        if not g.user:return False
        with connect() as db:return member_of(db,obj["id"],g.user["id"])
    def require_login():
        if not g.user: abort(403)
    def rate(bucket, maximum=8, window=900):
        now=int(time.time())
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT start,count FROM attempts WHERE bucket=?",(bucket,)).fetchone()
            if row and now-row[0]<window:
                if row[1]>=maximum: abort(429)
                db.execute("UPDATE attempts SET count=count+1 WHERE bucket=?",(bucket,))
            else:
                db.execute("INSERT INTO attempts VALUES (?,?,1) ON CONFLICT(bucket) DO UPDATE SET start=excluded.start,count=1",(bucket,now))
            db.execute("DELETE FROM attempts WHERE start<?",(now-86400,))
    from theme_config import THEMES as themes, PALETTES, SURFACES, css_variables, validate_accent

    def site_preferences():
        theme = request.form.get("theme", "classic")
        welcome = request.form.get("welcome", "").strip()
        registration = request.form.get("registration", "open")
        if theme not in themes or registration not in ("open", "closed", "guild") or len(welcome) > 280:
            abort(400, "Ungültige Portaleinstellungen.")
        def ranks(field):
            raw=request.form.get(field,"").strip()
            if raw and not re.fullmatch(r"[0-9]{1,3}(?: *, *[0-9]{1,3}){0,30}",raw):abort(400,"Gildenränge als kommaseparierte Zahlen eingeben.")
            values=sorted(set(int(v) for v in raw.split(","))) if raw else []
            if any(v>100 for v in values):abort(400,"Ungültige Gildenränge.")
            return values
        accent=request.form.get("accent","").strip().lower() if request.form.get("use_accent")=="1" else ""
        if accent and not validate_accent(theme,accent):abort(400,"Akzentfarbe ungültig oder Kontrast zu gering.")
        if request.form.get("use_accent")=="1" and not accent:abort(400,"Akzentfarbe ungültig oder Kontrast zu gering.")
        discord_language=request.form.get("discord_language","de")
        if discord_language not in ("de","en"):abort(400)
        return dict(theme=theme,welcome=welcome,registration=registration,calendar_ranks=ranks("calendar_ranks"),officer_ranks=ranks("officer_ranks"),discord_language=discord_language,accent=accent)

    def save_preferences(db, preferences):
        db.execute("INSERT OR REPLACE INTO portal_config VALUES ('site_preferences',?)",
                   (json.dumps(preferences),))

    def uploaded_logo():
        from PIL import Image, ImageOps
        file = request.files.get("logo")
        if not file or not file.filename:
            return None
        raw = file.stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            abort(413, "Das Logo darf maximal 1 MiB groß sein.")
        try:
            with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
                if max(image.size) > 2048:
                    abort(400, "Maximal 2048 Pixel pro Seite.")
                image = ImageOps.exif_transpose(image).convert("RGBA")
                image.thumbnail((256, 256), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (256, 256))
                canvas.paste(image, ((256-image.width)//2, (256-image.height)//2))
                out = io.BytesIO()
                canvas.save(out, format="PNG")
                return out.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            abort(400, "Ungültige Bilddatei.")

    def landing_settings():
        row=one("SELECT value FROM portal_config WHERE name='landing_preferences'")
        return json.loads(row[0]) if row else {}

    @bp.post("/admin/landing")
    @bp.post("/settings/admin/landing")
    def update_landing():
        if not g.site_id or not g.user or not g.user["admin"]:abort(403)
        values={}
        for field,limit in (("welcome_en",280),("about_de",2000),("about_en",2000),("recruit_de",600),("recruit_en",600)):
            value=request.form.get(field,"").strip()
            if len(value)>limit:abort(400)
            values[field]=value
        for field in ("enabled","show_about","show_recruit","show_events","show_overview"):
            values[field]=request.form.get("landing_enabled" if field=="enabled" else field)=="1"
        with connect() as db:
            write_owner(db,g.site_id,"site.landing",admin_only=True)
            db.execute("INSERT OR REPLACE INTO portal_config VALUES ('landing_preferences',?)",(json.dumps(values,ensure_ascii=False),))
        return redirect(url_for("portal.control_center",saved=1,_anchor="landing"),code=303)

    @bp.get("/site/logo.png")
    def site_logo():
        logo = one("SELECT value FROM portal_config WHERE name='site_logo'")
        if not g.site_id or not logo:
            abort(404)
        return Response(logo[0], mimetype="image/png")

    @bp.route("/admin", methods=["GET", "POST"])
    @bp.route("/settings/admin", methods=["GET", "POST"])
    def control_center():
        if not g.site_id or not g.user or not g.user["admin"]:
            abort(403)
        if request.method == "POST":
            preferences = site_preferences()
            logo = uploaded_logo()
            with connect() as db:
                write_owner(db, g.site_id, "site.preferences", admin_only=True)
                save_preferences(db, preferences)
                if request.form.get("reset_logo"):
                    db.execute("DELETE FROM portal_config WHERE name='site_logo'")
                elif logo:
                    db.execute("INSERT OR REPLACE INTO portal_config VALUES ('site_logo',?)",(logo,))
            return redirect(url_for("portal.control_center", saved=1))
        cfg=blizzard_config()
        with connect() as db:
            dc=discord_oauth.config(db)
            wcl=warcraft_logs.public_config(warcraft_logs.config(db))
            nickname_config=discord_nickname_sync.config(db,g.site_id)
            rank_sync=discord_rank_sync.settings(db,g.site_id)
            dm_config=discord_dm_reminders.config(db,g.site_id)
        return render_template("portal.html",view="control",nickname_config=nickname_config,rank_sync=rank_sync,dm_config=dm_config,landing=landing_settings(),wcl_admin=wcl,discord_admin=discord_oauth.public_config(dc),discord_invite=discord_oauth.bot_invite(dc),bnet_client=cfg["client"],bnet_origin=cfg["origin"] or app.config["BNET_ORIGIN"] or request.host_url.rstrip("/"),bnet_ready=bool(cfg["client"] and cfg["secret"]))

    features = {
        "wishlist": ("BiS & Wunschliste", "Private Itemwünsche je Charakter und Spezialisierung"),
        "signups": ("Terminantworten", "Zusagen, Absagen und Charakterwechsel im Webkalender"),
        "dashboard": ("Meine Termine", "Persönliche Terminliste und Filter im Dashboard"),
        "discord": ("Discord", "Bot-Nachrichten, Raidübersicht und Rezeptanfragen"),
        "loot": ("Raid & Loot", "Ausrüstungsfunde und bisherige Beutehistorie"),
    }

    def disabled_modules(db, gid):
        return {r[0] for r in db.execute("SELECT module FROM disabled_modules WHERE guild_id=?", (gid,))}

    @bp.post("/admin/modules")
    @bp.post("/settings/admin/modules")
    def update_modules():
        if not g.site_id or not g.user or not g.user["admin"]: abort(403)
        enabled = set(request.form.getlist("enabled"))
        if request.form.get("confirm") != "modules" or not enabled <= features.keys(): abort(400)
        with connect() as db:
            write_owner(db, g.site_id, "site.modules", admin_only=True)
            previous = disabled_modules(db, g.site_id)
            if request.form.get("previous") != ",".join(sorted(previous)):
                abort(409, "Module wurden zwischenzeitlich geändert. Bitte neu laden.")
            for key in features:
                if key in enabled:
                    db.execute("DELETE FROM disabled_modules WHERE guild_id=? AND module=?", (g.site_id,key))
                else:
                    db.execute("INSERT OR IGNORE INTO disabled_modules VALUES (?,?)", (g.site_id,key))
        return redirect(url_for("portal.control_center", saved=1, _anchor="modules"))

    @app.before_request
    def load_user():
        with connect() as db:
            g.user=session_record(db) if session.get("sid") else None
            langs=db.execute("SELECT ui_language,wow_language FROM user_languages WHERE user_id=?",(g.user["id"],)).fetchone() if g.user else None
            g.ui_language,g.wow_language=tuple(langs) if langs else ("de","de")
            if not g.user and request.endpoint=="portal.home" and request.args.get("lang") in ("de","en"):
                g.ui_language=request.args["lang"]
            config = dict(db.execute("SELECT name,value FROM portal_config WHERE name IN ('site_guild','site_preferences')"))
            g.site_id = config.get("site_guild")
            g.disabled = disabled_modules(db, g.site_id) if g.site_id else set()
            g.preferences = json.loads(config.get("site_preferences", "{}"))
        if request.path.startswith("/api/v1/sync/"):
            return jsonify(error="Upload endpoint retired"),410
        if request.method=="POST" and not request.path.startswith("/api/"):
            token=session.get("csrf","")
            if not token or not hmac.compare_digest(token,request.form.get("csrf","")): abort(400,"Ungültiges Formular.")
    def profile_avatar():
        if not g.user:return ""
        from armory_v2 import identity, media_url, section_data
        main=one("""SELECT c.name,gu.realm FROM bnet_main m
            JOIN character_claims c ON c.guild_id=m.guild_id AND c.character_key=m.character_key AND c.user_id=m.user_id
            JOIN bnet_claims b ON b.guild_id=c.guild_id AND b.character_key=c.character_key AND b.user_id=c.user_id
            JOIN guilds gu ON gu.id=m.guild_id AND gu.approved=1
            WHERE m.user_id=? ORDER BY (m.guild_id=?) DESC,m.guild_id LIMIT 1""",(g.user["id"],g.site_id or ""))
        if not main:return ""
        key=identity(main["realm"],main["name"])
        if not key:return ""
        cached=one("SELECT payload FROM armory_sections WHERE region=? AND slug=? AND section='character-media' AND fetched>?",(*key,int(time.time())-7*86400))
        try:
            if cached:return media_url(json.loads(cached["payload"]).get("avatar"),key[0])
        except (ValueError,TypeError,AttributeError):pass
        if request.endpoint in ("portal.dashboard","portal.account") and not app.testing:
            data=section_data(connect,main["realm"],main["name"],"character-media")
            if data:return media_url(data["data"].get("avatar"),key[0])
        return ""
    @app.context_processor
    def common():
        if "csrf" not in session: session["csrf"]=secrets.token_urlsafe(24)
        site=one("SELECT id,name,visibility,EXISTS(SELECT 1 FROM portal_config WHERE name='site_logo') AS custom_logo FROM guilds WHERE id=?",(g.site_id,)) if g.site_id else None
        return dict(ui_language=g.ui_language,wow_language=g.wow_language,profile_avatar=profile_avatar(),site=site,features=features,disabled=g.disabled & features.keys(),preferences=g.preferences,themes=themes,theme_palette=PALETTES,theme_surfaces=SURFACES,theme_style=css_variables(g.preferences.get("theme","classic"),g.preferences.get("accent","")),guild_nav=guild_nav,main_nav=main_nav,settings_nav=settings_nav,csrf=session["csrf"],user=({k:g.user[k] for k in ("id","username","admin")} if g.user else None))
    @app.after_request
    def headers(response):
        if request.is_secure:response.headers["Strict-Transport-Security"]="max-age=31536000"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Cache-Control"]="private, no-store"
        response.headers["Content-Security-Policy"]="default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; media-src 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        if (request.method == "GET" and response.status_code == 200
                and response.mimetype == "text/html" and g.get("site_id")
                and request.endpoint in {"portal."+name for name in (
                    "account","control_center","my_characters","guild_overview","guild_page",
                    "module_page","recipe_page","character_page","roles","roster_page",
                    "month_page","settings","native_event","raid_plan_page","raid_series_page",
                    "wishlist_page","system_diagnostics","security_audit")}
                and request.args.get("recipe_results") != "1"):
            values = dict(request.view_args or {})
            if "gid" not in values or values["gid"] == g.site_id:
                canonical = url_for(request.endpoint, **values)
                if canonical != request.path:
                    # Compare decoded paths to avoid redirect loops for escaped character names.
                    from urllib.parse import unquote
                    if unquote(canonical) != request.path:
                        query = request.query_string.decode("ascii", errors="replace")
                        # Rendering the legacy page may have consumed flash messages.
                        # Preserve them for the canonical page instead of losing feedback.
                        messages = get_flashed_messages(with_categories=True)
                        if messages:
                            session["_flashes"] = messages + session.get("_flashes", [])
                        result = redirect(canonical + ("?" + query if query else ""), code=302)
                        result.headers.update(response.headers)
                        result.headers["Location"] = canonical + ("?" + query if query else "")
                        result.headers.pop("Content-Length", None)
                        return result
        return response

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(429)
    @app.errorhandler(500)
    @app.errorhandler(503)
    def styled_error(error):
        code=error.code
        if request.path.startswith("/api/"):return jsonify(error=error.name),code
        labels={400:"Ungültige Eingabe",401:"Anmeldung erforderlich",403:"Kein Zugriff",404:"Seite nicht gefunden",405:"Aktion nicht verfügbar",409:"Konflikt",413:"Daten zu groß",429:"Zu viele Anfragen",500:"Interner Fehler",503:"Dienst nicht verfügbar"}
        detail="Die Anfrage konnte nicht verarbeitet werden."
        if code in (400,409,413,429):detail=error.description
        if request.endpoint in ("portal.setup","portal.blizzard_settings") and code in (403,503) and error.description in {
            "Setup-Code fehlt auf dem Server. Erzeuge einen neuen Code und lade die Einrichtung neu.",
            "Setup-Code ungültig. Prüfe den einmaligen Code vom Docker-Host.",
            "Blizzard-API derzeit nicht verfügbar.",
            "Blizzard-API nicht erreichbar. DNS, Internetzugang und TLS auf dem Server prüfen.",
            "Blizzard-API nicht eingerichtet.",
        }:detail=error.description
        return render_template("portal.html",view="error",error_code=code,error_title=ui(labels[code]),error_detail=ui(detail)),code

    def raid_roles_visible(obj, *, db=None):
        sql="SELECT visible FROM raid_role_visibility WHERE guild_id=?"
        args=(obj["id"],)
        row=db.execute(sql,args).fetchone() if db is not None else one(sql,args)
        return bool(row and row["visible"])
    def snapshot(obj, privileged=False, *, manage_web_events=False, db=None):
        sql="SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE"
        args=(obj["realm"],obj["name"])
        row=db.execute(sql,args).fetchone() if db is not None else one(sql,args)
        data=json.loads(row["payload"]) if row else {"events":[],"exportedAt":0}
        sql="SELECT event_id FROM hidden_events WHERE guild_id=?"
        hidden={r["event_id"] for r in (db.execute(sql,(obj["id"],)) if db is not None else rows(sql,(obj["id"],)))}
        now=dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None)
        events=[]
        roster_roles_visible = privileged or (obj["names"] and raid_roles_visible(obj,db=db))
        if request.endpoint=="portal.guild_page" and (privileged or manage_web_events or (obj["names"] and obj["statuses"] and roster_roles_visible)):
            with connect() as db:
                db.execute("BEGIN")
                raid_plan.attach(db,obj["id"],data["events"])
        for e in data["events"]:
            native = e.get("source")=="web" and e["id"].startswith("web-")
            detail_access = privileged or (manage_web_events and native)
            show_roles = detail_access or roster_roles_visible
            is_hidden=e["id"] in hidden
            if not detail_access and (is_hidden or (not obj["history"] and dt.datetime.fromisoformat(e["startTime"]).date()<now.date())): continue
            item={k:e.get(k,"") for k in ("id","title","startTime","eventType")}
            item["hidden"]=is_hidden
            item["native"]=native
            if native and (detail_access or obj["description"]):item["raidLead"]=e.get("raidLead","")
            if item["native"] and request.endpoint=="portal.guild_page":
                item.update(revision=e["revision"],capacity=e.get("capacity",0),signupDeadline=e.get("signupDeadline",0),roleLimits=e.get("roleLimits",{}),rolesVisible=bool(show_roles))
                local_start=dt.datetime.fromisoformat(e["startTime"])
                zone=ZoneInfo(obj["timezone"])
                item["startEpoch"]=int(local_start.replace(tzinfo=zone).timestamp())
                item["deadlineEpoch"]=int((local_start-dt.timedelta(minutes=e.get("signupDeadline",0))).replace(tzinfo=zone).timestamp())
            if detail_access or obj["description"]: item["description"]=e.get("description","")
            if e.get("participantsComplete") and isinstance(e.get("participants"),list):
                ps=e["participants"]
                if detail_access or obj["counts"]:
                    item["participantCount"]=len(ps)
                    item["signedCount"]=sum(p.get("status") in (1,3,6,9) for p in ps)
                if e.get("participantsStale"): item["participantsStale"]=True
                if detail_access or obj["names"]:
                    item["participantsComplete"]=True
                    item["participants"]=[{k:p[k] for k in ("name","class","className","status","level","guest") if k in p and (detail_access or k in ("name","guest") or (k in ("class","className") and obj["classes"]) or (k=="status" and obj["statuses"]) or (k=="level" and obj["levels"]))} for p in ps]
                    if item["native"] and show_roles:
                        for player, raw in zip(item["participants"], ps):
                            player["role"] = raw.get("role","")
                            if (detail_access or obj["classes"]) and raw.get("spec") in SPECS:player["spec"]=canonical_spec(raw["spec"],raw.get("role"))
            if "publishedPlan" in e and (detail_access or (obj["names"] and obj["statuses"] and show_roles)):
                item["publishedPlan"]=[{k:v for k,v in p.items() if k!="spec" or detail_access or obj["classes"]} for p in e["publishedPlan"]]
            events.append(item)
        return dict(guild=obj["name"],realm=obj["realm"],guildId=obj["id"],exportedAt=data["exportedAt"],events=sorted(events,key=lambda e:e["startTime"]))

    @bp.get("/")
    def home():
        if g.site_id:
            if g.user:
                return redirect(url_for("portal.dashboard"))
            obj=guild(g.site_id)
            config=landing_settings()
            enabled=bool(config.get("enabled") and obj["approved"])
            public=enabled and obj["visibility"]=="public" and event_access(obj)
            public_events=[]
            if public and config.get("show_events"):
                # Revalidate current guild publication and project only the two allowed fields.
                # Do not call the general participant/description projection for this public page.
                with connect() as db:
                    db.execute("BEGIN")
                    permitted=db.execute("SELECT 1 FROM guilds WHERE id=? AND approved=1 AND visibility='public'",(obj["id"],)).fetchone()
                    hidden={r[0] for r in db.execute("SELECT event_id FROM hidden_events WHERE guild_id=?",(obj["id"],))}
                    row=db.execute("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(obj["realm"],obj["name"])).fetchone()
                    now=dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None).isoformat()
                    if permitted and row:
                        public_events=sorted((dict(title=e["title"],start=e["startTime"]) for e in json.loads(row[0]).get("events",[])
                            if e["id"] not in hidden and e["startTime"]>now),key=lambda e:e["start"])[:6]
                    if not permitted:public=False
            language=g.ui_language
            # Deliberately pass no membership records or participant data to the public template.
            presentation=dict(enabled=enabled,show_overview=bool(public and config.get("show_overview")),
                about=(config.get("about_"+language) or config.get("about_de","")) if enabled and config.get("show_about") else "",
                recruit=(config.get("recruit_"+language) or config.get("recruit_de","")) if enabled and config.get("show_recruit") else "",
                welcome=(config.get("welcome_en") if enabled and language=="en" else "") or g.preferences.get("welcome",""),
                events=public_events,show_events=bool(public and config.get("show_events")),zone=obj["timezone"])
            return render_template("portal.html",view="landing",landing=presentation)
        q=request.args.get("q","").strip()[:100]
        gs=rows("SELECT * FROM guilds WHERE approved=1 AND visibility='public' ORDER BY name")
        if q: gs=[obj for obj in gs if q.casefold() in obj["name"].casefold()]
        return render_template("portal.html",view="home",guilds=gs,q=q)
    install_routes(bp,app,connect,one,rate,realm_identity,realm_parts,site_preferences,save_preferences,session_record,write_user)
    @bp.get("/security-audit")
    @bp.get("/settings/admin/security-audit")
    def security_audit():
        if not g.user or not g.user["admin"]:abort(404)
        return render_template("portal.html",view="security-audit",audit_rows=rows("SELECT stamp,actor,action,guild_id FROM security_audit ORDER BY id DESC LIMIT 200"))
    @bp.get("/account")
    @bp.get("/settings/account")
    def account():
        require_login()
        with connect() as db:
            discord_link=account_link(db,g.user["id"])
            discord_ready=discord_oauth.ready(discord_oauth.config(db)) and bool(discord_oauth.eligible_servers(db,g.user["id"]))
            discord_profile=discord_oauth.profile(db,discord_link)
            privacy_protected=privacy.protected_account(db,g.user)
            nickname_config=discord_nickname_sync.config(db,g.site_id)
            nickname_preferences=discord_nickname_sync.preferences(db,g.site_id,g.user['id'])
            dm_config=discord_dm_reminders.config(db,g.site_id)
            dm_preferences=discord_dm_reminders.preferences(db,g.site_id,g.user['id'])
        return render_template("portal.html",view="account",nickname_config=nickname_config,nickname_preferences=nickname_preferences,dm_config=dm_config,dm_preferences=dm_preferences,privacy_protected=privacy_protected,discord_link=discord_link,discord_ready=discord_ready,discord_profile=discord_profile,feeds=rows("SELECT p.digest,p.character,p.guild_id,g.name FROM personal_feeds p JOIN guilds g ON p.guild_id=g.id WHERE p.user_id=?",(g.user["id"],)))

    @bp.post("/account/privacy/export")
    @bp.post("/settings/account/privacy/export")
    def privacy_export():
        require_login()
        with connect() as db:
            db.execute("BEGIN")
            user=session_record(db)
            if not user:abort(403)
            data=privacy.export_account(db,user)
        return Response(json.dumps(data,ensure_ascii=False,indent=2),mimetype="application/json",
                        headers={"Content-Disposition":"attachment; filename=guildwatch-account.json",
                                 "Cache-Control":"private, no-store","Pragma":"no-cache"})

    discord_oauth.install(bp,app,connect,rate,write_user,require_login)
    warcraft_logs.install(bp,connect,rate,write_user)
    discord_nickname_sync.install(bp,connect,write_user)
    discord_rank_sync.install(bp,connect,write_user)
    discord_dm_reminders.install(bp,connect,write_user)

    @bp.post("/account/discord/unlink")
    @bp.post("/settings/account/discord/unlink")
    def discord_unlink_account():
        require_login()
        with connect() as db:
            user=write_user(db)
            unlink_account(db,user["id"])
            db.execute("DELETE FROM discord_oauth_flows WHERE subject=?",(user["subject"],))
        flash("Discord-Kontoverknüpfung entfernt.")
        return redirect(url_for("portal.account",_anchor="discord-account"))

    @bp.post("/account/language")
    @bp.post("/settings/account/language")
    def language_preferences():
        from urllib.parse import urlsplit
        require_login()
        field=request.form.get("field")
        value=request.form.get("value")
        if field not in ("ui_language","wow_language") or value not in ("de","en"):abort(400)
        with connect() as db:
            user=write_user(db)
            db.execute("INSERT OR IGNORE INTO user_languages(user_id) VALUES (?)",(user["id"],))
            db.execute("UPDATE user_languages SET "+field+"=? WHERE user_id=?",(value,user["id"]))
        target=request.form.get("return_to","")
        try:
            parsed=urlsplit(target)
            safe=(target.startswith("/") and not target.startswith("//") and not parsed.netloc and not parsed.scheme
                  and "\\" not in target and not any(ord(ch)<32 for ch in target) and len(target)<=2048
                  and parsed.path not in ("/logout","/account/language","/settings/account/language"))
        except ValueError:safe=False
        return redirect(target if safe else url_for("portal.account"),code=303)
    @bp.post("/logout")
    def logout():
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if session.get("sid"):db.execute("DELETE FROM web_sessions WHERE digest=?",(digest(session["sid"]),))
            if g.user:audit(db,g.user["id"],"logout")
        session.clear()
        return redirect(url_for("portal.home"))
    @bp.post("/dashboard/layout")
    def update_dashboard_layout():
        require_login()
        action = request.form.get("action", "save")
        if action not in ("save", "reset"): abort(400)
        with connect() as db:
            user = write_user(db)
            uid = user["id"]
            if action == "reset":
                dashboard_layout.reset(db, uid)
            else:
                if len(request.form.getlist("order")) > 100 or len(request.form.getlist("hidden")) > 100:
                    abort(400)
                layout = dashboard_layout.load(db, uid)
                if "order" in request.form:
                    if request.form.get("visibility") == "available":
                        layout["order"] = dashboard_layout.reorder_available(layout["order"], request.form.getlist("order"), dashboard_widgets()[0])
                    else:
                        layout["order"] = request.form.getlist("order")
                if request.form.get("visibility") == "1":
                    layout["hidden"] = request.form.getlist("hidden")
                elif request.form.get("visibility") == "available":
                    available = set(dashboard_widgets()[0])
                    visible = set(request.form.getlist("visible")) & available
                    layout["hidden"] = [key for key in layout["hidden"] if key not in available] + sorted(available - visible)
                    if "calendar" in visible:
                        db.execute("UPDATE dashboard_calendar SET mode='all' WHERE user_id=? AND mode='off'", (uid,))
                dashboard_layout.save(db, uid, layout)
        return redirect(url_for("portal.dashboard"), code=303)

    @bp.post("/dashboard/calendar")
    def dashboard_calendar():
        require_login()
        mode = request.form.get("mode")
        if "dashboard" in g.disabled: abort(404)
        if not g.site_id or mode not in ("all","mine","pending","off"): abort(400)
        with connect() as db:
            user = write_user(db)
            db.execute("INSERT OR REPLACE INTO dashboard_calendar VALUES (?,?)",(user["id"],mode))
        return redirect(url_for("portal.dashboard"))

    def upcoming_events():
        if not g.site_id or "dashboard" in g.disabled: return None
        obj = guild(g.site_id)
        if not can_view(obj) or not event_access(obj): return None
        args = (g.site_id,g.user["id"])
        setting = one("SELECT mode FROM dashboard_calendar WHERE user_id=?",args[1:])
        mode = setting[0] if setting else "all"
        calendar = dict(mode=mode,events=[],zone=obj["timezone"])
        if mode == "off": return calendar
        responses = {r["event_id"]:r for r in rows(
            "SELECT event_id,name,status FROM event_signups WHERE guild_id=? AND user_id=?",args)}
        now = dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None).isoformat()
        for event in snapshot(obj,owner(obj))["events"]:
            if event["hidden"] or not event["native"] or event["startTime"] <= now: continue
            reply = responses.get(event["id"])
            if mode == "mine" and (not reply or reply["status"] not in raid_signup.ATTENDING): continue
            if mode == "pending" and reply: continue
            calendar["events"].append((event,reply))
            if len(calendar["events"]) == 5: break
        return calendar

    def dashboard_widgets():
        obj = guild(g.site_id) if g.site_id else None
        view = bool(obj and can_view(obj))
        roster = view and (owner(obj) or roster_visible(obj))
        calendar = view and event_access(obj) and "dashboard" not in g.disabled
        available = dashboard_layout.available(
            calendar=calendar, characters=bool(obj and obj["approved"]),
            gear=bool(roster and "loot" not in g.disabled and (owner(obj) or module_visible(obj,"loot"))),
            professions=bool(roster and rank_read(obj,"recipes_read")), raid_activity=bool(calendar and "signups" not in g.disabled),
            guild_activity=bool(view and event_access(obj)))
        return available, []

    def dashboard_statistics(obj, people, visible):
        """Read only local caches; missing observations are represented by None."""
        from armory_v2 import guild_equipment_changes, identity
        from localization import locale_key, wow_locale
        result = {}
        if "gear" in visible:
            changes = guild_equipment_changes(connect,obj["realm"],people)
            changes.sort(key=lambda item:-item["timestamp"])
            result["gear"] = changes[:6]
        if "professions" in visible:
            keys = {key:p for p in people if (key:=identity(obj["realm"],p["name"]))}
            result["professions"] = [dict(name=p["name"],classToken=p["classToken"],data=None,fetched=None) for p in people]
            if keys:
                cached = {}
                for region in {key[0] for key in keys}:
                    section = locale_key("professions",region,wow_locale(region))
                    records=rows("""SELECT slug,payload,fetched FROM armory_sections
                        WHERE region=? AND section=? AND fetched>?""",(region,section,int(time.time())-7*86400))
                    for record in records:
                        key=(region,record["slug"])
                        if key in keys:
                            data=json.loads(record["payload"])
                            if isinstance(data.get("professions"),list):
                                cached[keys[key]["name"]] = (data["professions"],record["fetched"])
                for person in result["professions"]:
                    if person["name"] in cached:
                        person["data"],person["fetched"]=cached[person["name"]]
        if "raid_activity" in visible or "guild_activity" in visible:
            data=snapshot(obj,owner(obj))
            events=[e for e in data["events"] if e["native"] and not e["hidden"]]
            if "raid_activity" in visible:
                ids={e["id"] for e in events}
                replies=[r["status"] for r in rows("SELECT event_id,status FROM event_signups WHERE guild_id=? AND user_id=?",(obj["id"],g.user["id"])) if r["event_id"] in ids]
                result["raid_activity"]=dict(known=bool(data["exportedAt"]),total=len(replies),attending=sum(status in raid_signup.ATTENDING for status in replies),fetched=data["exportedAt"])
            if "guild_activity" in visible:
                now=dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None).isoformat()
                result["guild_activity"]=dict(known=bool(data["exportedAt"]),upcoming=sum(e["startTime"]>now for e in events),fetched=data["exportedAt"])
        return result

    @bp.get("/dashboard")
    def dashboard():
        require_login()
        gs=rows("SELECT * FROM guilds ORDER BY name") if g.user["admin"] else rows("SELECT * FROM guilds WHERE owner=? ORDER BY name",(g.user["id"],))
        with connect() as db:
            db.row_factory=sqlite3.Row
            member_guilds=[obj for obj in db.execute("SELECT * FROM guilds WHERE approved=1 ORDER BY name").fetchall() if member_of(db,obj["id"],g.user["id"]) and obj["owner"]!=g.user["id"]]
        site_guild = guild(g.site_id) if g.site_id else None
        with connect() as db:
            can_join = not site_guild or not (owner(site_guild) or member_of(db,g.site_id,g.user["id"]))
        with connect() as db:
            layout = dashboard_layout.load(db, g.user["id"])
        available, _ = dashboard_widgets()
        widgets = [key for key in layout["order"] if key in available]
        visible = [key for key in widgets if key not in layout["hidden"]]
        people = []
        if set(visible) & {"characters","gear","professions"}:
            with connect() as db:
                people = [p for p in character_overview(db,g.user["id"],g.site_id)
                          if p["eligible"] and p["guild_id"] == g.site_id]
            # Do not fetch a roster from Blizzard simply to render dashboard links.
            link_allowed = can_view(site_guild) and (owner(site_guild) or roster_visible(site_guild))
            for person in people:
                person["href"] = url_for("portal.character_page",gid=g.site_id,name=person["name"]) if link_allowed else ""
        main = next((p for p in people if p["is_main"]), None)
        return render_template("portal.html",view="dashboard",layout=layout,widget_ids=widgets,
                               widget_labels=dashboard_layout.REGISTRY,visible_widgets=visible,
                               upcoming=upcoming_events() if "calendar" in visible else None,
                               guilds=gs,member_guilds=member_guilds,
                               main_character=main if "characters" in visible else None,dashboard_characters=people,
                               dashboard_stats=dashboard_statistics(site_guild,people,visible) if site_guild else {},can_join=can_join)
    @bp.post("/guilds")
    def create_guild():
        require_login()
        if g.site_id: abort(409,"Diese Installation verwaltet bereits eine Gilde.")
        rate("guild:"+str(g.user["id"]),20,3600)
        name=request.form.get("name","").strip()
        realm=realm_identity(request.form.get("region"),request.form.get("ruleset"),request.form.get("faction"))
        if not 1<=len(name)<=200 or not realm: abort(400,"Region, Regelwerk und Fraktion auswählen.")
        gid=secrets.token_urlsafe(15)
        try:
            with connect() as db:
                current=write_user(db)
                db.execute("INSERT INTO guilds(id,realm,name,owner,approved) VALUES (?,?,?,?,?)",(gid,realm,name,current["id"],int(current["admin"])))
                audit(db,current["id"],"guild.create",gid)
        except sqlite3.IntegrityError:
            abort(409,"Gilde existiert bereits. Bitte Plattformadministrator kontaktieren.")
        return redirect(url_for("portal.settings",gid=gid))
    @bp.post("/guild/<gid>/approve")
    @bp.post("/settings/guild/approve")
    def approve(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        if not g.user or not g.user["admin"]: abort(403)
        guild(gid)
        username=request.form.get("owner","").strip()
        u=one("SELECT id FROM users WHERE username=?",(username,))
        if not u: abort(400,"Unbekannter Benutzer.")
        with connect() as db:
            write_owner(db,gid,"guild.approve",True)
            db.execute("UPDATE guilds SET approved=1,owner=? WHERE id=?",(u["id"],gid))
            db.execute("DELETE FROM personal_feeds WHERE guild_id=?",(gid,))
            db.execute("DELETE FROM bnet_claims WHERE guild_id=?",(gid,))
            db.execute("DELETE FROM bnet_rosters WHERE guild_id=?",(gid,))
            db.execute("DELETE FROM character_claims WHERE guild_id=?",(gid,))
            db.execute("DELETE FROM guild_roles WHERE guild_id=?", (gid,))
            db.execute("UPDATE guild_keys SET revoked=1 WHERE guild_id=?",(gid,))
            db.execute("UPDATE discord_config SET enabled=0 WHERE guild_id=?",(gid,))
        return redirect(url_for("portal.settings",gid=gid))
    def module_visible(obj,module):
        row=one("SELECT visible FROM guild_view_visibility WHERE guild_id=? AND module=?",(obj["id"],module))
        visible=bool(row and row["visible"])
        return visible and rank_read(obj,"loot_read",visible) if module=="loot" else visible
    def current_guild_id(gid):
        if gid is None:
            if not g.site_id: abort(404)
            return g.site_id
        return gid

    @bp.url_defaults
    def single_guild_urls(endpoint, values):
        if endpoint in {"portal."+name for name in (
            "guild_overview","guild_page","module_page","recipe_page","character_page",
            "roles","roster_page","month_page","settings","module_preferences","approve","discord_settings","module_settings","recipe_settings","assign_role","blizzard_roster_settings","roster_settings","respond","native_event","create_key","revoke","event_visibility","personal_create","raid_plan_page","raid_series_page","wishlist_page"
        )} and g.get("site_id") and values.get("gid") == g.site_id:
            values.pop("gid")

    @bp.get("/settings")
    def settings_index():
        require_login()
        return redirect(url_for("portal.account"))

    @bp.get("/settings/guild/modules")
    @bp.get("/guild/<gid>/module-settings")
    def module_preferences(gid=None):
        gid=current_guild_id(gid)
        obj=guild(gid)
        with connect() as db:
            if not owner(obj) and rank_permissions.allows(db,gid,g.user["id"] if g.user else None,"guild_visibility") is not True:abort(404)
            flags={}
            for key,sql in (("roster","SELECT visible FROM roster_visibility WHERE guild_id=?"),("recipes","SELECT visible FROM recipe_visibility WHERE guild_id=?"),("loot","SELECT visible FROM guild_view_visibility WHERE guild_id=? AND module='loot'")):
                row=db.execute(sql,(gid,)).fetchone()
                flags[key]=bool(row and row[0])
        return render_template("portal.html",view="module-preferences",guild=obj,module_flags=flags,module_write=can_manage(obj,"guild_visibility"))

    def settings_nav():
        if not g.user: return []
        tabs = [("account","Account",url_for("portal.account")),
                ("my-characters","Meine Charaktere",url_for("portal.my_characters"))]
        if g.site_id:
            obj = guild(g.site_id)
            if owner(obj):
                tabs.append(("settings","Gilde",url_for("portal.settings",gid=g.site_id)))
                if obj["approved"]:
                    tabs.append(("roles","Rollen",url_for("portal.roles",gid=g.site_id)))
            if owner(obj) or rank_read(obj,"guild_visibility",False):
                tabs.append(("module-preferences","Modulfreigaben",url_for("portal.module_preferences",gid=g.site_id)))
            if g.user["admin"]:
                tabs.append(("control","Control Center",url_for("portal.control_center")))
        return tabs

    def main_nav(obj=None):
        result = []
        if not g.site_id:
            result.append(("home","Gilden entdecken",url_for("portal.home")))
        if g.user:
            result.append(("dashboard","Dashboard" if g.site_id else "Meine Gilden",url_for("portal.dashboard")))
        if obj is None and g.site_id:
            obj = guild(g.site_id)
        if obj is not None:
            result.extend(guild_nav(obj))
        if g.user:
            result.append(("preferences","Einstellungen",url_for("portal.settings_index")))
        else:
            if g.site_id:
                result.insert(0,("landing","Startseite",url_for("portal.home")))
            result.append(("login","Anmelden",url_for("portal.login")))
        return result

    def guild_nav(obj):
        if not can_view(obj): return []
        gid=obj["id"]; privileged=owner(obj)
        result=[("overview","Übersicht",url_for("portal.guild_overview",gid=gid))]
        if event_access(obj):result.append(("guild","Kalender",url_for("portal.guild_page",gid=gid)))
        if privileged or module_visible(obj,"loot"):result.append(("loot","Raid & Loot",url_for("portal.module_page",gid=gid,module="loot")))
        if privileged or roster_visible(obj):result.append(("roster","Mitglieder",url_for("portal.roster_page",gid=gid)))
        if privileged or recipes_visible(obj):result.append(("recipes","Rezepte & Berufe",url_for("portal.recipe_page",gid=gid)))
        return [(key,ui(label),href) for key,label,href in result if key not in g.disabled]
    @bp.get("/guild/<gid>/overview")
    @bp.get("/guild/overview")
    def guild_overview(gid=None):
        gid = current_guild_id(gid)
        obj=guild(gid)
        if not can_view(obj):abort(404)
        data=snapshot(obj,owner(obj)) if event_access(obj) else dict(events=[],exportedAt=0)
        roster=armory_roster(obj)
        return render_template("portal.html",view="overview",guild=obj,data=data,roster=roster,manage=owner(obj))

    def loot_history(obj, character=None):
        row = one("SELECT payload FROM guild_view_data WHERE guild_id=? AND module='loot'",(obj["id"],))
        values = json.loads(row["payload"]) if row else []
        items = {r["id"]:item_catalog_row(r) for r in rows("SELECT id,name,english,icon,quality FROM item_catalog")} if values else {}
        return [
            dict(v,itemName=items.get(v["itemId"],{}).get("name","Item #"+str(v["itemId"])),
                 icon=items.get(v["itemId"],{}).get("icon",FALLBACK),
                 quality=items.get(v["itemId"],{}).get("quality",v.get("value",1)), source="archive")
            for v in values if v.get("itemId") and (character is None or v["character"].casefold()==character.casefold())
        ]

    @bp.get("/guild/<gid>/modules/<module>")
    @bp.get("/guild/modules/<module>")
    def module_page(module,gid=None):
        gid = current_guild_id(gid)
        obj = guild(gid)
        if module!="loot" or module in g.disabled or not can_view(obj) or not (owner(obj) or module_visible(obj,module)):
            abort(404)
        from armory_v2 import guild_equipment_changes
        from battlenet import cached_roster
        q = request.args.get("q","").strip()[:150]
        with connect() as db:
            roster = cached_roster(db,gid)
        values = loot_history(obj)
        gear_visibility = one("SELECT public_sections FROM armory_visibility WHERE guild_id=?",(gid,))
        if owner(obj) or not gear_visibility or "gear" in json.loads(gear_visibility["public_sections"]):
            values.extend(guild_equipment_changes(connect,obj["realm"],roster))
        words = q.casefold().split()
        filtered = [v for v in values if all(word in (
            v["character"]+" "+v["itemName"]+" "+str(v["itemId"])
        ).casefold() for word in words)]
        filtered.sort(key=lambda v:-v["timestamp"])
        pages = max(1,(len(filtered)+49)//50)
        page = min(pages,max(1,request.args.get("page",1,type=int)))
        return render_template("portal.html",view="module",module=module,guild=obj,values=filtered[(page-1)*50:page*50],
                               total=len(filtered),page=page,pages=pages,q=q)

    @bp.post("/guild/<gid>/discord")
    @bp.post("/settings/guild/discord")
    def discord_settings(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        if "discord" in g.disabled: abort(404)
        obj=manage(gid)
        if not obj["approved"]:abort(403)
        if request.form.get("action")=="bind":
            if not g.user["admin"]:abort(403)
            server_id=request.form.get("server_id","").strip()
            if not snowflake(server_id,False):abort(400,"Ungültige Discord-Server-ID.")
            with connect() as db: dc=discord_oauth.config(db)
            if dc["token"] and not any(s["id"]==server_id for s in discord_oauth.catalog(dc)["servers"]):abort(400,"Bot ist nicht auf diesem Discord-Server installiert.")
            try:
                with connect() as db:
                    write_owner(db,gid,"discord.bind",True)
                    if "discord" in disabled_modules(db,gid): abort(404)
                    old=db.execute("SELECT server_id FROM discord_config WHERE guild_id=?",(gid,)).fetchone()
                    if not old:
                        db.execute("INSERT INTO discord_config(guild_id,server_id) VALUES (?,?)",(gid,server_id))
                    elif old[0]!=server_id:
                        db.execute("UPDATE discord_config SET server_id=?,enabled=0,news_channel='',raid_channel='',recipe_channel='',event_news=0,loot_news=0,participant_names=0 WHERE guild_id=?",(server_id,gid))
            except sqlite3.IntegrityError:abort(409,"Discord-Server ist bereits einer anderen Gilde zugeordnet.")
        else:
            channels=[request.form.get(k,"").strip() for k in ("news_channel","raid_channel","recipe_channel")]
            if not all(snowflake(k) for k in channels):abort(400,"Ungültige Discord-Kanal-ID.")
            with connect() as db:
                dc=discord_oauth.config(db)
                bound=db.execute("SELECT server_id FROM discord_config WHERE guild_id=?",(gid,)).fetchone()
            if dc["token"] and bound and any(channels):
                available={c["id"] for c in discord_oauth.catalog(dc,bound[0])["channels"]}
                if any(c and c not in available for c in channels):abort(400,"Discord-Kanal nicht verfügbar oder falscher Server.")
            flags=[int(k in request.form) for k in ("enabled","event_news","loot_news","participant_names")]
            with connect() as db:
                current=write_owner(db,gid,"discord.settings")
                disabled = disabled_modules(db,gid)
                if "discord" in disabled: abort(404)
                if "loot" in disabled:
                    saved = db.execute("SELECT loot_news FROM discord_config WHERE guild_id=?", (gid,)).fetchone()
                    flags[2] = saved[0] if saved else 0
                if not current["approved"]:abort(403)
                if not db.execute("UPDATE discord_config SET news_channel=?,raid_channel=?,recipe_channel=?,enabled=?,event_news=?,loot_news=?,participant_names=? WHERE guild_id=?",(*channels,*flags,gid)).rowcount:abort(400,"Discord-Server zuerst durch Plattformadministrator zuordnen.")
        flash("Discord-Einstellungen gespeichert.")
        return redirect(url_for("portal.settings",gid=gid))
    @bp.post("/guild/<gid>/module-visibility")
    @bp.post("/settings/guild/module-visibility")
    def module_settings(gid=None):
        gid=current_guild_id(gid)
        with connect() as db:
            write_owner(db,gid,"module.settings",permission="guild_visibility")
            if "loot" in disabled_modules(db,gid): abort(404)
            db.execute("INSERT INTO guild_view_visibility VALUES (?,'loot',?) ON CONFLICT(guild_id,module) DO UPDATE SET visible=excluded.visible",
                       (gid,int("loot" in request.form)))
        return redirect(url_for("portal.settings" if owner(guild(gid)) else "portal.module_preferences",gid=gid))
    def recipes_visible(obj):
        row=one("SELECT visible FROM recipe_visibility WHERE guild_id=?",(obj["id"],))
        visible=bool(row and row["visible"])
        return visible and rank_read(obj,"recipes_read",visible)
    @bp.get("/guild/<gid>/recipes")
    @bp.get("/guild/recipes")
    def recipe_page(gid=None):
        gid = current_guild_id(gid)
        obj=guild(gid)
        if not can_view(obj) or not (owner(obj) or recipes_visible(obj)): abort(404)
        q=request.args.get("q","").strip()[:150]
        prof=request.args.get("profession","")[:10]
        char=request.args.get("character","").strip()[:200]
        fragment=request.args.get("recipe_results")=="1"
        roster=armory_roster(obj,refresh=not fragment)
        metadata={p["name"].casefold():p for p in roster["characters"]} if roster else {}
        from armory_v2 import cached_guild_professions, search_guild_recipes
        av=one("SELECT public_sections FROM armory_visibility WHERE guild_id=?",(gid,))
        show_armory = owner(obj) or (av and "professions" in json.loads(av["public_sections"]))
        armory_profiles = (
            cached_guild_professions(connect,obj["realm"],roster["characters"])
            if show_armory and roster else []
        )
        from recipe_assets import refresh_catalog, load_resolver, profession_name
        from wow_assets import refresh_items
        if armory_profiles and not fragment and not app.testing:
            refresh_catalog(connect)
            refresh_items(connect)
        resolver=load_resolver(connect)
        bnet_recipes = search_guild_recipes(armory_profiles,q,prof,char,resolver=resolver)
        def enrich(person):
            known=metadata.get(person["name"].casefold(),{})
            for field in ("classToken","level","role","specialization","main"):
                if field in known:person[field]=known[field]
            return person
        # Crafter links can reuse the roster already read for these results.
        if not hasattr(g,"profile_names"):
            g.profile_names={}
        g.profile_names[gid]={key:player["name"] for key,player in metadata.items()}
        overview={}
        armory_professions = {}
        for profile in armory_profiles:
            for profession in profile["professions"]:
                pid = profession["id"]
                if not pid:
                    continue
                localized=profession_name(pid,profession["name"])
                armory_professions[pid] = localized
                entry = overview.setdefault(pid,dict(id=pid,name=localized,people={},recipes=set()))
                if fragment:
                    # Results only show the crafter count; skills and sidebar are unchanged.
                    entry["people"][profile["name"]]=None
                    continue
                skill, maximum = profession["skill"], profession["maximum"]
                existing = entry["people"].get(profile["name"])
                if existing is None:
                    entry["people"][profile["name"]]=enrich(dict(name=profile["name"],skill=skill,maxSkill=maximum))
                elif (maximum or 0, skill or 0) > (existing["maxSkill"] or 0, existing["skill"] or 0):
                    existing.update(skill=skill,maxSkill=maximum)
                entry["recipes"].update(profession["recipes"])
        if not fragment:
            for entry in overview.values():
                entry["people"]=sorted(entry["people"].values(),key=lambda p:(-(p["skill"] or 0),p["name"].casefold()))
                entry["count"]=len(entry["recipes"])
        profession_overview=sorted(overview.values(),key=lambda p:p["name"].casefold())
        profs = sorted(armory_professions.items(),key=lambda entry:entry[1].casefold())
        from armory_ui import group_guild_recipes
        recipe_groups=group_guild_recipes(bnet_recipes,profession_overview,prof,bool(q or char))
        if fragment:
            return Response(render_template("guild_recipe_results.html",guild=obj,recipe_groups=recipe_groups,
                                            bnet_recipes=bnet_recipes,q=q,profession=prof,character=char),
                            mimetype="text/html",headers={"Cache-Control":"private, no-store"})
        return render_template("portal.html",view="recipes",bnet_recipes=bnet_recipes,recipe_groups=recipe_groups,
                               armory_coverage=(len(armory_profiles),len(metadata)) if show_armory else None,
                               guild=obj,professions=profs,q=q,profession=prof,character=char,
                               profession_overview=profession_overview)

    @bp.post("/guild/<gid>/recipe-visibility")
    @bp.post("/settings/guild/recipe-visibility")
    def recipe_settings(gid=None):
        gid=current_guild_id(gid)
        with connect() as db:
            write_owner(db,gid,"recipe.settings",permission="guild_visibility")
            db.execute("INSERT INTO recipe_visibility VALUES (?,?) ON CONFLICT(guild_id) DO UPDATE SET visible=excluded.visible",(gid,int("visible" in request.form)))
        return redirect(url_for("portal.settings" if owner(guild(gid)) else "portal.module_preferences",gid=gid))
    def roster_visible(obj):
        row=one("SELECT visible FROM roster_visibility WHERE guild_id=?",(obj["id"],))
        visible=bool(row and row["visible"])
        return visible and rank_read(obj,"roster_read",visible)
    def apply_main_links(db,gid,characters):
        links=db.execute("""SELECT c.character_key,m.character_key AS main_key FROM bnet_claims c
            JOIN bnet_main m ON m.guild_id=c.guild_id AND m.user_id=c.user_id
            JOIN bnet_claims proof ON proof.guild_id=m.guild_id AND proof.user_id=m.user_id AND proof.character_key=m.character_key
            WHERE c.guild_id=?""",(gid,)).fetchall()
        names={p["name"].casefold():p for p in characters}
        for key,main_key in links:
            p=names.get(key);main=names.get(main_key)
            if p and main:p["main"]=main["name"] if p is not main else ""
        return characters

    def armory_roster(obj,refresh=True):
        if not can_view(obj) or not (owner(obj) or roster_visible(obj)):
            return None
        from battlenet import refresh_roster, roster_snapshot
        if refresh:
            refresh_roster(connect,obj,app.testing)
        with connect() as db:
            imported = roster_snapshot(db,obj["id"])
            if not imported:
                return None
            characters = apply_main_links(db,obj["id"],[dict(p,main="") for p in imported["characters"]])
            rank_names=guild_rank_names.names(db,obj["id"])
            for person in characters:
                person["rank_name"]=rank_names.get(person.get("rank"),"")
        return dict(exportedAt=imported["exportedAt"],characters=characters,
                    groups=group_characters(characters),source="Blizzard")

    def member_of(db,gid,uid):
        approved=db.execute("SELECT 1 FROM guilds WHERE id=? AND approved=1",(gid,)).fetchone()
        return bool(approved and (auto_access(db,gid,uid) or db.execute("""SELECT 1 FROM guilds g WHERE g.id=? AND g.approved=1 AND
        (g.owner=? OR EXISTS(SELECT 1 FROM members m JOIN guild_keys k ON k.id=m.key_id WHERE m.guild_id=g.id AND m.user_id=? AND k.guild_id=g.id AND k.kind='viewer' AND k.revoked=0))""",(gid,uid,uid)).fetchone()))
    def profile_href(obj,name):
        if not obj or not isinstance(name,str) or len(name)>200:return ""
        cache=getattr(g,"profile_names",None)
        if cache is None:cache={};g.profile_names=cache
        gid=obj["id"]
        if gid not in cache:
            roster=armory_roster(obj,refresh=request.endpoint!="portal.raid_plan_page") if can_view(obj) and (owner(obj) or roster_visible(obj)) else None
            cache[gid]={p["name"].casefold():p["name"] for p in roster["characters"]} if roster else {}
        canonical=cache[gid].get(name.casefold())
        return url_for("portal.character_page",gid=gid,name=canonical) if canonical else ""
    def profile_href_id(gid,name):
        if not gid:return ""
        objs=getattr(g,"profile_guilds",None)
        if objs is None:objs={};g.profile_guilds=objs
        if gid not in objs:objs[gid]=one("SELECT * FROM guilds WHERE id=?",(gid,))
        return profile_href(objs[gid],name)
    @app.context_processor
    def profile_links():return dict(profile_href=profile_href,profile_href_id=profile_href_id,can_manage=can_manage)
    @bp.get("/guild/<gid>/character/<path:name>")
    @bp.get("/guild/character/<path:name>")
    def character_page(name,gid=None):
        gid = current_guild_id(gid)
        if len(name)>200:abort(404)
        obj=guild(gid)
        if not rank_read(obj,"characters_read"):abort(404)
        roster=armory_roster(obj,refresh=request.args.get("tab")!="history")
        if not roster:abort(404)
        person=next((p for p in roster["characters"] if p["name"].casefold()==name.casefold()),None)
        if not person:abort(404)
        group=next((x for x in roster["groups"] if person["name"].casefold() in {p["name"].casefold() for p in [x["main"]]+x["twinks"]}),None)
        key=person["name"].casefold()
        privileged=owner(obj)
        with connect() as db:
            own = bool(g.user and member_of(db,gid,g.user["id"]) and db.execute(
                "SELECT 1 FROM bnet_claims WHERE guild_id=? AND character_key=? AND user_id=?",
                (gid,key,g.user["id"])).fetchone())
        loot_rows = loot_history(obj,person["name"]) if "loot" not in g.disabled and (privileged or module_visible(obj,"loot")) else []
        # Optional Blizzard API is consulted only for an authorized visible profile.
        from armory import equipment
        from armory_v2 import SECTIONS, section_data, history, attach_layouts, record_stats, stat_history, equipment_layout
        visibility=one("SELECT public_sections FROM armory_visibility WHERE guild_id=?",(gid,))
        permitted=set(SECTIONS)|{"gear"} if privileged or own else set(json.loads(visibility["public_sections"])) if visibility else {"gear","character-media"}
        if not (privileged or recipes_visible(obj) or (own and rank_read(obj,"recipes_read"))):permitted.discard("professions")
        # Completed quest data is controlled by the same quest visibility setting.
        if "quests" in permitted:permitted.add("quests/completed")
        else:permitted.discard("quests/completed")
        tab=request.args.get("tab","gear")
        if tab=="quests/completed" and "quests" in permitted:return redirect(url_for("portal.character_page",gid=gid,name=person["name"],tab="quests"))
        tabs=[("gear","Übersicht")]+[(k,v) for k,v in SECTIONS.items() if k in permitted and k not in ("character-media","quests/completed")]
        if privileged or own:tabs.append(("history","Verlauf"))
        if tab not in dict(tabs):abort(404)
        gear=equipment(connect,obj["realm"],person["name"],person.get("classToken",""),testing=app.testing) if tab=="gear" and "gear" in permitted else dict(items=[],url="",message="Ausrüstung nicht freigegeben.",stamp=0)
        media=section_data(connect,obj["realm"],person["name"],"character-media",app.testing) if tab=="gear" and "character-media" in permitted else None
        detail=section_data(connect,obj["realm"],person["name"],tab,app.testing) if tab in SECTIONS and (tab!="professions" or privileged or own or (visibility and "professions" in json.loads(visibility["public_sections"]))) else None
        from armory_ui import filter_stats, reputation_groups, merge_professions, grouped_quests
        d=detail["data"] if detail else {}
        compact_stats=filter_stats(d.get("rows",[]),person.get("classToken",""),person.get("role",""),person.get("specialization","")) if tab=="statistics" else []
        reputations=reputation_groups(d.get("reputations",[])) if tab=="reputations" else []
        if tab=="professions" and d.get("professions"):
            from recipe_assets import refresh_catalog, load_resolver
            from wow_assets import refresh_items
            if not app.testing:
                refresh_catalog(connect)
                refresh_items(connect)
            recipe_query=request.args.get("q","").strip()[:150]
            merged_profs=merge_professions(d["professions"],recipe_query,resolver=load_resolver(connect))
            # Keep the character sidebar independent from the search result.
            if recipe_query:
                character_professions=merged_profs
                merged_profs=[p for p in merged_profs if p["recipes"]]
            else:character_professions=merged_profs
        else:merged_profs=[];character_professions=[]
        quest_completed=section_data(connect,obj["realm"],person["name"],"quests/completed",app.testing) if tab=="quests" else None
        active_quests=grouped_quests(connect,d.get("active_records",[]),app.testing) if tab=="quests" else []
        completed_quests=grouped_quests(connect,quest_completed["data"].get("records",[]),app.testing) if quest_completed else []
        if tab=="specializations":
            from bnet_auth import character_spec_preferences
            with connect() as db:
                proof=db.execute("SELECT user_id,region,character_id FROM bnet_claims WHERE guild_id=? AND character_key=?",(gid,key)).fetchone()
                prefs=character_spec_preferences(db,*proof,person.get("classToken","")) if proof else {}
            attach_layouts(connect,obj["realm"],person["name"],detail,app.testing,person.get("classToken",""),prefs)
        if tab=="statistics" and (privileged or own):record_stats(connect,obj["realm"],person["name"],detail)
        gear_history=[];stats_history=[]
        if tab=="gear" and (privileged or own):history(connect,obj["realm"],person["name"],gear)
        if tab=="history":
            from character_history import compare
            gear_history,stats_history=compare(connect,obj["realm"],person["name"])
        return render_template("portal.html",view="character",compact_stats=compact_stats,reputation_groups=reputations,merged_profs=merged_profs,character_professions=character_professions,quest_completed=quest_completed,active_quests=active_quests,completed_quests=completed_quests,armory_tab=tab,armory_tabs=tabs,armory_detail=detail,armory_media=media,gear_history=gear_history,stats_history=stats_history,gear_layout=equipment_layout(gear["items"]),guild=obj,person=person,group=group,character_loot=sorted(loot_rows,key=lambda v:-v["timestamp"])[:30],gear=gear,own_claim=own,manage=privileged)
    @bp.get("/guild/<gid>/roles")
    @bp.get("/settings/roles")
    def roles(gid=None):
        gid = current_guild_id(gid)
        obj = manage(gid)
        if g.site_id != gid or not obj["approved"]:
            abort(404)
        query = request.args.get("q", "").strip()[:100]
        page = request.args.get("page", 1, type=int)
        if not 1 <= page <= 100000:
            abort(400)
        with connect() as db:
            db.row_factory=sqlite3.Row
            candidates=db.execute("""SELECT u.id,u.username,COALESCE(r.role,'member') AS role
                FROM users u LEFT JOIN guild_roles r ON r.guild_id=? AND r.user_id=u.id
                WHERE u.admin=0 AND u.id IS NOT ? AND instr(lower(u.username),lower(?))>0
                ORDER BY u.username COLLATE NOCASE""",(gid,obj["owner"],query))
            members=[u for u in candidates if member_of(db,gid,u["id"])][(page-1)*50:page*50+1]
            rank_names=guild_rank_names.names(db,gid)
            rank_numbers=guild_rank_names.known_ranks(db,gid)
            rank_revision=guild_rank_names.revision(db,gid)
            policy_ranks=rank_permissions.ranks(db,gid)
            policy=rank_permissions.matrix(db,gid)
            policy_revision=rank_permissions.revision(db,gid)
            migration_losses=rank_permissions.migration_losses(db,gid,policy) if not policy_revision else []
        return render_template("portal.html", view="roles", guild=obj, role_options=guild_roles,
                               role_members=members[:50], q=query, page=page, has_next=len(members)>50,
                               rank_names=rank_names, rank_numbers=rank_numbers, rank_revision=rank_revision,
                               policy_ranks=policy_ranks, policy=policy, policy_revision=policy_revision, permission_groups=rank_permissions.GROUPS, migration_losses=migration_losses)

    @bp.post("/settings/roles/permissions")
    def save_rank_permissions():
        gid=current_guild_id(None)
        with connect() as db:
            obj=write_owner(db,gid,"rank.permissions.update")
            if not obj["approved"] or gid!=g.site_id:abort(404)
            raw=request.form.get("revision","")
            if not re.fullmatch(r"[0-9]{1,18}",raw):abort(400)
            values={}
            for key in request.form:
                if not key.startswith("perm_"):continue
                match=re.fullmatch(r"perm_(0|[1-9][0-9]{0,2})_([a-z_]+)",key)
                if not match or len(request.form.getlist(key))!=1 or request.form[key] not in ("0","1","2"):abort(400)
                values[int(match[1]),match[2]]=int(request.form[key])
            if not rank_permissions.revision(db,gid) and request.form.get("confirm_migration")!="1":abort(400,"Migration ausdrücklich bestätigen.")
            try:rank_permissions.save(db,gid,int(raw),values)
            except RuntimeError:abort(409,"Berechtigungen wurden inzwischen geändert. Bitte neu laden.")
            except ValueError:abort(400,"Ungültige Berechtigungsmatrix.")
        flash("Berechtigungen gespeichert.")
        return redirect(url_for("portal.roles",gid=gid),code=303)

    @bp.post("/settings/roles/rank-names")
    def save_rank_names():
        gid=current_guild_id(None)
        with connect() as db:
            obj=write_owner(db,gid,"rank.names.update")
            if not obj["approved"] or gid!=g.site_id:abort(404)
            raw=request.form.get("revision","")
            if not re.fullmatch(r"[0-9]{1,18}",raw):abort(400)
            values={}
            for key in request.form:
                if not key.startswith("rank_"):continue
                if not re.fullmatch(r"rank_(0|[1-9][0-9]{0,2})",key) or len(request.form.getlist(key))!=1:abort(400)
                values[int(key[5:])]=request.form[key]
            try:
                guild_rank_names.save(db,gid,int(raw),values)
            except RuntimeError:
                abort(409,"Gildenränge wurden inzwischen geändert. Bitte neu laden.")
            except ValueError:
                abort(400,"Ungültige Rangzuordnung oder veraltete Rangliste.")
        flash("Gildenränge gespeichert.")
        return redirect(url_for("portal.roles",gid=gid),code=303)

    @bp.post("/guild/<gid>/roles/<int:uid>")
    @bp.post("/settings/roles/<int:uid>")
    def assign_role(uid,gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        role = request.form.get("role")
        if role not in guild_roles or uid > 2**63-1:
            abort(400)
        with connect() as db:
            obj = write_owner(db, gid, "role.assign."+role+"."+str(uid))
            site = db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
            target = db.execute("SELECT admin FROM users WHERE id=?", (uid,)).fetchone()
            if rank_permissions.revision(db,gid):abort(409,"Rangmatrix ist aktiv.")
            if not site or site[0] != gid or not obj["approved"] or not target or target["admin"] or obj["owner"] == uid:
                abort(404)
            if not member_of(db, gid, uid):
                abort(404)
            previous = db.execute("SELECT role FROM guild_roles WHERE guild_id=? AND user_id=?", (gid,uid)).fetchone()
            if request.form.get("previous") != (previous[0] if previous else "member"):
                abort(409, "Die Rolle wurde inzwischen geändert. Bitte neu laden.")
            if role == "member":
                db.execute("DELETE FROM guild_roles WHERE guild_id=? AND user_id=?", (gid,uid))
            else:
                db.execute("""INSERT INTO guild_roles VALUES (?,?,?)
                    ON CONFLICT(guild_id,user_id) DO UPDATE SET role=excluded.role""", (gid,uid,role))
        flash("Rolle gespeichert.")
        return redirect(url_for("portal.roles", gid=gid, q=request.form.get("q","")[:100],
                                page=request.form.get("page",1,type=int)))

    def personal_events(uid,mode,limit=5000,*,db=None):
        """Read claims, membership and calendar visibility in the same SQLite snapshot."""
        if db is None:
            with connect() as conn:
                conn.execute("BEGIN")
                conn.row_factory=sqlite3.Row
                return personal_events(uid,mode,limit,db=conn)
        result=[]
        groups={}
        for row in db.execute("""SELECT c.guild_id,c.character_key,g.realm,g.name,g.timezone FROM character_claims c
          JOIN guilds g ON g.id=c.guild_id
          WHERE c.user_id=? AND g.approved=1 AND g.calendar=1 AND g.names=1 AND g.statuses=1
          ORDER BY g.id,c.character_key""",(uid,)):
            if not member_of(db,row["guild_id"],uid) or rank_permissions.allows(db,row["guild_id"],uid,"events_read") is False:continue
            if rank_permissions.revision(db,row["guild_id"]) and not rank_permissions.verified_character(db,row["guild_id"],uid,row["character_key"]):continue
            if row["guild_id"] not in groups:groups[row["guild_id"]]=(row,set())
            groups[row["guild_id"]][1].add(row["character_key"])
        for gid,(obj,keys) in groups.items():
            snap=db.execute("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(obj["realm"],obj["name"])).fetchone()
            if not snap:continue
            data=json.loads(snap[0])
            hidden={r[0] for r in db.execute("SELECT event_id FROM hidden_events WHERE guild_id=?",(gid,))}
            tz=ZoneInfo(obj["timezone"])
            now=dt.datetime.now(tz).date()
            stamp=dt.datetime.fromtimestamp(data["exportedAt"],dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            for e in data["events"]:
                local=dt.datetime.fromisoformat(e["startTime"])
                if e["id"] in hidden or local.date()<now or not e.get("participantsComplete"):continue
                matched=[p for p in e.get("participants",[]) if p["name"].casefold() in keys and (mode=="all" or p.get("status") in (1,3,6,9))]
                if not matched:continue
                start=local.replace(tzinfo=tz).astimezone(dt.timezone.utc)
                result.append(dict(guild_id=gid,guild=obj["name"],id=e["id"],title=e["title"],start=start.strftime("%Y%m%dT%H%M%SZ"),display_start=local.strftime("%d.%m.%Y %H:%M")+" · "+obj["timezone"],stamp=stamp,people=matched))
        result.sort(key=lambda e:(e["start"],e["guild_id"],e["id"]))
        return result[:limit]
    @bp.post("/guild/<gid>/blizzard-roster")
    @bp.post("/settings/guild/blizzard-roster")
    def blizzard_roster_settings(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        from battlenet import guild_slug,suggested_guild_slug,refresh_roster
        obj=manage(gid)
        raw=request.form.get("slug","").strip().lower()
        slug=guild_slug(raw) if raw else suggested_guild_slug(obj["name"])
        enabled="enabled" in request.form
        if enabled and not slug:abort(400,"Gültigen Blizzard-Gildenslug eintragen.")
        if enabled and realm_parts(obj["realm"])["region"] not in ("EU","US"):abort(400,"Armory-Import unterstützt derzeit EU und US.")
        with connect() as db:
            obj=write_owner(db,gid,"blizzard.roster.settings")
            if not obj["approved"]:abort(403)
            previous=db.execute("SELECT slug,enabled FROM bnet_rosters WHERE guild_id=?",(gid,)).fetchone()
            if not previous or (previous[0],previous[1])!=(slug,int(enabled)):
                for key,uid in db.execute("SELECT character_key,user_id FROM bnet_claims WHERE guild_id=?",(gid,)).fetchall():
                    db.execute("DELETE FROM character_claims WHERE guild_id=? AND character_key=? AND user_id=?",(gid,key,uid))
                db.execute("DELETE FROM bnet_claims WHERE guild_id=?",(gid,))
                db.execute("DELETE FROM bnet_access WHERE guild_id=?",(gid,))
                db.execute("INSERT INTO bnet_rosters(guild_id,slug,enabled) VALUES (?,?,?) ON CONFLICT(guild_id) DO UPDATE SET slug=excluded.slug,enabled=excluded.enabled,fetched=0,attempted=0,payload='[]'",(gid,slug,int(enabled)))
        if enabled:
            result=refresh_roster(connect,obj,app.testing,force=request.form.get("action")=="import")
            messages={"imported":"Gilde erfolgreich aus dem Blizzard-Arsenal importiert.",
                      "fresh":"Mitgliederliste ist aktuell.","cooldown":"Import bereits gestartet oder kürzlich versucht. Bitte später erneut abrufen.",
                      "budget":"API-Limit erreicht. Bitte später erneut abrufen.","unconfigured":"Blizzard-API noch nicht eingerichtet.",
                      "invalid":"Gilde konnte nicht eindeutig zugeordnet werden. Name, Slug, Ruleset und Fraktion prüfen.",
                      "unavailable":"Blizzard-Arsenal derzeit nicht erreichbar. Vorhandene Daten bleiben erhalten.",
                      "changed":"Gildeneinstellungen wurden zwischenzeitlich geändert.","unsupported":"Region wird derzeit nicht unterstützt."}
            flash(messages.get(result,"Armory-Einstellungen gespeichert."))
        else:flash("Armory-Import deaktiviert.")
        return redirect(url_for("portal.settings",gid=gid))
    @bp.get("/my-characters")
    @bp.get("/settings/my-characters")
    def my_characters():
        require_login()
        uid=g.user["id"]
        mode=request.args.get("mode","all")
        if mode not in ("all","accepted"):mode="all"
        from battlenet import configured
        with connect() as db:
            db.execute("BEGIN")
            people=character_overview(db,uid,g.site_id)
        site=one("SELECT realm FROM guilds WHERE id=?",(g.site_id,)) if g.site_id else None
        region=realm_parts(site["realm"])["region"].lower() if site else ""
        if region not in ("eu","us"):
            region=next((p["region"] for p in people if p["region"] in ("eu","us")),"eu")
        return render_template("portal.html",view="my-characters",bnet_enabled=configured(),my_characters=people,
            bnet_region=region,has_verified=bool(people),my_events=personal_events(uid,mode,50),calendar_mode=mode,
            account_feeds=rows("SELECT digest,mode,created FROM account_calendars WHERE user_id=?",(uid,)))
    @bp.post("/my-characters/specializations")
    @bp.post("/settings/my-characters/specializations")
    def character_specializations():
        from characters import SELECTABLE_SPECS
        require_login()
        region=request.form.get("region","")
        cid=request.form.get("character_id",type=int)
        main=request.form.get("main_spec","")
        off=request.form.get("off_spec","")
        slot=request.form.get("main_slot",type=int)
        if region not in ("eu","us") or not cid or slot not in (0,1,2):abort(400)
        with connect() as db:
            user=write_user(db)
            person=next((p for p in character_overview(db,user["id"],g.site_id) if p["region"]==region and p["character_id"]==cid),None)
            if not person:abort(403)
            token=person["classToken"]
            if any(s and SELECTABLE_SPECS.get(s,{}).get("class_token")!=token for s in (main,off)):abort(400)
            db.execute("""INSERT INTO bnet_character_specs VALUES (?,?,?,?,?,?) ON CONFLICT(user_id,region,character_id) DO UPDATE SET main_spec=excluded.main_spec,off_spec=excluded.off_spec,main_slot=excluded.main_slot""",(user["id"],region,cid,main,off,slot))
        return redirect(url_for("portal.my_characters"),code=303)
    @bp.post("/my-characters/calendar")
    @bp.post("/settings/my-characters/calendar")
    def account_calendar_create():
        mode=request.form.get("mode")
        if mode not in ("all","accepted"):abort(400)
        token="gwa_"+secrets.token_urlsafe(32)
        with connect() as db:
            user=write_user(db)
            if db.execute("SELECT count(*) FROM account_calendars WHERE user_id=?",(user["id"],)).fetchone()[0]>=10:abort(429)
            db.execute("INSERT INTO account_calendars VALUES (?,?,?,?)",(digest(token),user["id"],mode,int(time.time())))
            audit(db,user["id"],"calendar.create")
        return render_template("portal.html",view="account-calendar-key",calendar_token=token)
    @bp.post("/my-characters/calendar/revoke")
    @bp.post("/settings/my-characters/calendar/revoke")
    def account_calendar_revoke():
        with connect() as db:
            user=write_user(db)
            db.execute("DELETE FROM account_calendars WHERE digest=? AND user_id=?",(request.form.get("id",""),user["id"]))
            audit(db,user["id"],"calendar.revoke")
        return redirect(url_for("portal.my_characters"))
    @bp.get("/my-calendar/<token>.ics")
    def account_calendar(token):
        if len(token)>100:abort(404)
        rate("account-calendar-ip:"+str(request.remote_addr),120,60)
        with connect() as db:
            db.execute("BEGIN")
            db.row_factory=sqlite3.Row
            row=db.execute("SELECT * FROM account_calendars WHERE digest=?",(digest(token),)).fetchone()
            if not row:abort(404)
            events=personal_events(row["user_id"],row["mode"],db=db)
        lines=["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//Guildwatch//Personal Calendar//DE","CALSCALE:GREGORIAN","X-WR-CALNAME:Guildwatch"]
        for e in events:
            uid=hashlib.sha256((e["guild_id"]+":"+e["id"]).encode()).hexdigest()+"@guildwatch"
            lines+=["BEGIN:VEVENT","UID:"+uid,"DTSTAMP:"+e["stamp"],"DTSTART:"+e["start"],"SUMMARY:"+escape_ics(e["title"]),"DESCRIPTION:"+escape_ics(e["guild"]+" · "+", ".join(p["name"] for p in e["people"])),"END:VEVENT"]
        lines.append("END:VCALENDAR")
        return Response("\r\n".join(fold(line) for line in lines)+"\r\n",mimetype="text/calendar")
    @bp.get("/guild/<gid>/roster")
    @bp.get("/guild/roster")
    def roster_page(gid=None):
        gid = current_guild_id(gid)
        obj=guild(gid)
        if not can_view(obj) or not (owner(obj) or roster_visible(obj)): abort(404)
        return render_template("portal.html",view="roster",guild=obj,roster=armory_roster(obj),manage=owner(obj),show_recipes=bool(owner(obj) or recipes_visible(obj)),show_roster=True)
    @bp.post("/guild/<gid>/roster-visibility")
    @bp.post("/settings/guild/roster-visibility")
    def roster_settings(gid=None):
        gid=current_guild_id(gid)
        with connect() as db:
            write_owner(db,gid,"roster.settings",permission="guild_visibility")
            db.execute("INSERT INTO roster_visibility VALUES (?,?) ON CONFLICT(guild_id) DO UPDATE SET visible=excluded.visible",(gid,int("visible" in request.form)))
        return redirect(url_for("portal.settings" if owner(guild(gid)) else "portal.module_preferences",gid=gid))
    def read_data(db, obj):
        row = db.execute("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",
                         (obj["realm"], obj["name"])).fetchone()
        return json.loads(row[0]) if row else dict(schemaVersion=1, realm=obj["realm"], guild=obj["name"], exportedAt=0, events=[])
    def find_event(data, eid):
        return next((e for e in data["events"] if e["id"] == eid and eid.startswith("web-") and e.get("source") == "web"), None)

    def save_events(db, obj, data):
        data["exportedAt"] = int(time.time())
        db.execute("INSERT INTO snapshots VALUES (?,?,?,?) ON CONFLICT(realm,guild) DO UPDATE SET exported=excluded.exported,payload=excluded.payload",
                   (obj["realm"], obj["name"], data["exportedAt"], json.dumps(data, ensure_ascii=False)))
        quota(db, obj["id"], app.config["GUILD_STORAGE_LIMIT"])

    def signup_access(db,obj,user):
        decision=rank_permissions.allows(db,obj["id"],user["id"],"events_signup",2)
        return bool((decision is None or decision) and rank_permissions.allows(db,obj["id"],user["id"],"events_read") is not False and (user["admin"] or member_of(db,obj["id"],user["id"])))

    @bp.post("/guild/<gid>/events/respond")
    @bp.post("/guild/events/respond")
    def respond(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        require_login()
        eid = request.form.get("event", "")
        key = request.form.get("character", "")
        role = request.form.get("role")
        status = request.form.get("status")
        if gid != g.site_id: abort(404)
        with connect() as db:
            user=write_user(db)
            if request.form.get("action")=="spec":
                raid_signup.change_spec(db,gid,eid,user["id"],request.form.get("revision"),key,request.form.get("spec"),request.form.get("expected_spec"),request.form.get("expected_status"),app.config["GUILD_STORAGE_LIMIT"])
                flash("Specc gespeichert.")
                return redirect(url_for("portal.guild_page",gid=gid,_anchor=eid))
            result=raid_signup.respond(db,gid,eid,user["id"],request.form.get("revision"),key,role,status,app.config["GUILD_STORAGE_LIMIT"],spec=request.form.get("spec"))
        if result=="5" and status!="5":flash("Raid voll: Du stehst auf der Ersatzbank.")
        return redirect(url_for("portal.guild_page",gid=gid,_anchor=eid))

    def default_raid_lead(db,gid,user):
        main=db.execute("SELECT c.name FROM bnet_main m JOIN character_claims c USING(guild_id,user_id,character_key) WHERE m.guild_id=? AND m.user_id=?",(gid,user["id"])).fetchone()
        return (main[0] if main else user["username"])[:100]

    @bp.route("/guild/<gid>/events/edit", methods=["GET", "POST"])
    @bp.route("/guild/events/edit", methods=["GET", "POST"])
    def native_event(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        eid = request.args.get("id", "") if request.method == "GET" else request.form.get("id", "")
        action=request.form.get("action","") if request.method=="POST" else ""
        permission={"delete":"events_delete","roster":"events_roster"}.get(action,"events_edit" if eid else "events_create")
        obj = guild(gid)
        if g.site_id != gid or not obj["approved"] or not event_access(obj):abort(404)
        if request.method=="GET":
            permitted=("events_edit","events_delete","events_roster") if eid else ("events_create",)
            if not any(can_manage(obj,p) for p in permitted):abort(404)
        elif not can_manage(obj,permission):abort(404)
        if request.method == "GET":
            with connect() as db:
                db.row_factory=sqlite3.Row
                event = find_event(read_data(db, obj), eid) if eid else None
                default_lead=(event.get("raidLead") or event.get("creatorName","")) if event else default_raid_lead(db,gid,g.user)
                signups=[dict(r) for r in db.execute("SELECT * FROM event_signups WHERE guild_id=? AND event_id=? ORDER BY name",(gid,eid))] if event and can_manage(obj,"events_roster") else []
                for signup in signups:
                    signup["spec"]=canonical_spec(signup["spec"],signup["role"])
                    person=next((p for p in raid_signup.choices(db,gid,signup["user_id"]) if p["character_key"]==signup["character_key"]),{})
                    signup["class_token"]=person.get("class_token","")
            if eid and not event:
                abort(404)
            return render_template("portal.html", view="event_edit", guild=obj, event=event,signups=signups,default_lead=default_lead,
                                   event_types={"raid":"Raid", "dungeon":"Dungeon", "community":"Gildenevent", "other":"Sonstiges"},
                                   event_can_save=can_manage(obj,"events_edit" if eid else "events_create"),event_can_delete=can_manage(obj,"events_delete"))
        action = request.form.get("action", "")
        if action not in ("save", "delete", "roster") or (action in ("delete","roster") and not eid):
            abort(400)
        with connect() as db:
            obj = write_owner(db, gid, "event." + ("delete" if action=="delete" else "roster" if action=="roster" else "update" if eid else "create"),
                              permission=permission)
            site = db.execute("SELECT value FROM portal_config WHERE name='site_guild'").fetchone()
            if not site or site[0] != gid or not obj["approved"]:
                abort(404)
            data = read_data(db, obj)
            event = find_event(data, eid) if eid else None
            if eid and not event:
                abort(404)
            if event and request.form.get("revision") != str(event.get("revision", 1)):
                abort(409, "Der Termin wurde zwischenzeitlich geändert. Bitte erneut öffnen.")
            if action=="roster":
                try:uid=int(request.form.get("participant",""))
                except ValueError:abort(400)
                if not 0<uid<2**63:abort(400)
                old=raid_signup.previous(db,gid,eid,uid)
                if not old:abort(404)
                manager=session_record(db)
                if not manager:abort(403)
                status=raid_signup.respond(db,gid,eid,uid,event["revision"],old["character_key"],request.form.get("role"),request.form.get("status"),app.config["GUILD_STORAGE_LIMIT"],manager_actor=manager["id"],spec=request.form.get("spec") or None)
                flash("Teilnahme aktualisiert." if status!="5" else "Teilnehmer auf Ersatzbank.")
                return redirect(url_for("portal.native_event",gid=gid,id=eid))
            if action == "delete":
                if request.form.get("confirm") != "1":
                    abort(400, "Löschen bitte bestätigen.")
                db.execute("DELETE FROM raid_plans WHERE guild_id=? AND event_id=?",(gid,eid))
                data["events"].remove(event)
                db.execute("DELETE FROM event_signups WHERE guild_id=? AND event_id=?", (gid,eid))
                db.execute("DELETE FROM discord_guest_signups WHERE guild_id=? AND event_id=?", (gid,eid))
                db.execute("DELETE FROM hidden_events WHERE guild_id=? AND event_id=?", (gid, eid))
            else:
                title = request.form.get("title", "").strip()
                description = request.form.get("description", "").strip()
                kind = request.form.get("event_type", "")
                start = request.form.get("start", "")
                if not 1 <= len(title) <= 200 or len(description) > 4000 or kind not in ("raid", "dungeon", "community", "other"):
                    abort(400, "Titel, Beschreibung oder Kategorie ungültig.")
                try:
                    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", start):
                        raise ValueError()
                    local = dt.datetime.fromisoformat(start)
                    if not 1901 <= local.year <= 9998:
                        raise ValueError()
                    zone = ZoneInfo(obj["timezone"])
                    if local.replace(tzinfo=zone, fold=0).utcoffset() != local.replace(tzinfo=zone, fold=1).utcoffset():
                        raise ValueError()
                except (ValueError, ZoneInfoNotFoundError):
                    abort(400, "Ungültige oder mehrdeutige lokale Startzeit.")
                try:
                    capacity=int(request.form.get("capacity",0))
                    deadline=int(request.form.get("signup_deadline",0))
                    reminder=int(request.form.get("reminder_minutes",0))
                    limits={r:int(request.form.get("limit_"+r,0)) for r in raid_signup.ROLES}
                    legacy_limit=int(request.form.get("limit_D",event.get("roleLimits",{}).get("D",0) if event else 0))
                    if not 0<=legacy_limit<=100:raise ValueError()
                    if legacy_limit:limits["D"]=legacy_limit
                    repeats=int(request.form.get("repeat_count",1)) if event is None else 1
                    interval=int(request.form.get("repeat_days",7)) if event is None else 7
                    if not 0<=capacity<=100 or not 0<=deadline<=10080 or not 0<=reminder<=10080 or any(not 0<=v<=100 for v in limits.values()) or not 1<=repeats<=26 or not 1<=interval<=365:raise ValueError()
                except ValueError:abort(400,"Ungültiges Limit, Erinnerungszeit oder Terminserie.")
                if event is None:
                    if len(data["events"])+repeats > 5000:
                        abort(429, "Zu viele Termine.")
                    creator=session_record(db)
                    if not creator:abort(403)
                    event = dict(id="web-"+secrets.token_urlsafe(18), source="web", revision=0,
                                 creatorName=default_raid_lead(db,gid,creator),creatorUserId=creator["id"],participantsComplete=True, participants=[])
                    data["events"].append(event)
                # Never replace the original creator with the last editor.
                lead=request.form.get("raid_lead",event.get("raidLead","")).strip() or event.get("creatorName","")
                if len(lead)>100 or any(ord(ch)<32 for ch in lead):abort(400,"Ungültiger Raidlead.")
                event.update(title=title, description=description, eventType=kind,raidLead=lead,
                             startTime=local.isoformat(timespec="seconds"), revision=event["revision"]+1, capacity=capacity, signupDeadline=deadline,roleLimits=limits,reminderMinutes=reminder)
                if repeats>1:
                    if not has_guild_permission(db,obj,session_record(db),"events_series"):abort(404)
                    for n in range(1,repeats):
                        try:
                            occurrence=local+dt.timedelta(days=n*interval)
                            if occurrence.year>9998 or occurrence.replace(tzinfo=zone,fold=0).utcoffset()!=occurrence.replace(tzinfo=zone,fold=1).utcoffset():raise ValueError()
                        except (ValueError,OverflowError):abort(400,"Terminserie enthält eine ungültige oder mehrdeutige lokale Zeit.")
                        data["events"].append(dict(event,id="web-"+secrets.token_urlsafe(18),startTime=occurrence.isoformat(timespec="seconds"),revision=1,participants=[]))
            save_events(db, obj, data)
        flash("Termin gelöscht." if action == "delete" else "Termin gespeichert.")
        return redirect(url_for("portal.guild_page", gid=gid))

    @bp.get("/guild/<gid>/month")
    @bp.get("/guild/month")
    def month_page(gid=None):
        gid = current_guild_id(gid)
        obj=guild(gid)
        if not can_view(obj) or not event_access(obj):abort(404)
        today=dt.datetime.now(ZoneInfo(obj["timezone"])).date()
        try:
            month=dt.date.fromisoformat(request.args.get("month",today.strftime("%Y-%m"))+"-01")
            if not 1901<=month.year<=9998:raise ValueError()
        except ValueError:abort(400)
        calendar_manager=can_manage(obj,"events_roster")
        data=snapshot(obj,owner(obj),manage_web_events=calendar_manager)
        by_day={}
        for e in data["events"]:
            by_day.setdefault(e["startTime"][:10],[]).append(e)
        weeks=[[dict(date=d,events=by_day.get(d.isoformat(),[])) for d in week] for week in calendar.Calendar(firstweekday=0).monthdatescalendar(month.year,month.month)]
        previous=(month-dt.timedelta(days=1)).strftime("%Y-%m")
        following=(month+dt.timedelta(days=32)).replace(day=1).strftime("%Y-%m")
        labels=["Januar","Februar","März","April","Mai","Juni","Juli","August","September","Oktober","November","Dezember"]
        return render_template("portal.html",view="month",guild=obj,month=month,month_label=ui(labels[month.month-1])+" "+str(month.year),weeks=weeks,today=today,previous=previous,following=following,manage=owner(obj),calendar_manager=calendar_manager)
    @bp.get("/guild/<gid>")
    @bp.get("/guild")
    def guild_page(gid=None):
        gid = current_guild_id(gid)
        obj=guild(gid)
        if not can_view(obj) or not event_access(obj): abort(404)
        calendar_manager=can_manage(obj,"events_roster")
        data = snapshot(obj,owner(obj),manage_web_events=calendar_manager)
        # Resolve main labels only in the HTML view, using already projected participant fields.
        if obj["names"] and obj["statuses"] and obj["classes"] and roster_visible(obj) and "signups" not in g.disabled:
            from raid_main_context import attach_main_context
            with connect() as db:
                db.execute("BEGIN")
                # Do not expose hidden fields or alter the public API projection.
                events=[dict(event,source="web") for event in data["events"] if event.get("native")]
                attach_main_context(db,gid,events)
        choices, responses = [], {}
        if calendar_manager and "signups" not in g.disabled:
            with connect() as db:
                guests={(r[0],r[1]):r[2] for r in db.execute("SELECT event_id,character_key,display_name FROM discord_guest_signups WHERE guild_id=?",(gid,))}
            for event in data["events"]:
                for player in event.get("participants",[]):
                    if player.get("guest"):player["guestDisplay"]=guests.get((event["id"],player["name"].casefold()),"")
        if g.user and gid == g.site_id and obj["approved"] and "signups" not in g.disabled:
            with connect() as db:
                db.row_factory = sqlite3.Row
                if signup_access(db,obj,g.user):
                    args = (gid,g.user["id"])
                    choices = raid_signup.choices(db,*args)
                    responses = {r["event_id"]:dict(r) for r in db.execute("SELECT * FROM event_signups WHERE guild_id=? AND user_id=?",args)}
                    for response in responses.values():response["spec"]=canonical_spec(response["spec"],response["role"])
                    now = dt.datetime.now(ZoneInfo(obj["timezone"])).replace(tzinfo=None).isoformat()
                    for event in data["events"]:
                        event["can_reply"] = event["native"] and not event["hidden"] and (dt.datetime.fromisoformat(event["startTime"])-dt.timedelta(minutes=event.get("signupDeadline",0))).isoformat() > now
        return render_template("portal.html",view="guild",guild=obj,data=data,choices=choices,responses=responses,manage=owner(obj),calendar_manager=calendar_manager,personal=False,show_roster=bool(owner(obj) or roster_visible(obj)),show_recipes=bool(owner(obj) or recipes_visible(obj)))
    @bp.route("/guild/<gid>/settings",methods=["GET","POST"])
    @bp.route("/settings/guild",methods=["GET","POST"])
    def settings(gid=None):
        gid = current_guild_id(gid)
        obj=manage(gid)
        if request.method=="POST":
            visibility=request.form.get("visibility","private")
            timezone=request.form.get("timezone","Europe/Berlin")
            if visibility not in ("public","unlisted","private"): abort(400)
            try: ZoneInfo(timezone)
            except (ZoneInfoNotFoundError,ValueError): abort(400,"Ungültige Zeitzone.")
            flags=[int(k in request.form) for k in ("description","names","counts","classes","statuses","levels","history","calendar")]
            with connect() as db:
                write_owner(db,gid,"guild.settings")
                from armory_v2 import SECTIONS
                db.execute("INSERT INTO armory_visibility VALUES (?,?) ON CONFLICT(guild_id) DO UPDATE SET public_sections=excluded.public_sections",(gid,json.dumps([k for k in ("gear",*SECTIONS) if k!="quests/completed" and "armory:"+k in request.form])))
                db.execute("INSERT INTO raid_role_visibility VALUES (?,?) ON CONFLICT(guild_id) DO UPDATE SET visible=excluded.visible",(gid,int("raidroles" in request.form)))
                db.execute("UPDATE guilds SET visibility=?,timezone=?,description=?,names=?,counts=?,classes=?,statuses=?,levels=?,history=?,calendar=? WHERE id=?",(visibility,timezone,*flags,gid))
            flash("Einstellungen gespeichert.")
            return redirect(url_for("portal.settings",gid=gid))
        from armory_v2 import SECTIONS
        av=one("SELECT public_sections FROM armory_visibility WHERE guild_id=?",(gid,))
        from battlenet import suggested_guild_slug,configured
        with connect() as db:
            dc=discord_oauth.config(db)
            bound=db.execute("SELECT server_id FROM discord_config WHERE guild_id=?",(gid,)).fetchone()
        discord_catalog=discord_oauth.catalog(dc,bound[0] if bound else "") if dc["token"] and "discord" not in g.disabled else dict(servers=[],channels=[],error=True)
        return render_template("portal.html",view="settings",discord_catalog=discord_catalog,discord_invite=discord_oauth.bot_invite(dc,bound[0] if bound else ""),bnet_suggested_slug=suggested_guild_slug(obj["name"]),bnet_configured=configured(),bnet_roster=one("SELECT slug,enabled,fetched,attempted FROM bnet_rosters WHERE guild_id=?",(gid,)),armory_flags=[(k,v,k in (json.loads(av["public_sections"]) if av else ["gear","character-media"])) for k,v in {"gear":"Ausrüstung",**SECTIONS}.items() if k!="quests/completed"],guild=obj,data=snapshot(obj,True),roster_visible=roster_visible(obj),recipes_visible=recipes_visible(obj),raid_roles_visible=raid_roles_visible(obj),discord_config=one("SELECT * FROM discord_config WHERE guild_id=?",(gid,)),loot_visible=module_visible(obj,"loot"),keys=rows("SELECT id,kind,label,created,used,revoked FROM guild_keys WHERE guild_id=? AND kind<>'upload' ORDER BY id DESC",(gid,)))
    @bp.post("/guild/<gid>/keys")
    @bp.post("/settings/guild/keys")
    def create_key(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        obj=manage(gid)
        if not obj["approved"]: abort(403)
        kind=request.form.get("kind")
        if kind=="upload": abort(410)
        if kind not in ("viewer","calendar"): abort(400)
        label=request.form.get("label","").strip()[:80] or kind
        token={"viewer":"gsv_","calendar":"gsc_"}[kind]+secrets.token_urlsafe(32)
        with connect() as db:
            current=write_owner(db,gid,"key.create")
            if not current["approved"]:abort(403)
            if kind=="calendar" and rank_permissions.revision(db,gid):abort(409,"Rangmatrix ist aktiv.")
            if db.execute("SELECT count(*) FROM guild_keys WHERE guild_id=? AND revoked=0",(gid,)).fetchone()[0]>=100:abort(429,"Zu viele aktive Schlüssel.")
            db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES (?,?,?,?,?)",(gid,digest(token),kind,label,int(time.time())))
        return render_template("portal.html",view="key",guild=obj,token=token,kind=kind)
    @bp.post("/guild/<gid>/keys/<int:kid>/revoke")
    @bp.post("/settings/guild/keys/<int:kid>/revoke")
    def revoke(kid,gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        manage(gid)
        with connect() as db:
            write_owner(db,gid,"key.revoke")
            db.execute("""DELETE FROM guild_roles WHERE guild_id=? AND user_id IN
                       (SELECT user_id FROM members WHERE guild_id=? AND key_id=?)""", (gid,gid,kid))
            db.execute("UPDATE guild_keys SET revoked=1 WHERE guild_id=? AND id=?",(gid,kid))
        return redirect(url_for("portal.settings",gid=gid))
    @bp.post("/join")
    def join():
        require_login()
        rate("join:"+str(g.user["id"]),20,900)
        k=key_for(request.form.get("key",""),"viewer")
        if not k: abort(403)
        with connect() as db:
            current=write_user(db)
            if not db.execute("SELECT 1 FROM guild_keys k JOIN guilds g ON g.id=k.guild_id WHERE k.id=? AND k.revoked=0 AND k.kind='viewer' AND g.approved=1",(k["id"],)).fetchone():abort(403)
            db.execute("INSERT INTO members VALUES (?,?,?) ON CONFLICT(guild_id,user_id) DO UPDATE SET key_id=excluded.key_id",(k["guild_id"],g.user["id"],k["id"]))
            db.execute("UPDATE guild_keys SET used=? WHERE id=?",(int(time.time()),k["id"]))
        return redirect(url_for("portal.guild_page",gid=k["guild_id"]))
    @bp.post("/guild/<gid>/event-visibility")
    @bp.post("/guild/event-visibility")
    def event_visibility(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        eid=request.form.get("event_id","")
        with connect() as db:
            obj = write_owner(db,gid,"event.visibility",permission="events_visibility")
            data = read_data(db,obj)
            if not any(event["id"] == eid for event in data["events"]):
                abort(404)
            full_access = has_guild_permission(db, obj, session_record(db), None)
            if not full_access and not find_event(data,eid):
                abort(404)
            if request.form.get("hidden")=="1":
                db.execute("INSERT OR IGNORE INTO hidden_events VALUES (?,?)",(gid,eid))
            else:
                db.execute("DELETE FROM hidden_events WHERE guild_id=? AND event_id=?",(gid,eid))
        destination = "portal.guild_page" if request.form.get("from_calendar") == "1" or not full_access else "portal.settings"
        return redirect(url_for(destination,gid=gid))

    @bp.get("/api/v1/events")
    def api_events():
        return jsonify(snapshots=[snapshot(obj,owner(obj)) for obj in rows("SELECT * FROM guilds WHERE approved=1 AND visibility='public' ORDER BY name") if event_access(obj)])
    @bp.get("/api/v1/guilds/<gid>/events")
    def api_guild(gid):
        obj=guild(gid)
        if not can_view(obj) or not event_access(obj): abort(404)
        return jsonify(snapshot(obj,owner(obj)))

    def escape_ics(s):
        return str(s).replace("\\","\\\\").replace("\r\n","\\n").replace("\n","\\n").replace("\r","\\n").replace(";","\\;").replace(",","\\,")
    def fold(line):
        lines=[]; part=""
        for ch in line:
            if len((part+ch).encode("utf-8"))>75:
                lines.append(part); part=" "
            part+=ch
        lines.append(part)
        return "\r\n".join(lines)
    def feed(obj, character=None, *, db=None):
        if not obj or not obj["approved"] or not obj["calendar"]: abort(404)
        data=snapshot(obj,False,db=db)
        tz=ZoneInfo(obj["timezone"])
        stamp=dt.datetime.fromtimestamp(data["exportedAt"],dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines=["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//Guildsync//WoW Guild Calendar//DE","CALSCALE:GREGORIAN","X-WR-CALNAME:"+escape_ics(obj["name"])]
        for e in data["events"]:
            if character is not None and not any(p.get("name","").casefold()==character.casefold() and p.get("status") in (1,3,6,9) for p in e.get("participants",[])): continue
            uid=hashlib.sha256((obj["id"]+":"+e["id"]).encode()).hexdigest()+"@guildsync"
            start=dt.datetime.fromisoformat(e["startTime"]).replace(tzinfo=tz).astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            lines+=["BEGIN:VEVENT","UID:"+uid,"DTSTAMP:"+stamp,"LAST-MODIFIED:"+stamp,"DTSTART:"+start,"SUMMARY:"+escape_ics(e["title"])]
            if e.get("description"): lines.append("DESCRIPTION:"+escape_ics(e["description"]))
            lines.append("END:VEVENT")
        lines.append("END:VCALENDAR")
        return Response("\r\n".join(fold(line) for line in lines)+"\r\n",mimetype="text/calendar",headers={"Content-Disposition":"inline; filename=guildsync.ics"})
    @bp.get("/guild/<gid>/calendar.ics")
    def public_feed(gid):
        with connect() as db:
            db.execute("BEGIN")
            db.row_factory=sqlite3.Row
            obj=db.execute("SELECT * FROM guilds WHERE id=?",(gid,)).fetchone()
            if not obj or obj["visibility"] not in ("public","unlisted"):abort(404)
            if not rank_permissions.publication_allowed(db,gid,"events_read"):abort(404)
            return feed(obj,db=db)
    @bp.get("/calendar/<token>.ics")
    def private_feed(token):
        if len(token)>160:abort(404)
        with connect() as db:
            db.execute("BEGIN")
            db.row_factory=sqlite3.Row
            obj=db.execute("SELECT g.* FROM guilds g JOIN guild_keys k ON k.guild_id=g.id WHERE k.digest=? AND k.kind='calendar' AND k.revoked=0 AND g.approved=1",(digest(token),)).fetchone()
            if not obj or not rank_permissions.publication_allowed(db,obj["id"],"events_read"):abort(404)
            return feed(obj,db=db)
    def personal_allowed(obj,uid):
        if not obj["approved"] or not obj["calendar"] or not obj["names"] or not obj["statuses"]:return False
        with connect() as db:return rank_permissions.allows(db,obj["id"],uid,"events_read") is not False and (obj["visibility"] in ("public","unlisted") or member_of(db,obj["id"],uid))
    @bp.post("/guild/<gid>/personal-calendar")
    @bp.post("/guild/personal-calendar")
    def personal_create(gid=None):
        if gid is None:
            if not g.site_id: abort(404)
            gid = g.site_id
        require_login()
        obj=guild(gid)
        if not personal_allowed(obj,g.user["id"]): abort(404)
        rate("personal:"+str(g.user["id"]),20,3600)
        character=request.form.get("character","").strip()
        names={p["name"].casefold() for e in snapshot(obj,False)["events"] for p in e.get("participants",[])}
        if not character or len(character)>200 or character.casefold() not in names: abort(400,"Charakter nicht in sichtbaren Teilnehmerlisten.")
        token="gsp_"+secrets.token_urlsafe(32)
        with connect() as db:
            current=write_user(db)
            obj=db.execute("SELECT * FROM guilds WHERE id=?",(gid,)).fetchone()
            if not obj or not obj["approved"] or not obj["calendar"] or not obj["names"] or not obj["statuses"]:abort(404)
            if rank_permissions.allows(db,gid,current["id"],"events_read") is False:abort(404)
            if rank_permissions.revision(db,gid) and not rank_permissions.verified_character(db,gid,current["id"],character.casefold()):abort(404)
            if obj["visibility"]=="private" and not member_of(db,gid,current["id"]):abort(404)
            if db.execute("SELECT count(*) FROM personal_feeds WHERE user_id=?",(current["id"],)).fetchone()[0]>=100:abort(429)
            db.execute("INSERT INTO personal_feeds VALUES (?,?,?,?,?)",(digest(token),gid,g.user["id"],character,int(time.time())))
        return render_template("portal.html",view="key",guild=obj,token=token,kind="personal")
    @bp.get("/personal-calendar/<token>.ics")
    def personal_feed(token):
        if len(token)>160: abort(404)
        with connect() as db:
            db.execute("BEGIN")
            db.row_factory=sqlite3.Row
            row=db.execute("SELECT * FROM personal_feeds WHERE digest=?",(digest(token),)).fetchone()
            if not row:abort(404)
            obj=db.execute("SELECT * FROM guilds WHERE id=?",(row["guild_id"],)).fetchone()
            uid=row["user_id"]
            if not obj or not all(obj[k] for k in ("approved","calendar","names","statuses")):abort(404)
            if rank_permissions.allows(db,obj["id"],uid,"events_read") is False:abort(404)
            if obj["visibility"]=="private" and not member_of(db,obj["id"],uid):abort(404)
            if rank_permissions.revision(db,obj["id"]) and not rank_permissions.verified_character(db,obj["id"],uid,row["character"].casefold()):abort(404)
            return feed(obj,row["character"],db=db)
    @bp.post("/account/revoke-calendar")
    @bp.post("/settings/account/revoke-calendar")
    def personal_revoke():
        require_login()
        with connect() as db:
            write_user(db)
            db.execute("DELETE FROM personal_feeds WHERE digest=? AND user_id=?",(request.form.get("id",""),g.user["id"]))
        return redirect(url_for("portal.account"))
    app.jinja_env.filters['role_labels']=role_labels
    install_assets(app,connect)
    raid_plan.install(bp,connect,manage,write_owner,read_data,find_event)
    raid_series.install(bp,app,connect,manage,write_owner)
    diagnostics.install(bp,app,connect,write_owner)
    wishlist.install(bp,connect,write_user)
    app.register_blueprint(bp)
    def create_setup_token():
        token=secrets.token_urlsafe(32)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users WHERE admin=1").fetchone(): raise SystemExit("Admin already exists.")
            db.execute("INSERT INTO portal_config VALUES ('setup_token',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(digest(token),))
        print("One-time setup code:",token)
    return create_setup_token
