"""Security regression for the fixed Forever profile request boundary."""
import unittest
from urllib.parse import parse_qs, urlsplit

from armory_v2 import SECTIONS, profile_section_url, read_profile_section
from unittest.mock import patch
from urllib.error import HTTPError


class ProfileSectionUrlTests(unittest.TestCase):
    def test_only_fixed_origins_and_enumerated_paths(self):
        for region in ("eu","us"):
            for section in SECTIONS:
                with self.subTest(region=region,section=section):
                    url=urlsplit(profile_section_url(region,"motrisch-ä",section,"en_US"))
                    self.assertEqual(url.scheme,"https")
                    self.assertEqual(url.netloc,region+".api.blizzard.com")
                    self.assertEqual(url.path,"/profile/wow/character/motrisch-%C3%A4/"+section)
                    self.assertEqual(parse_qs(url.query)["namespace"],["profile-forever-"+region])
                    expected="de_DE" if region=="eu" and section=="character-media" else "en_US"
                    self.assertEqual(parse_qs(url.query)["locale"],[expected])
                    self.assertFalse(url.fragment)

    def test_rejects_untrusted_url_parts(self):
        for args in (
            ("eu.evil.example","test","professions","de_DE"),
            ("eu","../other","professions","de_DE"),
            ("eu","test%2fother","professions","de_DE"),
            ("eu","test?x=y","professions","de_DE"),
            ("eu","test","//evil.example","de_DE"),
            ("eu","test","../other","de_DE"),
            ("eu","test","professions","de_DE&namespace=evil"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                profile_section_url(*args)

    def test_profile_transport_fixed_authorities_and_origin_form(self):
        for region in ("eu","us"):
            with self.subTest(region=region), patch("armory_v2.HTTPSConnection") as factory:
                conn=factory.return_value
                response=conn.getresponse.return_value
                response.status=200
                response.read.return_value=b'{"primaries":[]}'
                self.assertEqual(read_profile_section(region,"motrisch-ä","professions","de_DE","test-token"),{"primaries":[]})
                factory.assert_called_once_with(region+".api.blizzard.com",timeout=4)
                method,target=conn.request.call_args.args
                self.assertEqual(method,"GET")
                self.assertTrue(target.startswith("/profile/wow/character/motrisch-%C3%A4/professions?"))
                self.assertFalse(urlsplit(target).netloc)
                self.assertEqual(conn.request.call_args.kwargs["headers"]["Authorization"],"Bearer test-token")
                response.read.assert_called_once_with(1024*1024+1)
                conn.close.assert_called_once()

    def test_profile_transport_no_redirect_or_oversized_response(self):
        with patch("armory_v2.HTTPSConnection") as factory:
            conn=factory.return_value
            response=conn.getresponse.return_value
            response.status=302
            with self.assertRaises(HTTPError):
                read_profile_section("eu","fixture","professions","de_DE","test-token")
            response.read.assert_not_called()
            self.assertEqual(factory.call_count,1)
            conn.close.assert_called_once()
        with patch("armory_v2.HTTPSConnection") as factory:
            conn=factory.return_value
            response=conn.getresponse.return_value
            response.status=200
            response.read.return_value=b"x"*(1024*1024+1)
            with self.assertRaises(ValueError):
                read_profile_section("eu","fixture","professions","de_DE","test-token")
            conn.close.assert_called_once()
        with patch("armory_v2.HTTPSConnection") as factory:
            with self.assertRaises(ValueError):
                read_profile_section("eu","../other","professions","de_DE","test-token")
            factory.assert_not_called()
