import unittest
from discord_bot import raid_embed
from raid_main_context import attach_main_context
from unittest.mock import patch, MagicMock

class RaidMainContextTests(unittest.TestCase):
    def test_context_denied_without_visibility(self):
        db=MagicMock()
        db.execute.return_value.fetchone.return_value=(1,0,1)
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[dict(name="Altfixture")])
        attach_main_context(db,"g1",[event])
        self.assertNotIn("mainContext",event["participants"][0])

    def test_guest_never_resolves_account_context(self):
        db=MagicMock()
        db.execute.return_value.fetchone.side_effect=[(1,1,1),None]
        player=dict(name="Guestfixture",status=6,role="R",spec="mage_fire",guest=True)
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[player])
        answer=dict(player,user_id="guest-fixture",character_key="guestfixture")
        with patch("raid_main_context.raid_plan.signups",return_value=[answer]),patch("bnet_auth.character_overview") as overview,patch("discord_support.link_member") as member:
            attach_main_context(db,"g1",[event])
            overview.assert_not_called()
            member.assert_not_called()
        self.assertNotIn("mainContext",player)

    def test_verified_alt_only_uses_eligible_main(self):
        db=MagicMock()
        db.execute.return_value.fetchone.side_effect=[(1,1,1),None]
        player=dict(name="Altfixture",status=6,role="R",spec="mage_fire")
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[player])
        answer=dict(player,user_id=1,character_key="altfixture")
        chars=[dict(eligible=True,guild_id="g1",character_key="altfixture",name="Altfixture",is_main=False,classToken="MAGE"),
               dict(eligible=True,guild_id="g1",character_key="mainfixture",name="Mainfixture",is_main=True,classToken="PALADIN")]
        with patch("raid_main_context.raid_plan.signups",return_value=[answer]),patch("bnet_auth.character_overview",return_value=chars),patch("discord_support.link_member",return_value=True):
            attach_main_context(db,"g1",[event])
        self.assertEqual(player["mainContext"],dict(name="Mainfixture",classToken="PALADIN"))
