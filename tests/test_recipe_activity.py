import time
import unittest
from recipe_activity import additions, catalog_mapping, load_catalog, snapshot_ids, record_snapshot, guild_changes
from pg_fixture import isolated_backend

def raw(ids, name="Engineering", character="fixture"):
    return {"character":{"name":character},"primaries":[{"profession":{"id":202,"name":name},
                           "tiers":[{"known_recipes":[{"id":i,"name":str(i)} for i in ids]}]}],
            "secondaries":[]}

class RecipeActivityTests(unittest.TestCase):
    def test_catalog_only_verified_nontrainer(self):
        entries = load_catalog()
        self.assertIn(22797, entries)
        self.assertTrue(all(entry["source_kind"] != "trainer" for entry in entries.values()))
        self.assertEqual(entries[22797]["item_id"],18291)
        matching=(12321,22797,18168,"engineering")
        self.assertEqual(catalog_mapping([matching],entries)[(202,12321)]["item_id"],18291)
        self.assertEqual(catalog_mapping([(12321,22797,18168,"alchemy")],entries),{})
        self.assertEqual(catalog_mapping([(12321,22797,18291,"engineering")],entries),{})
        self.assertEqual(catalog_mapping([matching,(992,22797,18168,"engineering")],entries),{})
        self.assertEqual(catalog_mapping([matching,(12321,123,18168,"engineering")],entries),{})
        self.assertEqual(catalog_mapping([(22797,22797,18168,"engineering")],entries),{})

    def test_catalog_coverage_and_no_product_enchants(self):
        from collections import Counter
        entries = load_catalog()
        self.assertEqual(Counter(e["source_kind"] for e in entries.values()),
                         {"raid_drop":24,"reputation":108,"quest":10,"dungeon_drop":17,"world_drop":5})
        tiers = [e for e in entries.values() if e["source_kind"] == "reputation" and not e["source"].startswith("Merchant\u0027s Favor")]
        self.assertEqual(Counter(e["profession"] for e in tiers),
                         {"blacksmithing":20,"leatherworking":36,"tailoring":16})
        merchants = [e for e in entries.values() if e["source"].startswith("Merchant\u0027s Favor")]
        self.assertEqual(len(merchants),36)
        self.assertTrue(all(275 <= e["skill"] <= 300 for e in merchants))
        self.assertEqual((entries[1250800]["recipe_id"],entries[1250800]["item_id"]),(54558,250387))
        self.assertEqual((entries[1328948]["recipe_id"],entries[1328948]["item_id"],entries[1328948]["product_id"]),(59890,289560,None))
        self.assertNotIn(1266925,entries)
        self.assertNotIn(1213626,entries)
        enchant = entries[1219577]
        self.assertEqual((enchant["recipe_id"],enchant["item_id"],enchant["product_id"]),(51801,274391,None))
        row=(51801,1219577,0,"enchanting")
        self.assertEqual(catalog_mapping([row],entries)[(333,51801)],enchant)
        self.assertEqual(catalog_mapping([(51801,1219577,274391,"enchanting")],entries),{})
        self.assertEqual(catalog_mapping([row,(51801,1219577,274391,"enchanting")],entries),{})
        self.assertEqual(entries[1292945]["recipe_id"],58332)
        self.assertEqual(entries[17635]["recipe_id"],9978)
        self.assertEqual(entries[1263073]["item_id"],273113)
        self.assertEqual(entries[20034]["recipe_id"],11394)
        self.assertNotIn(16729,entries)  # source in Forever not proven
        self.assertEqual(sum(e["name"].startswith("Blueprint:") for e in entries.values()),13)

    def test_snapshot_strict_numeric_ids_and_locale(self):
        self.assertEqual(snapshot_ids(raw([10,20])),snapshot_ids(raw([10,20],"Ingenieurskunst")))
        self.assertEqual(snapshot_ids(raw([10,20])),{202:{10,20}})
        self.assertEqual(snapshot_ids(raw([True,20])),{})
        self.assertEqual(snapshot_ids({"primaries":[{"profession":{"id":202},"tiers":[{}]}]}),{})
        self.assertEqual(snapshot_ids({"primaries":[{"profession":{"id":202},"recipes":[10,20]}]}),{})
        self.assertEqual(snapshot_ids(raw([])),{})
        for ambiguous in ({"id":10,"recipe":{"id":20}}, {"id":10,"recipe":"invalid"},
                          {"id":True,"recipe":{"id":1}}):
            payload=raw([10])
            payload["primaries"][0]["tiers"][0]["known_recipes"]=[ambiguous]
            self.assertEqual(snapshot_ids(payload),{})
        self.assertEqual(additions(None,{1,2}),set())
        self.assertEqual(additions({1,2},{2,3}),set())
        self.assertEqual(additions({1,2},{1,2,3}),{3})

    def test_postgres_baseline_changes_partial_stale_and_roster(self):
        with isolated_backend() as backend:
            now=int(time.time())
            with backend.connect() as db:
                db.execute("INSERT INTO recipe_game_catalog VALUES (%s,%s,%s,%s,%s,%s)",
                           (12321,22797,18168,"engineering","Disk","Disk"))
                missing=raw([10])
                missing.pop("character")
                record_snapshot(db,"eu","fixture",now-70,missing)
                record_snapshot(db,"eu","fixture",now-65,raw([10],character="outsider"))
                record_snapshot(db,"eu","fixture",now+60,raw([10]))
                self.assertEqual(db.execute("SELECT count(*) FROM recipe_activity_baseline").fetchone()[0],0)
                record_snapshot(db,"eu","fixture",now-60,raw([10]))
                self.assertEqual(db.execute("SELECT count(*) FROM recipe_activity_events").fetchone()[0],0)
                record_snapshot(db,"eu","fixture",now-50,raw([12321]))  # missing previous ID
                record_snapshot(db,"eu","fixture",now-55,raw([10,12321])) # stale
                self.assertEqual(db.execute("SELECT count(*) FROM recipe_activity_events").fetchone()[0],0)
                record_snapshot(db,"eu","fixture",now-40,raw([10,12321,999])) # one confirmed, one unknown
                record_snapshot(db,"eu","fixture",now-30,raw([10,12321,999],"Ingenieurskunst"))
                record_snapshot(db,"eu","outsider",now-60,raw([10],character="outsider"))
                record_snapshot(db,"eu","outsider",now-20,raw([10,12321],character="outsider"))
                rows=db.execute("SELECT slug,recipe_id,fetched FROM recipe_activity_events ORDER BY slug").fetchall()
                self.assertEqual(rows,[("fixture",12321,now-40),("outsider",12321,now-20)])
                # A roster query must never surface a character outside the authorized roster.
                from unittest.mock import patch
                with patch("armory_v2.identity",side_effect=lambda realm,name:("eu",name.lower())):
                    values=guild_changes(db,"Forever:eu:PvE:Alliance",[{"name":"Fixture","classToken":"WARRIOR"}])
                self.assertEqual([(v["character"],v["itemId"],v["recipeId"]) for v in values],
                                  [("Fixture",18291,12321)])

if __name__ == "__main__":
    unittest.main()
