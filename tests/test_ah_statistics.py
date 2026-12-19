import unittest
from auctionhouse.statistics import Offer,normalize,summarize,aggregate,fingerprint,signal,quantile
from auctionhouse.catalog import load_catalog

class StatisticsTests(unittest.TestCase):
    def test_accidental_cheap_offer_does_not_change_market(self):
        offers=[Offer(1,1,2,1000,"commodity"),Offer(1,2,30,98000,"commodity"),
                Offer(1,3,50,100000,"commodity"),Offer(1,4,40,102000,"commodity")]
        r=summarize(offers)
        self.assertEqual(r["minimum"],1000)
        self.assertEqual(r["market"],100000)
        self.assertEqual(r["cheap_units"],2)
        self.assertEqual(r["units"],122)
        self.assertEqual(r["depth20"],88300)
        self.assertEqual(signal({**r,"samples":20,"reference":100000}),"normal")
    def test_real_market_drop(self):
        r=summarize([Offer(1,1,300,70000,"commodity"),Offer(1,2,30,100000,"commodity")])
        self.assertEqual(r["market"],70000)
        self.assertEqual(signal({**r,"samples":20,"reference":100000}),"buy")
    def test_empty_and_thin_market(self):
        self.assertIsNone(summarize([])["market"])
        r=summarize([Offer(1,1,2,42,"auction")])
        self.assertIsNone(r["depth20"])
        self.assertEqual(signal({**r,"samples":30,"reference":100000}),"insufficient")
    def test_normalization(self):
        regular={"auctions":[{"id":1,"item":{"id":10},"buyout":201,"quantity":2},{"id":2,"item":{"id":10},"bid":30,"quantity":1},
                             {"id":5,"item":{"id":15},"buyout":10,"quantity":1}]}
        commodities={"auctions":[{"id":5,"item":{"id":10},"unit_price":300,"quantity":4}]}
        offers=normalize(regular,commodities,{10})
        self.assertEqual([o.unit_price for o in offers],[101,300])
        self.assertEqual(fingerprint(offers),fingerprint(offers[::-1]))
        self.assertEqual(aggregate(offers,{10,11})[11]["units"],0)
    def test_invalid_payload(self):
        with self.assertRaises(ValueError): normalize({},{"auctions":[]},{1})
        r={"id":1,"item":{"id":1},"unit_price":12,"quantity":1}
        with self.assertRaises(ValueError): normalize({"auctions":[]},{"auctions":[r,r]},{1})
    def test_weighted_quantile_no_expansion(self):
        self.assertEqual(quantile([(10,10**9),(20,1)],.5),10)
    def test_catalog(self):
        c=load_catalog()
        self.assertGreaterEqual(len(c),60)
        self.assertEqual(c[13512]["category"],"Flasks")
        self.assertIn(250937,c)
        self.assertTrue(all(i["id"] in c for e in c.values() for i in e.get("ingredients",[])))
