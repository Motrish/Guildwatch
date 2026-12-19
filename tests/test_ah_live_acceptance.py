"""One-shot operator QA is offline under CI; no real endpoints or credentials."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

from scripts import ah_live_acceptance as qa
from auctionhouse import settings
from auctionhouse.catalog import load_catalog
from auctionhouse.http import TransportError


class LiveAcceptanceTests(unittest.TestCase):
    def invoke(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = qa.main(list(args))
        return rc, json.loads(output.getvalue())

    def test_default_plan_never_reads_credentials_or_calls_providers(self):
        with patch.object(qa, "read_credentials") as creds, patch.object(qa, "check_blizzard") as b, \
             patch.object(qa, "check_news") as n, patch.object(qa, "check_ai") as a:
            rc, report = self.invoke()
            self.assertEqual(rc, 0)
            self.assertEqual(report["status"], "plan_only")
            self.assertFalse(report["activation_authorized"])
            for call in (creds, b, n, a):
                call.assert_not_called()
            self.assertEqual(self.invoke("--check", "blizzard", "--credentials-file", "not-read")[0], 1)
            self.assertEqual(self.invoke("--check", "ai", "--execute", "--credentials-file", "not-read")[0], 1)
            self.assertEqual(self.invoke("--check", "news", "--execute", "--credentials-file", "not-read")[0], 1)
            creds.assert_not_called()

    def test_lock_or_mapping_change_fails_before_network(self):
        with patch.object(settings, "RUNTIME_READY", True), patch.object(qa, "check_news") as news:
            self.assertEqual(self.invoke("--check", "news", "--execute")[0], 1)
            news.assert_not_called()
        with patch.dict(settings.MARKETS, {qa.MARKET: ("eu", 2, 114, "alliance")}):
            self.assertEqual(self.invoke()[0], 1)
        self.assertFalse(settings.RUNTIME_READY)

    @unittest.skipUnless(os.name == "posix", "POSIX protected secret files")
    def test_credentials_file_protected_and_no_secrets_in_rejections(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.json"
            path.write_text('{"client_id":"MARKER_CLIENT","client_secret":"MARKER_SECRET"}')
            path.chmod(0o644)
            with self.assertRaises(qa.ProbeError):
                qa.read_credentials(path, ("client_id", "client_secret"))
            path.chmod(0o600)
            self.assertEqual(qa.read_credentials(path, ("client_id", "client_secret"))["client_secret"], "MARKER_SECRET")
            link = Path(folder) / "link"
            link.symlink_to(path)
            with self.assertRaises(qa.ProbeError):
                qa.read_credentials(link, ("client_id", "client_secret"))
            path.write_text('{"client_id":"MARKER_CLIENT","client_id":"duplicate","client_secret":"MARKER_SECRET"}')
            with self.assertRaises(qa.ProbeError):
                qa.read_credentials(path, ("client_id", "client_secret"))
            rc, report = self.invoke("--check", "blizzard", "--execute", "--credentials-file", str(path))
            self.assertEqual(rc, 1)
            self.assertNotIn("MARKER", json.dumps(report))

    def test_blizzard_uses_native_adapter_and_fixed_budget(self):
        calls = []
        stamp = format_datetime(datetime.now(timezone.utc), usegmt=True)
        def request(url, **kw):
            calls.append(url)
            if url == "https://oauth.battle.net/token":
                return {"access_token": "MARKER_TOKEN", "expires_in": 3600}, {}
            self.assertTrue(url.startswith("https://eu.api.blizzard.com/"))
            if "/auctions/?" in url:
                return {"auctions": [{"id": 111, "name": "Alliance Auction House"}]}, {}
            if "/auctions/111/commodities?" in url:
                return {"id": 111, "auctions": [{"id": 2, "item": {"id": 13444}, "quantity": 20, "unit_price": 90}]}, {"Last-Modified": stamp}
            if "/auctions/111?" in url:
                return {"id": 111, "auctions": [{"id": 1, "item": {"id": 13444}, "quantity": 2, "buyout": 201}]}, {"Last-Modified": stamp}
            if "/media/item/13444?" in url:
                return {"id": 13444, "assets": [{"key": "icon", "value": "https://render.worldofwarcraft.com/forever/icons/56/item.jpg"}]}, {}
            if "/item/13444?" in url:
                return {"id": 13444, "name": "Fixture", "description": "Fixture description"}, {}
            self.fail("Unexpected request")
        with patch("auctionhouse.blizzard.json_request", side_effect=request):
            value = qa.check_blizzard({"client_id": "MARKER_CLIENT", "client_secret": "MARKER_SECRET"}, 13444, load_catalog())
        self.assertEqual(len(calls), 8)
        self.assertEqual(value["data_requests"], 7)
        self.assertEqual(value["oauth_attempts"], 1)
        self.assertEqual(value["sample_minimum_copper"], 90)
        self.assertEqual(value["sample_units"], 22)
        self.assertTrue(value["freshness_verified"])
        self.assertTrue(value["validated_media_url_present"])
        self.assertEqual(value["media_status"],"validated")
        self.assertTrue(value["pinned_icon_available"])
        self.assertEqual(value["status"], "review_required")
        self.assertNotIn("MARKER", json.dumps(value))
        self.assertTrue(value["manual_market_comparison_required"])

    def test_blizzard_wrong_house_stops_after_index(self):
        with patch("auctionhouse.blizzard.json_request", side_effect=[({"access_token":"marker"},{}),
              ({"auctions":[{"id":111,"name":"Horde Auction House"}]},{})]) as call:
            with self.assertRaises(TransportError):
                qa.check_blizzard({"client_id":"fixture","client_secret":"fixture"},13444,load_catalog())
            self.assertEqual(call.call_count, 2)

    def test_new_blizzard_paths_and_oauth_retry_are_rejected(self):
        client = qa.IsolatedBlizzard(qa.Settings(qa.no_database, *qa.IDENTITY), 13444)
        with patch("auctionhouse.blizzard.json_request") as call:
            with self.assertRaises(qa.ProbeError):
                client.get("/arbitrary")
            client.auth_attempts = 1
            with self.assertRaises(qa.ProbeError):
                client.authenticate()
            call.assert_not_called()

    def test_news_budget_and_no_raw_contents(self):
        def forum(guard):
            for _ in range(25):
                guard()
            return [{"body": "MARKER_BODY"}]
        def hotfix(guard):
            guard()
            return [{"body": "MARKER_HOTFIX"}]
        with patch.object(qa, "forum_posts", side_effect=forum), patch.object(qa,"hotfix_post",side_effect=hotfix):
            v = qa.check_news()
            self.assertEqual(v["request_attempts"], 26)
            self.assertEqual(v["status"], "transport_pass")
            self.assertNotIn("MARKER", json.dumps(v))
        def too_many(guard):
            for _ in range(27):
                guard()
        with patch.object(qa,"forum_posts",side_effect=too_many), self.assertRaises(qa.ProbeError):
            qa.check_news()

    def test_ai_one_synthetic_request_and_cap(self):
        for provider, cap in (("openai","max_completion_tokens"),("google","max_tokens"),("nvidia","max_tokens")):
            with self.subTest(provider=provider), patch.object(qa, "json_request", return_value=({"choices":[{"message":{"content":"{\"ok\": true}"}}]},{})) as request:
                v = qa.check_ai({"provider":provider,"model":"fixture-model","api_key":"MARKER_SECRET"})
                self.assertEqual(request.call_count, 1)
                body = json.loads(request.call_args.kwargs["data"])
                self.assertEqual(body[cap], 128)
                self.assertFalse(body["stream"])
                self.assertNotIn("MARKER_SECRET", json.dumps(body))
                self.assertNotIn("MARKER_SECRET", json.dumps(v))
                self.assertEqual(v["status"], "transport_pass")
        with patch.object(qa, "json_request", return_value=({"choices":[{"message":{"content":"MARKER_UNTRUSTED"}}]},{})):
            with self.assertRaises(qa.ProbeError):
                qa.check_ai({"provider":"openai","model":"fixture-model","api_key":"MARKER_SECRET"})

    def test_missing_stale_or_future_source_cannot_authorize_current_market(self):
        from auctionhouse.db import snapshot_fresh
        from auctionhouse.views import fresh
        current=datetime.now(timezone.utc)
        with patch("auctionhouse.db.now",return_value=current):
            self.assertTrue(fresh({"observed_at":current,"source_at":current}))
            for source in (None,current-timedelta(hours=3),current+timedelta(minutes=6)):
                self.assertFalse(fresh({"observed_at":current,"source_at":source}))
            self.assertFalse(snapshot_fresh({"observed_at":current+timedelta(hours=1),"source_at":current},current))

    def test_blizzard_requires_both_timezone_aware_headers_and_rejects_future(self):
        from auctionhouse.blizzard import Blizzard
        client=Blizzard(qa.Settings(qa.no_database,*qa.IDENTITY))
        good=format_datetime(datetime.now(timezone.utc),usegmt=True)
        future=format_datetime(datetime.now(timezone.utc)+timedelta(minutes=10),usegmt=True)
        index={"auctions":[{"id":111,"name":"Alliance Auction House"}]}
        empty={"id":111,"auctions":[]}
        for malformed in ({},{"Last-Modified":"Sat, 19 Dec 2026 00:00:00"}):
            client.validated=False
            with patch.object(client,"get",side_effect=[(index,{}),(empty,{"Last-Modified":good}),(empty,malformed)]):
                self.assertIsNone(client.fetch({})[1])
        client.validated=False
        with patch.object(client,"get",side_effect=[(index,{}),(empty,{"Last-Modified":good}),(empty,{"Last-Modified":future})]):
            with self.assertRaises(TransportError):client.fetch({})

    def test_runtime_ai_enforces_payload_and_completion_limits_before_spend(self):
        from auctionhouse.ai import ask,MAX_REQUEST_BYTES,MAX_COMPLETION_TOKENS
        for provider, cap in (("openai","max_completion_tokens"),("google","max_tokens"),("nvidia","max_tokens")):
            cfg=qa.Settings(qa.no_database,*qa.IDENTITY,provider=provider,model="fixture",ai_key="fixture")
            with patch("auctionhouse.ai.spend",return_value=True) as budget, patch("auctionhouse.ai.json_request",return_value=({"choices":[{"message":{"content":"{}"}}]},{})) as call:
                with self.assertRaises(TransportError):ask(cfg,"test",{"x":"x"*MAX_REQUEST_BYTES})
                budget.assert_not_called();call.assert_not_called()
                self.assertEqual(ask(cfg,"test",{}),{})
                budget.assert_called_once();call.assert_called_once()
                payload=json.loads(call.call_args.kwargs["data"])
                self.assertEqual(payload[cap],MAX_COMPLETION_TOKENS)
                self.assertFalse(payload["stream"])

    def test_untrusted_exception_is_redacted(self):
        with patch.object(qa, "check_news", side_effect=RuntimeError("MARKER_SECRET")):
            rc, report = self.invoke("--check","news","--execute")
            self.assertEqual(rc, 1)
            self.assertNotIn("MARKER", json.dumps(report))
        with self.assertRaises(qa.ProbeError):
            qa.no_database()
