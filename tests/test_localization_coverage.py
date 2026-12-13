"""Catalog checks for static backend messages and explicit Discord language."""
import ast
from pathlib import Path
import unittest
from localization import UI_EN

class LocalizationCoverageTests(unittest.TestCase):
    def test_static_backend_keys(self):
        for path in ("portal.py","bnet_portal.py","discord_oauth.py","raid_signup.py","raid_plan.py","raid_series.py","security.py","dashboard_layout.py","discord_dm_reminders.py","discord_nickname_sync.py","discord_rank_sync.py","discord_bot.py"):
            tree=ast.parse(Path(path).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name):continue
                idx=1 if node.func.id=="abort" else 0
                if node.func.id not in {"abort","flash","back","translate_ui"} or len(node.args)<=idx:continue
                value=node.args[idx]
                if not isinstance(value,ast.Constant) or not isinstance(value.value,str):continue
                self.assertIn(value.value,UI_EN,(path,node.lineno,value.value))
    def test_discord_recipe_language(self):
        from discord_bot import answer,signup_message
        self.assertIn("No matching recipe",answer([],language="en"))
        self.assertIn("Kein passendes Rezept",answer([],language="de"))
        self.assertIn("Cached data",answer([dict(name="Test",profession="Alchemy",crafters=[dict(name="Crafter")])],language="en"))
        self.assertIn("Tentative",signup_message("8","en"))
