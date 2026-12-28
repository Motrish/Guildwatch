"""Offline release-lock and authenticated AH role regressions for #229.

Only the dedicated PostgreSQL application runner may create these fixtures.
No production credentials, real provider requests or runtime changes.
"""
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask
from PIL import Image

from auctionhouse.item_visuals import forever_icon_url
from local_assets import install_local_assets, local_asset_url, named_icon_sources


class AHServerFallbackTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name) / "web-assets"
        self.app = Flask(__name__, static_folder=str(Path(__file__).resolve().parents[1] / "static"))
        self.app.secret_key = "isolated-media-fixture"
        # Deliberately allow the actual proxy's fetch path, with the HTTP
        # transport replaced below; Flask TESTING=True would skip the fetch.
        self.app.testing = False
        install_local_assets(self.app, Mock(side_effect=AssertionError("unexpected DB request")))
        self.primary = forever_icon_url(13444)
        self.alternate = "https://render.worldofwarcraft.com/forever-eu/icons/56/123456.png"
        self.named = named_icon_sources(self.primary.rsplit("/", 1)[1][:-4])[1]
        with self.app.test_request_context():
            self.path = local_asset_url(self.primary, self.alternate)
        for target, value in (("local_assets.cache_dir", Mock(return_value=self.cache)),
                              ("local_assets._failed", {}), ("local_assets._last_trim", 0)):
            guard = patch(target, value)
            guard.start()
            self.addCleanup(guard.stop)

    def test_invalid_primary_uses_decoded_blizzard_alternate_and_cache(self):
        raster = io.BytesIO()
        Image.new("RGB", (4, 3), (12, 34, 56)).save(raster, format="PNG")
        def fetch(request, **kwargs):
            if request.full_url == self.primary:
                return io.BytesIO(b"<svg>not a raster</svg>")
            if request.full_url == self.alternate:
                return io.BytesIO(raster.getvalue())
            self.fail("unexpected candidate")
        with patch("local_assets._opener.open", side_effect=fetch) as transport:
            with self.app.test_client() as client:
                response = client.get(self.path)
                self.addCleanup(response.close)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/png")
                self.assertNotIn("X-Guildwatch-Asset", response.headers)
                self.assertNotIn("Location", response.headers)
                with Image.open(io.BytesIO(response.data)) as rendered:
                    self.assertEqual(rendered.size, (4, 3))
                    self.assertEqual(rendered.getpixel((0, 0)), (12, 34, 56))
                self.assertEqual([x.args[0].full_url for x in transport.call_args_list],
                                 [self.primary, self.alternate])
                transport.reset_mock()
                cached = client.get(self.path)
                self.addCleanup(cached.close)
                self.assertEqual(cached.data, response.data)
                transport.assert_not_called()

    def test_all_approved_cdns_unavailable_returns_local_svg_and_backoff(self):
        with patch("local_assets._opener.open", side_effect=OSError("fixture CDN outage")) as transport:
            with self.app.test_client() as client:
                for attempt in range(2):
                    with self.subTest(attempt=attempt):
                        response = client.get(self.path)
                        self.addCleanup(response.close)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.mimetype, "image/svg+xml")
                        self.assertEqual(response.headers["X-Guildwatch-Asset"], "fallback")
                        self.assertNotIn("Location", response.headers)
                        self.assertEqual(response.data,
                            (Path(self.app.static_folder) / "icon-fallback.svg").read_bytes())
                        self.assertEqual(list(self.cache.glob("*.png")), [])
                self.assertEqual([x.args[0].full_url for x in transport.call_args_list],
                                 [self.primary, self.alternate, self.named])


