import unittest
from auctionhouse.catalog import load_catalog
from auctionhouse.crafting import quotes, comparison, recipe_signature
from auctionhouse.statistics import Offer
from auctionhouse.news import news_delta


class CraftingTests(unittest.TestCase):
    def setUp(self):
        self.catalog=load_catalog()

    def test_forever_recipe_and_depth(self):
        recipe=self.catalog[13444]["recipes"][0]
        self.assertEqual(recipe["ingredients"],[{"id":13463,"quantity":3},{"id":13467,"quantity":2},{"id":8925,"quantity":1}])
        offers=[Offer(13463,1,1,100,"commodity"),Offer(13463,2,20,500,"commodity"),
                Offer(13467,3,2,700,"commodity"),Offer(8925,4,1,99,"auction")]
        variants=quotes(offers,self.catalog)[13444]
        self.assertEqual(variants[0]["batch_cost"],2599)
        self.assertEqual(comparison(self.catalog[13444],variants,5000)["craft_saving"],2401)
        self.assertEqual(comparison(self.catalog[13444],variants,2000)["craft_saving"],-599)
        self.assertEqual(comparison(self.catalog[13444],variants,None)["craft_saving"],None)
        incomplete=quotes(offers[:-1],self.catalog)[13444]
        self.assertEqual(incomplete[0]["materials"][-1]["missing_units"],1)
        self.assertIsNone(comparison(self.catalog[13444],incomplete,5000)["craft_cost"])
        self.assertEqual(comparison(self.catalog[13444])["craft_status"],"pending")

    def test_alternatives_and_output_round_up(self):
        variants=quotes([Offer(7076,1,1,600,"commodity"),Offer(12808,2,1,100,"commodity")],self.catalog)[7080]
        self.assertEqual(len(variants),2)
        self.assertEqual(comparison(self.catalog[7080],variants,700)["craft_cost"],100)
        synthetic={1:{"recipes":[{"spell_id":1,"yield":3,"ingredients":[{"id":2,"quantity":1}]}]}}
        self.assertEqual(quotes([Offer(2,1,1,100,"auction")],synthetic)[1][0]["unit_cost"],34)
        self.assertNotEqual(recipe_signature(synthetic[1]),recipe_signature(self.catalog[13444]))

    def test_complete_recipe_references(self):
        self.assertEqual(sum(bool(x.get("recipes")) for x in self.catalog.values()),47)
        self.assertEqual(sum(len(x.get("recipes",[])) for x in self.catalog.values()),49)
        self.assertTrue(all(i["id"] in self.catalog for x in self.catalog.values() for r in x.get("recipes",[]) for i in r["ingredients"]))


class NewsDeltaTests(unittest.TestCase):
    def post(self,key,body,rev="1",topic="other"):
        return dict(source_key=key,revision=rev,topic=topic,body=body)

    def test_revision_and_cross_source_repeat(self):
        line="Major Mana Potion now restores 200 additional mana."
        hotfix=self.post("hotfix",line,topic="hotfix")
        repeated=self.post("forum","•  MAJOR Mana Potion now restores 200 additional mana")
        novel,rels=news_delta(repeated,[hotfix])
        self.assertEqual(novel,"")
        self.assertEqual(rels[0]["kind"],"repeat")
        added="Major Mana Potion now restores 300 additional mana."
        novel,rels=news_delta(self.post("hotfix",line+"\n"+added,rev="2",topic="hotfix"),[hotfix,repeated])
        self.assertEqual(novel,added)
        self.assertTrue(any(r["kind"]=="revision" for r in rels))
        # Same-topic replies are related without suppressing new statements.
        novel,rels=news_delta(self.post("reply",added,topic="hotfix"),[hotfix])
        self.assertEqual(novel,added)
        self.assertEqual(rels[0]["kind"],"topic")
        self.assertEqual(news_delta(self.post("not-related","A separate raid change."),[hotfix])[1],[])

    def test_small_changed_statement_is_not_suppressed(self):
        old=self.post("old","Mana restored: 200")
        self.assertEqual(news_delta(self.post("old","Mana restored: 300",rev="2"),[old])[0],"Mana restored: 300")
