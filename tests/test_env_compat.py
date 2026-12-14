import unittest
from env_compat import setting

class EnvCompatibilityTests(unittest.TestCase):
    def test_precedence_and_redaction(self):
        self.assertEqual(setting("GUILDWATCH_DB","default",{}),"default")
        self.assertEqual(setting("GUILDWATCH_DB","default",{"GUILDSYNC_DB":"old"}),"old")
        self.assertEqual(setting("GUILDWATCH_DB","default",{"GUILDWATCH_DB":"","GUILDSYNC_DB":"old"}),"old")
        with self.assertWarns(RuntimeWarning) as warning:
            self.assertEqual(setting("GUILDWATCH_DB","default",{"GUILDWATCH_DB":"new","GUILDSYNC_DB":"old"}),"new")
        self.assertNotIn("'old'",str(warning.warning))
        self.assertNotIn("'new'",str(warning.warning))