@unittest.skipUnless(os.getenv("GUILDWATCH_TEST_POSTGRES_DSN"), "Dedicated PostgreSQL test DB required")
class AHBasisAccessTests(unittest.TestCase):
    PATHS = ("/ah", "/ah/items", "/ah/items/13444", "/api/ah/items/13444/history?days=7")
    SETTINGS = "/settings/admin/auctionhouse"

    def setUp(self):
        from app import app, connect
        from test_portal import reset_postgres_fixture
        from auctionhouse import settings
        self.app, self.connect, self.settings = app, connect, settings
        # Assert the real optional gate before enabling only the synthetic
        # basis eligibility, never patch OPTIONAL_RUNTIME_READY to True.
        self.assertFalse(settings.OPTIONAL_RUNTIME_READY)
        for guard in (
            patch.dict(app.config, TESTING=True, SESSION_COOKIE_SECURE=False,
                       BNET_ORIGIN="https://guildsync.motrish.de"),
            patch.object(settings, "RUNTIME_READY", True),
            patch("portal.worker_mode", return_value="external"),
            patch("auctionhouse.blizzard.Blizzard.get", side_effect=AssertionError("external Blizzard request")),
            patch("auctionhouse.ai.json_request", side_effect=AssertionError("external AI request")),
            patch("auctionhouse.news.json_request", side_effect=AssertionError("external news request")),
            patch("auctionhouse.news.request", side_effect=AssertionError("external news request")),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        now = int(time.time())
        stamp = datetime.now(timezone.utc)
        self.basis = dict(settings.DEFAULT, revision=1, enabled=True)
        with connect() as db:
            reset_postgres_fixture(db)
            db.execute("DELETE FROM portal_config WHERE name IN ('site_guild','site_preferences','blizzard_settings','auctionhouse_settings','auctionhouse_activation_receipt')")
            db.execute("INSERT INTO users(id,username,password,admin) VALUES (1,'owner','unused',0),(2,'member','unused',0),(3,'outsider','unused',0),(4,'admin','unused',1)")
            db.execute("INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar,names,statuses) VALUES ('g1','Forever:EU:PvE:Alliance','Guild A',1,1,'public',1,1,1),('g2','Forever:EU:PvE:Alliance','Guild B',1,1,'private',1,1,1)")
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO portal_config VALUES ('blizzard_settings',%s)",
                       (json.dumps(dict(client="fixture-id",secret="fixture-secret",origin="https://guildsync.motrish.de")),))
            db.execute("INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,%s,0,%s)",
                       (now,json.dumps([dict(id=42,slug="main",name="Main",rank=1)])))
            db.execute("INSERT INTO bnet_access VALUES ('g1',2,%s,1)", (now+3600,))
            # A different-guild invitation must not be a site-guild grant.
            key = db.execute("INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g2','fixture-other-guild','viewer','Other guild',0) RETURNING id").fetchone()[0]
            db.execute("INSERT INTO members VALUES ('g2',3,%s)", (key,))
            snapshot = db.execute("INSERT INTO ah_snapshots(market,observed_at,source_at,fingerprint) VALUES ('eu:2:111',%s,%s,'role-fixture') RETURNING id",(stamp,stamp)).fetchone()[0]
            db.execute("INSERT INTO ah_prices(snapshot_id,item_id,units,listings,minimum,market,maximum,cheap_units) VALUES (%s,13444,20,2,9000,10000,11000,0)", (snapshot,))
            self.store_config(db, self.basis)

    def store_config(self, db, value):
        ah = self.settings
        context, blocker = ah.activation_context(db)
        self.assertIsNone(blocker)
        for key, data in ((ah.NAME, json.dumps(value)), (ah.RECEIPT, ah.receipt(value, context))):
            db.execute("INSERT INTO portal_config VALUES (%s,%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (key,data))

    def client(self, username):
        from test_portal import fixture_session
        client = self.app.test_client()
        if username:
            with client.session_transaction() as state:
                state["sid"] = fixture_session(username)
            # Establish the normal CSRF nonce without forging a role.
            client.get("/dashboard")
        return client

    def assert_paths(self, client, status):
        for path in self.PATHS:
            with self.subTest(path=path, status=status):
                response = client.get(path)
                self.assertEqual(response.status_code, status)
                self.assertIn("no-store", response.headers["Cache-Control"])

    def test_distinct_authenticated_roles_and_current_membership(self):
        clients = {name: self.client(name) for name in ("owner","member","outsider","admin")}
        for visibility in ("public","private"):
            with self.subTest(visibility=visibility):
                with self.connect() as db:
                    db.execute("UPDATE guilds SET visibility=%s WHERE id='g1'",(visibility,))
                for name, client in clients.items():
                    self.assert_paths(client, 404 if name == "outsider" else 200)
                    self.assertEqual(client.get(self.SETTINGS).status_code, 200 if name == "admin" else 403)
                self.assert_paths(self.client(None),404)
        self.assertEqual(clients["member"].get(self.PATHS[-1]).json["points"][0]["market"],10000)
        # Reuse the very same authenticated cookie after membership expires.
        with self.connect() as db:
            db.execute("UPDATE bnet_access SET expires=%s WHERE guild_id='g1' AND user_id=2",(int(time.time())-1,))
        self.assert_paths(clients["member"],404)
        self.assert_paths(clients["owner"],200)
        self.assert_paths(clients["admin"],200)

    def test_optional_routes_and_worker_closed_with_valid_basis_receipt(self):
        from auctionhouse.scheduler import run_once
        client = self.client("admin")
        self.assert_paths(client,200)
        self.assertEqual(client.get("/ah/news").status_code,404)
        self.assertEqual(client.get("/ah/events/1").status_code,404)
        with client.session_transaction() as state:
            csrf = state["csrf"]
        self.assertEqual(client.post("/ah/items/13444/analysis",data=dict(csrf=csrf)).status_code,409)
        runner = Mock()
        self.assertTrue(run_once(self.connect,runner))
        self.assertEqual([call.args[1] for call in runner.call_args_list],
                         ["ah-capture","ah-localize","ah-visuals"])
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM ah_item_jobs").fetchone()[0],0)
            self.assertEqual(self.settings.load(db),self.basis)
            # Even a perfectly matching synthetic receipt cannot open optional
            # AI/news execution. This is stronger than a stale/forged receipt.
            for changes in (dict(provider="openai",model="fixture",ai_key="fixture-key"),dict(news_enabled=True)):
                self.store_config(db,dict(self.basis,**changes))
                self.assertIsNone(self.settings.active_config(db))
                db.commit()
                self.assert_paths(client,404)
                runner.reset_mock()
                self.assertFalse(run_once(self.connect,runner))
                runner.assert_not_called()
            self.store_config(db,self.basis)

    def test_form_cannot_enable_optional_features_with_valid_preflight(self):
        ah = self.settings
        admin = self.client("admin")
        disabled = dict(self.basis, enabled=False)
        with self.connect() as db:
            self.store_config(db,disabled)
            db.execute("DELETE FROM portal_config WHERE name=%s",(ah.RECEIPT,))
        import re
        page = admin.get(self.SETTINGS)
        self.assertEqual(page.status_code,200)
        token = re.search(r'name="preflight_token" value="([^"]+)"',page.text).group(1)
        with admin.session_transaction() as state:
            csrf = state["csrf"]
        form = dict(csrf=csrf,revision="1",enabled="1",confirm_activation="auctionhouse",
                    preflight_token=token,provider="none",model="",ai_key="",poll_minutes="30",
                    ai_minutes="30",news_minutes="15",ai_daily_limit="120")
        for changes in (dict(provider="openai",model="fixture",ai_key="fixture-key"),dict(news_enabled="1")):
            with self.subTest(changes=changes):
                self.assertEqual(admin.post(self.SETTINGS,data=dict(form,**changes)).status_code,409)
                with self.connect() as db:
                    self.assertEqual(ah.load(db),disabled)
                    self.assertIsNone(db.execute("SELECT value FROM portal_config WHERE name=%s",(ah.RECEIPT,)).fetchone())
        # Positive control: same still-valid token permits only the synthetic
        # disabled-options basis activation, proving rejections were specific.
        self.assertEqual(admin.post(self.SETTINGS,data=form).status_code,303)
        self.assert_paths(admin,200)
        self.assertEqual(admin.get("/ah/news").status_code,404)
