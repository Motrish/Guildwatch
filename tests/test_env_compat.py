import unittest
from env_compat import setting

class EnvCompatibilityTests(unittest.TestCase):
    def test_precedence_and_redaction(self):
        self.assertEqual(setting("GUILDWATCH_PUBLIC_URL","default",{}),"default")
        self.assertEqual(setting("GUILDWATCH_PUBLIC_URL","default",{"GUILDSYNC_PUBLIC_URL":"old"}),"old")
        self.assertEqual(setting("GUILDWATCH_PUBLIC_URL","default",{"GUILDWATCH_PUBLIC_URL":"","GUILDSYNC_PUBLIC_URL":"old"}),"old")
        with self.assertWarns(RuntimeWarning) as warning:
            self.assertEqual(setting("GUILDWATCH_PUBLIC_URL","default",{"GUILDWATCH_PUBLIC_URL":"new","GUILDSYNC_PUBLIC_URL":"old"}),"new")
        self.assertNotIn("'old'",str(warning.warning))
        self.assertNotIn("'new'",str(warning.warning))
