"""Security regression for the fixed Forever profile request boundary."""
import unittest
from urllib.parse import parse_qs, urlsplit

from armory_v2 import SECTIONS, profile_section_url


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
