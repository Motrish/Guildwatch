"""Worker behavior is tested with mocks; no external API or paid provider calls."""
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, MagicMock, patch

from auctionhouse.config import Settings
from auctionhouse.scheduler import Runtime, run_once, current, BudgetedBlizzard
from auctionhouse.blizzard import Blizzard
from auctionhouse import jobs
from auctionhouse.ai import ask
from auctionhouse.news import forum_posts, hotfix_post
from auctionhouse.http import TransportError, BlizzardBudgetDeferred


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

    def test_local_budget_deferral_never_calls_blizzard(self):
        expected=Runtime("g",1,self.s)
        client=BudgetedBlizzard(self.connect,expected,self.s)
        with patch("auctionhouse.scheduler.current"), \
             patch("auctionhouse.scheduler.reserve_blizzard",return_value=False), \
             patch.object(Blizzard,"get") as remote:
            with self.assertRaises(BlizzardBudgetDeferred):
                client.get("/data/wow/item/13444")
            remote.assert_not_called()

    def test_deferred_metadata_batch_keeps_only_completed_items(self):
        cfg=replace(self.s,blizzard_id="fixture-id",blizzard_secret="fixture-secret")
        for method, result in ((jobs.refresh_item_names,"Fixture"),
                               (jobs.refresh_item_visuals,(None,None))):
            with self.subTest(method=method.__name__):
                db=Mock()
                db.execute.return_value.fetchall.return_value=[]
                blizzard=Mock()
                call=blizzard.item_name if method is jobs.refresh_item_names else blizzard.item_visual
                call.side_effect=[result,BlizzardBudgetDeferred("Shared Blizzard API budget reached")]
                with patch("auctionhouse.jobs.connect") as connection:
                    connection.return_value.__enter__.return_value=db
                    with self.assertRaises(BlizzardBudgetDeferred):
                        method(cfg,blizzard,{13444:None,13443:None,13442:None})
                self.assertEqual(call.call_count,2)
                writes=[c for c in db.execute.call_args_list if "INSERT INTO" in c.args[0]]
                self.assertEqual(len(writes),1)
                self.assertEqual(writes[0].args[1][2],call.call_args_list[0].args[0])

    def test_visual_transport_error_never_negative_caches_or_fans_out(self):
        cfg=replace(self.s,blizzard_id="fixture-id",blizzard_secret="fixture-secret")
        for message in ("Unexpected item media response","Upstream HTTP 429",
                        "AH configuration changed or disabled"):
            with self.subTest(message=message):
                db=Mock()
                db.execute.return_value.fetchall.return_value=[]
                blizzard=Mock()
                blizzard.item_visual.side_effect=TransportError(message)
                with patch("auctionhouse.jobs.connect") as connection:
                    connection.return_value.__enter__.return_value=db
                    with self.assertRaises(TransportError):
                        jobs.refresh_item_visuals(cfg,blizzard,{13444:None,13443:None})
                blizzard.item_visual.assert_called_once()
                self.assertEqual(db.execute.call_count,1)

    def test_scheduler_records_quota_deferral_not_failure_or_success(self):
        expected=Runtime("g",1,replace(self.s,blizzard_id="fixture-id",blizzard_secret="fixture-secret"))
        with patch("auctionhouse.scheduler.runtime",return_value=expected):
            run_once(self.connect,self.runner)
            callback=next(c.args[2] for c in self.runner.call_args_list if c.args[1]=="ah-visuals")
            with patch("auctionhouse.jobs.refresh_item_visuals",side_effect=BlizzardBudgetDeferred("quota")), \
                 patch("auctionhouse.scheduler.ah_connect"), \
                 patch("auctionhouse.scheduler.record_task") as task:
                with self.assertRaises(BlizzardBudgetDeferred):
                    callback(Mock())
                self.assertEqual(task.call_count,1)
                self.assertEqual(task.call_args.args[2:],("item_visuals","deferred","BlizzardBudgetDeferred"))

    def test_worker_deferral_is_not_reported_as_success(self):
        from worker_service import run_job
        db=Mock()
        db.execute.return_value.fetchone.return_value=(1,)
        connection=MagicMock()
        connection.return_value.__enter__.return_value=db
        with patch("worker_service.claim",return_value="fixture"), \
             patch("worker_service.finish",return_value=True) as finish:
            self.assertFalse(run_job(connection,"ah-visuals",
                                     Mock(side_effect=BlizzardBudgetDeferred("quota")),900))
            finish.assert_called_once_with(db,"ah-visuals","fixture",False,900,deferred=True)
