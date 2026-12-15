import unittest
import os
import sqlite3
from database import execute_portable
from discord_bot import raid_embed
from raid_main_context import attach_main_context
from unittest.mock import patch

class MainContextContract:
    def fixture(self, visible):
        db=self.db
        execute_portable(db,"CREATE TABLE guilds(id TEXT PRIMARY KEY, names INTEGER, statuses INTEGER, approved INTEGER)")
        execute_portable(db,"CREATE TABLE roster_visibility(guild_id TEXT PRIMARY KEY, visible INTEGER)")
        execute_portable(db,"CREATE TABLE disabled_modules(guild_id TEXT,module TEXT)")
        execute_portable(db,"INSERT INTO guilds VALUES ('g1',1,?,1)",(visible,))
        execute_portable(db,"INSERT INTO roster_visibility VALUES ('g1',1)")
        db.commit()
        return db

    def test_context_denied_without_visibility(self):
        db=self.fixture(0)
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[dict(name="Altfixture")])
        attach_main_context(db,"g1",[event])
        self.assertNotIn("mainContext",event["participants"][0])

    def test_guest_never_resolves_account_context(self):
        db=self.fixture(1)
        player=dict(name="Guestfixture",status=6,role="R",spec="mage_fire",guest=True)
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[player])
        answer=dict(player,user_id="guest-fixture",character_key="guestfixture")
        with patch("raid_main_context.raid_plan.signups",return_value=[answer]),patch("bnet_auth.character_overview") as overview,patch("discord_support.link_member") as member:
            attach_main_context(db,"g1",[event])
            overview.assert_not_called()
            member.assert_not_called()
        self.assertNotIn("mainContext",player)

    def test_verified_alt_only_uses_eligible_main(self):
        db=self.fixture(1)
        player=dict(name="Altfixture",status=6,role="R",spec="mage_fire")
        event=dict(id="web-test",source="web",participantsComplete=True,participants=[player])
        answer=dict(player,user_id=1,character_key="altfixture")
        chars=[dict(eligible=True,guild_id="g1",character_key="altfixture",name="Altfixture",is_main=False,classToken="MAGE"),
               dict(eligible=True,guild_id="g1",character_key="mainfixture",name="Mainfixture",is_main=True,classToken="PALADIN")]
        with patch("raid_main_context.raid_plan.signups",return_value=[answer]),patch("bnet_auth.character_overview",return_value=chars),patch("discord_support.link_member",return_value=True):
            attach_main_context(db,"g1",[event])
        self.assertEqual(player["mainContext"],dict(name="Mainfixture",classToken="PALADIN"))


class RaidMainContextTests(MainContextContract, unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"), "isolated PostgreSQL DSN required")
class NativeRaidMainContextTests(MainContextContract, unittest.TestCase):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        dsn=os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema="main_context_"+uuid.uuid4().hex
        admin=psycopg.connect(dsn,autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(lambda:admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))))
        self.db=psycopg.connect(make_conninfo(dsn,options="-c search_path="+schema))
        self.addCleanup(self.db.close)
