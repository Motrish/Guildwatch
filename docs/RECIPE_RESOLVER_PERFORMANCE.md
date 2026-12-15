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
English. PR #187 added repeated timing and serialized materialization measurements.

Only versioned static asset responses are cacheable. HTML and OAuth retain
`private, no-store`. The item catalog lookup for loot now also limits itself
to the item IDs in the filtered loot history. PostgreSQL application tests
verify the same cache headers, recipe output and loot behavior.

## Verified resolver measurement (15 December 2026)

PR #187, [PR CI #706](https://github.com/Motrish/Guildwatch/actions/runs/49499408767), 20 alternating warmed samples per variant:

| Metric | Full catalog | Filtered catalog |
|---|---:|---:|
| p50 (ms) | 5.167 | 1.222 |
| p95 (ms) | 6.002 | 1.458 |
| Materialized JSON bytes | 211801 | 159 |
| SELECTs | 2 | 2 |

Push CI #705 independently measured p95 4.483 vs 0.883 ms. The byte counts are serialized fixture rows, not PostgreSQL wire traffic. The resolver now reads both queries in one REPEATABLE READ transaction; a native test interleaves a committed catalog update. Both CI runs passed 285 tests without skips.

## Browser/HTTP measurement

The PostgreSQL Chromium fixture reports `web_performance` for overview, roster and recipes. Five new browser contexts per route measure cold browser caches (not a cold database); four subsequent navigations per context measure warm browser caches. It reports p50/p95 TTFB, response and load time, HTML and total resource transfer bytes, CSS/JS encoded bytes and resource counts. HTML must remain no-store and no external HTTP assets may be loaded. Results describe the isolated loopback fixture, not the intended production host. No latency threshold is enforced on shared CI runners. Run `python tests/postgres_application.py --browser` with a dedicated test DSN and Chromium installed.
