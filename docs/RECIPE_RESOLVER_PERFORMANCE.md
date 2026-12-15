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

## Application fixture measurement

The production login page was exercised with Flask's SQLite test client on
15 December 2026. Each row represents 100 requests plus the page's same-origin
JavaScript and CSS, using a fresh asset cache or reusing its immutable assets.
Bytes are uncompressed bodies. The timings are in-process and exclude a
reverse proxy, TLS and browser rendering.

| Login workload | p50 before → after (ms) | p95 before → after (ms) | Bytes before → after | SQL SELECTs before → after |
|---|---:|---:|---:|---:|
| Fresh assets | 12.465 → 5.314 | 14.638 → 6.354 | 90,257 → 80,463 | 9 → 2 |
| Repeat visit | 12.939 → 3.145 | 16.632 → 4.562 | 90,257 → 4,866 | 9 → 2 |

Only versioned static asset responses are cacheable. HTML and OAuth retain
`private, no-store`. The item catalog lookup for loot now also limits itself
to the item IDs in the filtered loot history. PostgreSQL application tests
verify the same cache headers, recipe output and loot behavior.
