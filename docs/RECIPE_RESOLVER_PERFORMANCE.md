# Phase 6: restrict recipe resolver input (#175)

The resolver previously loaded every item in the public game catalog for each
construction, even when no recipe referenced the item. Restrict its SQL query
to referenced product IDs. The recipe_game_product index already exists.
Duplicate references still resolve to one product; missing items continue to
use the recipe-name fallback. No private guild data is cached.

The synthetic regression fixture has 5,000 item rows and three recipes
(two reference one existing item and one references a missing item).
Expected materialized item rows: 5,000 before, 1 after. Both variants still
execute two SELECT statements. Output equivalence is checked in German and
English. This is a row-count test, not a measured latency claim.

Only versioned static asset responses are cacheable. HTML and OAuth retain
`private, no-store`. The item catalog lookup for loot now also limits itself
to the item IDs in the filtered loot history. PostgreSQL application tests
verify the same cache headers, recipe output and loot behavior.
