from database import execute_portable
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
import test_portal as fixture
from app import app, connect
from discord_rank_sync import parse_mapping, desired, reconcile, safe_role

SERVER="123456789012345678"
DID="223456789012345678"
ROLE="323456789012345678"
OTHER="423456789012345678"

class RankSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.now=int(time.time())
        with connect() as db:
            execute_portable(db, "INSERT INTO portal_config VALUES ('site_guild','g1')")
            execute_portable(db, "UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            execute_portable(db, "INSERT INTO users VALUES (2,'rank-member','',0)")
            execute_portable(db, "INSERT INTO bnet_identity VALUES ('rank-subject',2)")
            execute_portable(db, "INSERT INTO discord_account_links VALUES ('rank-subject',?,'member',0)",(DID,))
            execute_portable(db, "INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',?,1)",(SERVER,))
            execute_portable(db, "INSERT INTO bnet_characters VALUES (2,'eu',42,'member','Member',?)",(self.now,))
            execute_portable(db, "INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,?,?,?)",(self.now,self.now,json.dumps([dict(id=42,slug="member",rank=2)])))
            execute_portable(db, "INSERT INTO discord_rank_sync(guild_id,server_id,enabled,mapping) VALUES ('g1',?,1,?)",(SERVER,json.dumps({"2":ROLE,"3":OTHER})))
    def test_mapping_and_fresh_departure(self):
        self.assertEqual(parse_mapping("2: "+ROLE),{"2":ROLE})
        for bad in ("2: nope","-1: "+ROLE,"2:"+ROLE+"\n02:"+OTHER):
            with self.assertRaises(ValueError):parse_mapping(bad)
        with connect() as db:
            self.assertEqual(desired(db,"g1",2,DID,self.now),{int(ROLE)})
            execute_portable(db, "UPDATE bnet_rosters SET attempted=fetched+1")
            self.assertIsNone(desired(db,"g1",2,DID,self.now))
            execute_portable(db, "UPDATE bnet_rosters SET attempted=fetched,payload=?",(json.dumps([dict(id=77,slug="other",rank=2)]),))
            self.assertEqual(desired(db,"g1",2,DID,self.now),set())
            execute_portable(db, "UPDATE bnet_characters SET verified=0")
            self.assertIsNone(desired(db,"g1",2,DID,self.now))
    def test_admin_route(self):
        fixture.PortalTest.login(self)
        self.c.get("/admin")
        with self.c.session_transaction() as s:csrf=s["csrf"]
        self.assertEqual(self.c.post("/admin/discord/ranks",data=dict(csrf=csrf,server_id=SERVER,mapping="bad")).status_code,400)
        self.assertEqual(self.c.post("/admin/discord/ranks",data=dict(csrf=csrf,server_id=SERVER,mapping="2:"+ROLE,enabled="1")).status_code,303)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT dry_run FROM discord_rank_sync").fetchone()[0],1)
            execute_portable(db, "UPDATE users SET admin=0 WHERE id=1")
        self.assertEqual(self.c.post("/admin/discord/ranks",data=dict(csrf=csrf,server_id=SERVER,mapping="2:"+ROLE)).status_code,403)
    async def test_dry_run_apply_and_unrelated_role(self):
        def role(rid,position=1,value=0,administrator=False):
            return SimpleNamespace(id=int(rid),position=position,managed=False,permissions=SimpleNamespace(value=value,administrator=administrator))
        everyone=role(SERVER,0)
        desired_role=role(ROLE)
        old_role=role(OTHER)
        unrelated=role("523456789012345678")
        top=role("623456789012345678",10,8)
        me=SimpleNamespace(id=99,top_role=top,guild_permissions=SimpleNamespace(manage_roles=True))
        member=SimpleNamespace(id=int(DID),bot=False,roles=[everyone,old_role,unrelated],top_role=old_role,add_roles=AsyncMock(),remove_roles=AsyncMock())
        guild=SimpleNamespace(id=int(SERVER),owner_id=88,fetch_roles=AsyncMock(return_value=[everyone,desired_role,old_role,unrelated,top]),fetch_member=AsyncMock(side_effect=lambda uid: me if uid==99 else member))
        bot=SimpleNamespace(user=SimpleNamespace(id=99),get_guild=lambda i:guild)
        self.assertFalse(safe_role(top,guild,me))
        await reconcile(bot,connect,"g1")
        member.add_roles.assert_not_awaited()
        member.remove_roles.assert_not_awaited()
        with connect() as db:execute_portable(db, "UPDATE discord_rank_sync SET dry_run=0,cursor=0")
        await reconcile(bot,connect,"g1")
        member.add_roles.assert_awaited_once_with(desired_role,reason="Guildwatch managed rank role",atomic=True)
        member.remove_roles.assert_awaited_once_with(old_role,reason="Guildwatch managed rank role",atomic=True)
        with connect() as db:
            execute_portable(db, "UPDATE discord_rank_sync SET cursor=0")
            execute_portable(db, "UPDATE bnet_rosters SET attempted=fetched+1")
        await reconcile(bot,connect,"g1")
        self.assertEqual(member.remove_roles.await_count,1)
