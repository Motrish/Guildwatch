import unittest
from blizzard_config import public_origin

class PublicOriginTests(unittest.TestCase):
    def test_configured_and_legacy_origins(self):
        self.assertEqual(public_origin({"origin":"https://guild.example"}, {"GUILDSYNC_PUBLIC_URL":"https://legacy.example"}),"https://guild.example")
        self.assertEqual(public_origin({}, {"GUILDSYNC_PUBLIC_URL":"https://legacy.example/"}),"https://legacy.example")
        with self.assertWarns(RuntimeWarning):
            self.assertEqual(public_origin({}, {"GUILDWATCH_PUBLIC_URL":"https://new.example","GUILDSYNC_PUBLIC_URL":"https://legacy.example"}),"https://new.example")
        self.assertEqual(public_origin({}, {}),"")
    def test_invalid_origins(self):
        for origin in ("http://guild.example","https://guild.example/path","https://user@guild.example","https://guild.example?x=1"):
            with self.assertRaises(ValueError):
                public_origin({"origin":origin},{})
