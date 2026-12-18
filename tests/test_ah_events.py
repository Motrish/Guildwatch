import unittest
from datetime import datetime,timezone,timedelta
from auctionhouse.events import checkpoint_plan,classify
from auctionhouse.news import extract_posts,digest,plain,hotfix_post
from auctionhouse.catalog import load_catalog
from auctionhouse.ai import market_report
from unittest.mock import patch

class EventTests(unittest.TestCase):
    def test_plan_actual_timestamp(self):
        dt=datetime(2026,1,1,tzinfo=timezone.utc)
        self.assertNotIn("effective_7d",checkpoint_plan(dt,dt+timedelta(days=2),False))
        p=checkpoint_plan(dt,dt+timedelta(days=2),True)
        self.assertEqual(p["announcement_before"],dt-timedelta(hours=1))
        self.assertEqual(p["effective_before"],dt+timedelta(hours=47))
        self.assertEqual(p["effective_7d"],dt+timedelta(days=9))
    def test_unknown_item_and_fake_evidence(self):
        data={"relevant":True,"event_type":"raid","items":[999999999],"evidence":"test"}
        self.assertIsNone(classify(data,"test",load_catalog()))
        data["items"]=[13444]
        with self.assertRaises(ValueError): classify(data,"different text",load_catalog())
    def test_effective_confirmation_needs_exact_evidence(self):
        data={"relevant":True,"event_type":"raid","items":[13444],"evidence":"Future change","effective_at":"2020-01-01T10:00:00Z","effective_confirmed":True}
        self.assertFalse(classify(data,"Future change",load_catalog())["confirmed"])
    def test_only_staff_and_revision(self):
        topic={"id":100,"title":"Test"}
        post={"id":1001,"topic_id":100,"post_number":1,"created_at":"2026-01-01T10:00:00Z","cooked":"<p>Text</p><script>do not retain</script>"}
        self.assertEqual(extract_posts(topic,[post]),[])
        post["staff"]=True
        a=extract_posts(topic,[post])[0]
        self.assertEqual(a["body"],"Text")
        post["cooked"]="<p>Edited</p>"
        self.assertNotEqual(a["revision"],extract_posts(topic,[post])[0]["revision"])
    def test_hotfix_returns_news_collection(self):
        html=b"<html><p>Here you will find a list of hotfixes.</p><h2>Hotfixes</h2><p>Raid update</p></html>"
        with patch("auctionhouse.news.request",return_value=(html,{})):
            result=hotfix_post()
        self.assertIsInstance(result,list)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["source_key"],"blizzard:24315281")
        self.assertIn("Raid update",result[0]["body"])
        self.assertEqual(result[0]["revision"],digest(result[0]["body"]))
        self.assertIsNotNone(result[0]["published_at"].tzinfo)
    def test_model_cannot_override_signal(self):
        with patch("auctionhouse.ai.ask",return_value={"summary":"Summary","items":[{"item_id":1,"advice":"buy","reason":"fake"},{"item_id":1,"advice":"normal","reason":"correct"},{"item_id":999,"advice":"normal","reason":"fake"}]}):
            out=market_report(None,[{"item_id":1,"signal":"normal"}],"item")
        self.assertEqual(out["items"],[{"item_id":1,"advice":"normal","reason":"correct"}])
