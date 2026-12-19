"""Discord OAuth transport: no redirects and bounded provider responses."""
import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import Request
from discord_oauth import API, MAX_RESPONSE_BYTES, NoRedirect, _opener, api

class DiscordTransportTests(unittest.TestCase):
    def response(self, body, status=200):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = status
        response.read.return_value = body
        return response

    def test_fixed_endpoint_and_bounded_json(self):
        for value in ({"id": "1"}, [{"id": "1"}]):
            with self.subTest(value=value):
                response = self.response(json.dumps(value).encode())
                with patch.object(_opener, "open", return_value=response) as opened:
                    self.assertEqual(api("/users/@me", "Bearer fixture"), value)
                    request = opened.call_args.args[0]
                    self.assertEqual(request.full_url, API + "/users/@me")
                    self.assertEqual(request.get_header("Authorization"), "Bearer fixture")
                    self.assertEqual(opened.call_args.kwargs["timeout"], 8)
                    response.read.assert_called_once_with(MAX_RESPONSE_BYTES + 1)

    def test_oversized_and_invalid_json_fail_closed(self):
        for body in (b"x" * (MAX_RESPONSE_BYTES + 1), b"null", b"42", b"not-json"):
            with self.subTest(length=len(body)):
                with patch.object(_opener, "open", return_value=self.response(body)):
                    with self.assertRaises(ValueError):
                        api("/users/@me", "Bearer fixture")

    def test_redirect_handler_refuses_all_redirects(self):
        handler = next(h for h in _opener.handlers if isinstance(h, NoRedirect))
        for status in (301, 302, 303, 307, 308):
            for method in ("GET", "POST"):
                with self.subTest(status=status, method=method):
                    req = Request(API + "/users/@me", headers={"Authorization": "Bearer fixture"}, method=method)
                    self.assertIsNone(handler.redirect_request(req, None, status, "redirect", {}, "https://example.invalid/"))
        with patch.object(_opener, "open", side_effect=HTTPError(API, 302, "redirect", None, None)) as opened:
            with self.assertRaises(HTTPError):
                api("/users/@me", "Bearer fixture")
            opened.assert_called_once()

    def test_empty_revocation_response(self):
        response = self.response(b"", 204)
        with patch.object(_opener, "open", return_value=response):
            self.assertEqual(api("/oauth2/token/revoke", data={"token": "fixture"}), {})
            response.read.assert_not_called()

class PublicTransportTests(unittest.TestCase):
    def test_public_provider_requests_refuse_redirects(self):
        from security import NoExternalRedirect, _public_opener, public_urlopen
        from wow_assets import urlopen as item_open
        from recipe_assets import urlopen as recipe_open
        from discord_visuals import urlopen as icon_open
        self.assertIs(item_open, public_urlopen)
        self.assertIs(recipe_open, public_urlopen)
        self.assertIs(icon_open, public_urlopen)
        handler = next(h for h in _public_opener.handlers if isinstance(h, NoExternalRedirect))
        req = Request("https://example.invalid/items")
        self.assertIsNone(handler.redirect_request(req, None, 302, "redirect", {}, "http://127.0.0.1/"))
        with patch.object(_public_opener, "open", side_effect=HTTPError(req.full_url, 302, "redirect", None, None)) as opened:
            with self.assertRaises(HTTPError):
                public_urlopen(req, timeout=4)
            opened.assert_called_once_with(req, timeout=4)
