from database import execute_portable
import datetime as dt
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
import discord
import test_portal as fixture
from app import connect
from discord_dm_reminders import candidates, reserve, run
SERVER="123456789012345678"
DID="223456789012345678"
class PersonalReminderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.now=int(time.time())
        start=dt.datetime.fromtimestamp(self.now+600,ZoneInfo("Europe/Berlin")).replace(tzinfo=None).isoformat()
        with connect() as db:
            execute_portable(db, "INSERT INTO portal_config VALUES ('site_guild','g1')")
            execute_portable(db, "INSERT INTO users VALUES (2,'reminder-member','',0)")
            execute_portable(db, "INSERT INTO bnet_identity VALUES ('fixture-reminder-member',2)")
            execute_portable(db, "INSERT INTO discord_account_links VALUES ('fixture-reminder-member',?,'member',0)",(DID,))
            execute_portable(db, "INSERT INTO discord_config(guild_id,server_id,enabled) VALUES ('g1',?,1)",(SERVER,))
            key=execute_portable(db, "INSERT INTO guild_keys(guild_id,digest,kind,label,created) VALUES ('g1','reminder-viewer','viewer','member',0) RETURNING id").fetchone()[0]
            execute_portable(db, "INSERT INTO members VALUES ('g1',2,?)",(key,))
            execute_portable(db, "INSERT INTO discord_dm_config VALUES ('g1',?,1)",(SERVER,))
            execute_portable(db, "INSERT INTO event_signups VALUES ('g1','web-reminder',2,'member','Member','T',6,'')")
            execute_portable(db, "INSERT INTO snapshots VALUES ('Forever','Guild A',?,?)",(self.now,json.dumps(dict(events=[dict(id="web-reminder",source="web",revision=1,title="Raid",startTime=start)]))))
        with self.c.session_transaction() as s:s["sid"]=fixture.fixture_session("reminder-member")
        self.c.get("/account")
    def enable(self):
        with connect() as db:execute_portable(db, "INSERT INTO discord_dm_preferences VALUES ('g1',2,'fixture-reminder-member',?,1,30)",(SERVER,))
    def test_opt_in_and_visibility(self):
        with connect() as db:self.assertEqual(candidates(db,"g1",self.now),[])
        with self.c.session_transaction() as s:csrf=s["csrf"]
        def post(**kwargs):return self.c.post("/account/discord/reminders",data=dict(csrf=csrf,server_id=SERVER,**kwargs))
        self.assertEqual(post(enabled="1",minutes="0").status_code,400)
        self.assertEqual(post(enabled="1",minutes="30").status_code,303)
        with connect() as db:
            self.assertEqual(len(candidates(db,"g1",self.now)),1)
            execute_portable(db, "INSERT INTO hidden_events VALUES ('g1','web-reminder')")
            self.assertEqual(candidates(db,"g1",self.now),[])
            execute_portable(db, "DELETE FROM hidden_events")
            execute_portable(db, "UPDATE event_signups SET status=2")
            self.assertEqual(candidates(db,"g1",self.now),[])
            execute_portable(db, "UPDATE event_signups SET status=6")
            execute_portable(db, "INSERT INTO disabled_modules VALUES ('g1','signups')")
            self.assertEqual(candidates(db,"g1",self.now),[])
    async def test_send_once_and_no_public_fallback(self):
        self.enable()
        member=SimpleNamespace(id=int(DID),bot=False,send=AsyncMock())
        guild=SimpleNamespace(fetch_member=AsyncMock(return_value=member))
        bot=SimpleNamespace(get_guild=lambda i:guild)
        await run(bot,connect,"https://guildwatch.example")
        await run(bot,connect,"https://guildwatch.example")
        member.send.assert_awaited_once()
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT status FROM discord_dm_jobs").fetchone()[0],"sent")
            execute_portable(db, "DELETE FROM discord_dm_jobs")
        member.send.side_effect=discord.Forbidden(SimpleNamespace(status=403,reason="Forbidden"),"closed DM")
        await run(bot,connect,"https://guildwatch.example")
        await run(bot,connect,"https://guildwatch.example")
        self.assertEqual(member.send.await_count,2)
        with connect() as db:
            self.assertEqual(execute_portable(db, "SELECT status FROM discord_dm_jobs").fetchone()[0],"forbidden")
            execute_portable(db, "DELETE FROM discord_account_links WHERE subject='fixture-reminder-member'")
            self.assertEqual(execute_portable(db, "SELECT count(*) FROM discord_dm_preferences").fetchone()[0],0)
            self.assertEqual(execute_portable(db, "SELECT count(*) FROM discord_dm_jobs").fetchone()[0],0)
    async def test_recheck_cancelled_after_member_lookup(self):
        self.enable()
        member=SimpleNamespace(id=int(DID),bot=False,send=AsyncMock())
        async def lookup(uid):
            with connect() as db:execute_portable(db, "UPDATE event_signups SET status=2")
            return member
        await run(SimpleNamespace(get_guild=lambda i:SimpleNamespace(fetch_member=lookup)),connect,"https://guildwatch.example")
        member.send.assert_not_awaited()
        with connect() as db:self.assertEqual(execute_portable(db, "SELECT status FROM discord_dm_jobs").fetchone()[0],"cancelled")
    async def test_crash_reservation_no_duplicate(self):
        self.enable()
        with connect() as db:j=candidates(db,"g1",self.now)[0]
        with connect() as db:self.assertTrue(reserve(db,j,self.now))
        with connect() as db:self.assertIsNone(reserve(db,j,self.now))
        bot=SimpleNamespace(get_guild=AsyncMock())
        await run(bot,connect,"https://guildwatch.example")
        bot.get_guild.assert_not_called()
