"""Revocation and feed projection share one database snapshot."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from hashlib import sha256
from unittest.mock import patch
import time

import test_portal as fixture
import rank_permissions as policy


class ICSConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture.PortalTest()
        self.fixture.setUp()
        self.fixture.seed_events()
        self.token="concurrent-feed-fixture"
        self.digest=sha256(self.token.encode()).hexdigest()
        with fixture.connect() as db:
            db.execute("INSERT INTO character_claims VALUES ('g1','testmage',1,'Testmage')")
            db.execute("INSERT INTO personal_feeds VALUES (?,?,?,?,?)",(self.digest,"g1",1,"Testmage",int(time.time())))
            db.execute("INSERT INTO account_calendars VALUES (?,1,'all',1)",(self.digest,))

    def race(self,path,table):
        # Pause after the token query, at the rank decision. A separate writer
        # attempts revocation while the feed owns its read snapshot. In rollback
        # journal mode the writer can commit only after the reader exits.
        entered=Event()
        release=Event()
        deleted=Event()
        original=policy.allows
        def gated(*args,**kwargs):
            if args[1]=="g1" and args[3]=="events_read":
                entered.set()
                if not release.wait(10):raise RuntimeError("reader gate timed out")
            return original(*args,**kwargs)
        def fetch():
            return fixture.app.test_client().get(path)
        def revoke():
            with fixture.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM "+table+" WHERE digest=?",(self.digest,))
                deleted.set()
        with patch("rank_permissions.allows",side_effect=gated):
            with ThreadPoolExecutor(max_workers=2) as pool:
                reader=pool.submit(fetch)
                try:
                    self.assertTrue(entered.wait(10),"feed did not reach authorization")
                    writer=pool.submit(revoke)
                    self.assertTrue(deleted.wait(10),"revocation did not reach write")
                finally:
                    release.set()
                response=reader.result(timeout=20)
                writer.result(timeout=20)
        self.assertEqual(response.status_code,200)
        self.assertIn("Test raid",response.text)
        self.assertEqual(fetch().status_code,404)

    def test_character_feed_revocation_during_read(self):
        self.race("/personal-calendar/"+self.token+".ics","personal_feeds")

    def test_account_feed_revocation_during_read(self):
        self.race("/my-calendar/"+self.token+".ics","account_calendars")
