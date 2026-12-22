import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock,patch
from raid_board_updates import Wakeups,decode,MAX_PENDING,FALLBACK_SECONDS


class BoardWakeupTests(unittest.IsolatedAsyncioTestCase):
    async def test_coalesce_and_bounded_pending(self):
        self.assertEqual(FALLBACK_SECONDS,60)
        wakeups=Wakeups()
        self.assertIsNone(decode('{"note":"private"}'))
        self.assertIsNone(decode('["guild",123]'))
        self.assertEqual(decode('["guild","event"]'),("guild","event"))
        for _ in range(10):
            wakeups.add(("guild","event"))
        wakeups.add(("guild","other"))
        wakeups.add(("second","event"))
        with patch("raid_board_updates.DEBOUNCE",0):
            self.assertEqual(await wakeups.batch(),{"guild":{"event","other"},"second":{"event"}})
            for i in range(MAX_PENDING+10):
                wakeups.add(("guild",str(i)))
            self.assertEqual(len((await wakeups.batch())["guild"]),MAX_PENDING)
            self.assertFalse(wakeups.ready.is_set())

    async def test_targeted_board_checks_configuration_and_serializes(self):
        from discord_bot import GuildsyncBot
        wakeups=Wakeups()
        wakeups.add(("g1","web-1"))
        wakeups.add(("disabled","web-2"))
        config={"guild_id":"g1","approved":True,"enabled":True}
        inactive={"guild_id":"disabled","approved":True,"enabled":False}
        bot=SimpleNamespace(board_wakeups=wakeups,board_lock=asyncio.Lock(),
            wait_until_ready=AsyncMock(),is_closed=Mock(side_effect=[False,True]),
            sync_board=AsyncMock())
        # The production lock also wraps the periodic board writer.
        with patch("raid_board_updates.DEBOUNCE",0),patch("discord_bot.current_config",side_effect=lambda gid:config if gid=="g1" else inactive),patch("discord_bot.events",return_value=[{"id":"web-1"},{"id":"web-3"}]):
            async with bot.board_lock:
                task=asyncio.create_task(GuildsyncBot.run_board_updates(bot))
                for _ in range(4):await asyncio.sleep(0)
                bot.sync_board.assert_not_awaited()
            await asyncio.wait_for(task,2)
        bot.sync_board.assert_awaited_once_with(config,[{"id":"web-1"},{"id":"web-3"}],event_ids={"web-1"})

    async def test_transient_error_does_not_repeat_immediately(self):
        from discord_bot import GuildsyncBot
        wakeups=Wakeups();wakeups.add(("g1","event"))
        config={"guild_id":"g1","approved":True,"enabled":True}
        bot=SimpleNamespace(board_wakeups=wakeups,board_lock=asyncio.Lock(),
            wait_until_ready=AsyncMock(),is_closed=Mock(side_effect=[False,True]),
            sync_board=AsyncMock(side_effect=RuntimeError("simulated transient error")))
        with patch("raid_board_updates.DEBOUNCE",0),patch("discord_bot.current_config",return_value=config),patch("discord_bot.events",return_value=[{"id":"event"}]):
            await asyncio.wait_for(GuildsyncBot.run_board_updates(bot),2)
        self.assertEqual(bot.sync_board.await_count,1)
        self.assertFalse(wakeups.ready.is_set())
