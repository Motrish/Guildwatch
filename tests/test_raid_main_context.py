import unittest
from discord_bot import raid_embed
from raid_main_context import attach_main_context
from unittest.mock import patch, MagicMock

class RaidMainContextTests(unittest.TestCase):
    def test_discord_alt_label_without_main_name(self):
        event=dict(id="web-test",title="Raid",startTime="2099-12-11T20:00:00",
                   participantsComplete=True,participants=[dict(name="Altfixture",status=6,role="H",spec="priest_holy",classToken="PRIEST",mainContext=dict(name="PrivateMainFixture",classToken="MAGE"))])
        config=dict(timezone="Europe/Berlin",participant_names=1)
        result=raid_embed(event,config,{})
        text=" ".join(field.value for field in result.fields)
        self.assertIn("Altfixture",text)
        self.assertIn("(Alt)",text)
        self.assertNotIn("PrivateMainFixture",text)
        config["participant_names"]=0
        self.assertNotIn("Altfixture"," ".join(field.value for field in raid_embed(event,config,{}).fields))
    def test_context_denied_without_visibility(self):
        db=MagicMock()
        db.execute.return_value.fetchone.return_value=(1,0,1)
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[dict(name="Altfixture")])
        attach_main_context(db,"g1",[event])
        self.assertNotIn("mainContext",event["participants"][0])
