"""Administrative settings projection and revision checks, no live API."""
import unittest
from auctionhouse.settings import DEFAULT, Conflict, public, update, preflight, active_config, _verify_review, _review_token
from unittest.mock import Mock, patch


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

    def test_locked_preflight_is_read_only_and_never_issues_token(self):
        db=Mock()
        with patch("auctionhouse.settings.load",return_value=DEFAULT.copy()), \
             patch("auctionhouse.settings.activation_context",return_value=({"realm":"Forever:EU:PvE:Alliance"},None)):
            result=preflight(db,"session","secret",external_worker=True,now=1000)
        self.assertEqual(result["blockers"],["locked"])
        self.assertEqual(result["token"],"")
        self.assertFalse(result["activation_authorized"])
        self.assertFalse(result["active"])
        db.execute.assert_not_called()

    def test_review_token_binds_revision_target_session_and_expiry(self):
        context=dict(guild="g",realm="Forever:EU:PvE:Alliance",credentials="digest")
        value=dict(DEFAULT,revision=1)
        token=_review_token(value,context,"session","secret",1000)
        self.assertTrue(_verify_review(value,context,token,"session","secret",1600))
        for candidate,ctx,sid,stamp in (
            (dict(value,revision=2),context,"session",1000),
            (value,dict(context,guild="other"),"session",1000),
            (value,dict(context,credentials="new"),"session",1000),
            (value,context,"other-session",1000),
            (value,context,"session",999),
            (value,context,"session",1601),
        ):
            self.assertFalse(_verify_review(candidate,ctx,token,sid,"secret",stamp))
        self.assertFalse(_verify_review(value,context,token+"x","session","secret",1000))
        self.assertFalse(_verify_review(value,context,"invalid","session","secret",1000))

    def test_hypothetical_unlock_does_not_make_update_an_activation_path(self):
        with patch("auctionhouse.settings.RUNTIME_READY",True),self.assertRaises(Conflict):
            update(DEFAULT,submission(enabled="1",provider="none"))
        db=Mock()
        self.assertIsNone(active_config(db))
        db.execute.assert_not_called()

    def test_deployment_opt_in_requires_exact_value_and_does_not_change_default(self):
        import os
        import subprocess
        import sys
        for raw, expected in ((None, False), ("0", False), ("true", False), ("yes", False), ("1", True)):
            env = dict(os.environ)
            env.pop("GUILDWATCH_AH_BASE_READY", None)
            if raw is not None:
                env["GUILDWATCH_AH_BASE_READY"] = raw
            output = subprocess.check_output(
                [sys.executable, "-c", "from auctionhouse.settings import RUNTIME_READY, DEFAULT, OPTIONAL_RUNTIME_READY; print(RUNTIME_READY, DEFAULT['enabled'], OPTIONAL_RUNTIME_READY, DEFAULT['poll_minutes'])"],
                env=env, text=True,
            ).strip()
            self.assertEqual(output, f"{expected} False False 30")

    def test_old_receipt_and_optional_config_fail_closed_after_release(self):
        from auctionhouse.settings import receipt, _digest
        context = dict(guild="g", realm="Forever:EU:PvE:Alliance", credentials="digest")
        basis = dict(DEFAULT, revision=1, enabled=True)
        for value, saved, accepted in (
            (basis, _digest({"version": 1, "value": basis, "context": context}), False),
            (basis, receipt(basis, context), True),
            (dict(basis, news_enabled=True), None, False),
            (dict(basis, provider="openai", model="fixture", ai_key="fixture-key"), None, False),
        ):
            db = Mock()
            db.execute.return_value.fetchone.return_value = (saved or receipt(value, context),)
            with patch("auctionhouse.settings.RUNTIME_READY", True), \
                 patch("auctionhouse.settings.load", return_value=value), \
                 patch("auctionhouse.settings.activation_context", return_value=(context, None)):
                self.assertEqual(active_config(db) is not None, accepted)
