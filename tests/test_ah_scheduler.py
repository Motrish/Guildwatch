"""Worker behavior is tested with mocks; no external API or paid provider calls."""
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch

from auctionhouse.config import Settings
from auctionhouse.scheduler import Runtime, run_once, current
from auctionhouse.ai import ask
from auctionhouse.news import forum_posts, hotfix_post
from auctionhouse.http import TransportError


class AHWorkerTests(unittest.TestCase):
    def setUp(self):
        self.connect=Mock(side_effect=AssertionError("unexpected connection"))
        self.runner=Mock()
        self.s=Settings(self.connect,"eu",2,111,"alliance")

    def test_locked_worker_does_not_touch_db_or_schedule(self):
        self.assertFalse(run_once(self.connect,self.runner))
        self.connect.assert_not_called()
        self.runner.assert_not_called()

    def test_only_enabled_jobs_are_registered(self):
        expected=Runtime("g",1,replace(self.s,news_enabled=True))
        with patch("auctionhouse.scheduler.runtime",return_value=expected):
            self.assertTrue(run_once(self.connect,self.runner))
        self.assertEqual([c.args[1] for c in self.runner.call_args_list],["ah-news","ah-checks"])
        self.assertEqual([c.args[-1] for c in self.runner.call_args_list],[900,60])

    def test_enabled_capture_uses_worker_lease(self):
        expected=Runtime("g",1,replace(self.s,blizzard_id="fixture-id",blizzard_secret="fixture-secret"))
        with patch("auctionhouse.scheduler.runtime",return_value=expected):
            run_once(self.connect,self.runner)
        self.assertEqual([c.args[1] for c in self.runner.call_args_list],["ah-capture","ah-localize","ah-visuals"])

    def test_configuration_change_stops_api_and_provider(self):
        expected=Runtime("g",1,self.s)
        changed=Runtime("g",2,self.s)
        with patch("auctionhouse.scheduler.runtime",return_value=changed),self.assertRaises(TransportError):
            current(self.connect,expected)
        guard=Mock(side_effect=TransportError("disabled"))
        cfg=replace(self.s,provider="openai",model="model",ai_key="fixture-key",activation_check=guard)
        with patch("auctionhouse.ai.spend") as budget,patch("auctionhouse.ai.json_request") as call:
            with self.assertRaises(TransportError):ask(cfg,"test",{})
            budget.assert_not_called()
            call.assert_not_called()
        for source in (forum_posts,hotfix_post):
            with patch("auctionhouse.news.json_request") as json_call,patch("auctionhouse.news.request") as raw_call:
                with self.assertRaises(TransportError):source(guard)
                json_call.assert_not_called()
                raw_call.assert_not_called()

    def test_lost_lease_blocks_callback_and_provider(self):
        expected=Runtime("g",1,replace(self.s,news_enabled=True))
        with patch("auctionhouse.scheduler.runtime",return_value=expected):
            run_once(self.connect,self.runner)
        callback=self.runner.call_args_list[0].args[2]
        lost=Mock(side_effect=RuntimeError("Worker lease lost"))
        with patch("auctionhouse.jobs.collect_news") as news, self.assertRaises(RuntimeError):
            callback(lost)
        news.assert_not_called()
        self.connect.assert_not_called()

    def test_no_new_jobs_after_stop_signal(self):
        stop=Event()
        stop.set()
        expected=Runtime("g",1,replace(self.s,news_enabled=True))
        with patch("auctionhouse.scheduler.runtime",return_value=expected):
            run_once(self.connect,self.runner,stop)
        self.runner.assert_not_called()
