from database import execute_portable
import json
import re
import time
import unittest
import test_portal as fixture
from app import connect,app

class WishlistTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        fixture.PortalTest.login(self)
        now=int(time.time())
        with connect() as db:
            execute_portable(db, "INSERT INTO portal_config VALUES ('site_guild','g1')")
            execute_portable(db, "UPDATE guilds SET realm='Forever:EU:PvE:Alliance' WHERE id='g1'")
            execute_portable(db, "INSERT INTO bnet_rosters VALUES ('g1','guild-a',1,?,?,?)",(now,now,json.dumps([dict(id=42,slug="main",name="Main",classToken="MAGE",rank=2)])))
            execute_portable(db, "INSERT INTO bnet_characters VALUES (1,'eu',42,'main','Main',?)",(now,))
            execute_portable(db, "INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            execute_portable(db, "INSERT INTO bnet_claims VALUES ('g1','main',1,'eu',42)")
            execute_portable(db, "INSERT INTO item_catalog VALUES (2840,'Kupferbarren','Copper Bar','inv_ingot_02',1)")
        self.path="/guild/wishlist/Main"
        page=self.c.get(self.path+"?spec=mage_fire&q=2840")
        self.assertEqual(page.status_code,200)
        self.assertIn("Kupferbarren",page.text)
        self.csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
    def test_isolation_validation_and_module(self):
        form=dict(csrf=self.csrf,action="save",spec="mage_fire",item_id="2840",slot="OTHER",priority="1",status="wanted",source="Manual guide",note="<script>alert(1)</script>")
        self.assertEqual(self.c.post(self.path,data=dict(form,item_id="999999")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=dict(form,spec="paladin_holy")).status_code,400)
        self.assertEqual(self.c.post(self.path,data=form).status_code,303)
        self.assertNotIn("<script>alert(1)</script>",self.c.get(self.path+"?spec=mage_fire").text)
        self.assertNotIn("Manual guide",self.c.get(self.path+"?spec=mage_frost").text)
        self.assertEqual(app.test_client().get(self.path).status_code,404)
        with connect() as db:
            execute_portable(db, "INSERT INTO disabled_modules VALUES ('g1','wishlist')")
        self.assertEqual(self.c.post(self.path,data=form).status_code,404)
        with connect() as db:self.assertEqual(execute_portable(db, "SELECT count(*) FROM character_wishlist").fetchone()[0],1)
