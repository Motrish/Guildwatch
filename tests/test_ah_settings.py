"""Administrative settings projection and revision checks, no live API."""
import unittest
from auctionhouse.settings import DEFAULT, Conflict, public, update


def submission(revision=0, **changes):
    return dict(revision=str(revision),provider="openai",model="model",
                ai_key="",poll_minutes="15",ai_minutes="30",news_minutes="15",
                ai_daily_limit="120", **{}) | changes


class AdminSettingsTests(unittest.TestCase):
    def test_key_rotation_and_clear(self):
        value=update(DEFAULT,submission(ai_key="fixture-A"))
        retained=update(value,submission(1))
        self.assertEqual(retained["ai_key"],"fixture-A")
        switched=update(value,submission(1,provider="google"))
        self.assertEqual(switched["ai_key"],"")
        self.assertEqual(update(value,submission(1,clear_key="1"))["ai_key"],"")
        self.assertEqual(update(value,submission(1,provider="none"))["ai_key"],"")

    def test_projection_and_market(self):
        value=update(DEFAULT,submission(ai_key="fixture-A"))
        projection=public(value,"Forever:EU:PvE:Alliance",True)
        self.assertNotIn("ai_key",projection)
        self.assertNotIn("fixture-A",repr(projection))
        self.assertEqual(projection["market"],"eu:2:111")
        self.assertTrue(projection["key_present"])
        self.assertFalse(projection["runtime_ready"])
        self.assertFalse(public(value,"Forever:EU:PvP:Horde",True)["supported"])

    def test_revision_and_activation_locked(self):
        value=update(DEFAULT,submission())
        with self.assertRaises(Conflict):update(value,submission())
        with self.assertRaises(Conflict):update(value,submission(1,enabled="1"))

    def test_validation(self):
        for fields in ({"ai_daily_limit":"0"},{"poll_minutes":"1"},{"ai_key":"bad key"},
                       {"provider":"custom"},{"clear_key":"1","ai_key":"replacement"}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                update(DEFAULT,submission(**fields))
