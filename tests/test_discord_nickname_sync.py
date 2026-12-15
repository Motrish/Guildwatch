from database import execute_portable
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
import test_portal as fixture
from app import connect
from discord_nickname_sync import format_nick,desired,reconcile
SERVER="123456789012345678"
DID="223456789012345678"
class NicknameSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        now=int(time.time())
        with connect() as db:
            execute_portable(db, "INSERT INTO portal_config VALUES ('site_guild','g1')")
            execute_portable(db, "UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            execute_portable(db, "INSERT INTO users VALUES (2,'nickname-member','',0)")
            execute_portable(db, "INSERT INTO bnet_identity VALUES ('fixture-nickname-member',2)")
            execute_portable(db, "INSERT INTO discord_account_links VALUES ('fixture-nickname-member',?,'member',0)",(DID,))
            execute_portable(db, "INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',?,1)",(SERVER,))
            execute_portable(db, "INSERT INTO bnet_characters VALUES (2,'eu',42,'member','Member',?)",(now,))
            execute_portable(db, "INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,?,?,?)",(now,now,json.dumps([dict(id=42,slug="member",name="Member",rank=2,classToken="MAGE")])))
            execute_portable(db, "INSERT INTO character_claims VALUES ('g1','member',2,'Member')")
            execute_portable(db, "INSERT INTO bnet_claims VALUES ('g1','member',2,'eu',42)")
            execute_portable(db, "INSERT INTO bnet_main VALUES ('g1',2,'member')")
            execute_portable(db, "INSERT INTO discord_nickname_config VALUES ('g1',?,1,0)",(SERVER,))
        with self.c.session_transaction() as s:s["sid"]=fixture.fixture_session("nickname-member")
        self.c.get("/account")
    def test_opt_in_and_unicode(self):
        self.assertEqual(format_nick("e\u0301\u0000",2),"é · R2")
        self.assertLessEqual(len(format_nick("😀"*40,100).encode("utf-16-le"))//2,32)
        with self.c.session_transaction() as s:csrf=s["csrf"]
        def post(**kwargs):return self.c.post("/account/discord/nickname",data=dict(csrf=csrf,server_id=SERVER,**kwargs))
        self.assertEqual(post(enabled="1").status_code,400)
        self.assertEqual(post(enabled="1",consent="1",include_rank="1").status_code,303)
        with connect() as db:
            self.assertEqual(desired(db,"g1",2,DID,SERVER)[1],"Member · R2")
            execute_portable(db, "UPDATE bnet_rosters SET attempted=fetched+1")
            self.assertEqual(desired(db,"g1",2,DID,SERVER)[1],"")
            execute_portable(db, "UPDATE bnet_rosters SET attempted=fetched")
        self.assertEqual(post().status_code,303)
        with connect() as db:self.assertIsNone(desired(db,"g1",2,DID,SERVER))
    async def test_manual_override_pauses_and_unlink_cascades(self):
        with connect() as db:
            execute_portable(db, "INSERT INTO discord_nickname_preferences(guild_id,user_id,subject,server_id,enabled) VALUES ('g1',2,'fixture-nickname-member',?,1)",(SERVER,))
        me=SimpleNamespace(id=99,guild_permissions=SimpleNamespace(manage_nicknames=True),top_role=SimpleNamespace(position=10))
        member=SimpleNamespace(id=int(DID),bot=False,nick="old",guild_permissions=SimpleNamespace(administrator=False),top_role=SimpleNamespace(position=1),edit=AsyncMock())
        guild=SimpleNamespace(owner_id=88,fetch_member=AsyncMock(side_effect=lambda uid:me if uid==99 else member))
        bot=SimpleNamespace(user=SimpleNamespace(id=99),get_guild=lambda i:guild)
        await reconcile(bot,connect,"g1")
        member.edit.assert_awaited_once_with(nick="Member",reason="Guildwatch nickname opt-in")
        member.nick="My manual nickname"
        with connect() as db:execute_portable(db, "UPDATE discord_nickname_config SET cursor=0")
        await reconcile(bot,connect,"g1")
        self.assertEqual(member.edit.await_count,1)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT status FROM discord_nickname_preferences").fetchone()[0],"manual")
            execute_portable(db, "DELETE FROM discord_account_links WHERE subject='fixture-nickname-member'")
            self.assertEqual(execute_portable(db, "SELECT count(*) FROM discord_nickname_preferences").fetchone()[0],0)
