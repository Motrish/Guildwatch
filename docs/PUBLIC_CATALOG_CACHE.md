# Optional public catalog cache (#174)

The item tooltip route can read public item metadata from an optional Redis-compatible cache. The application defaults to direct database reads. For an isolated trial, set `GUILDWATCH_PUBLIC_CACHE=1`, `GUILDWATCH_CACHE_URL`, a deployment-specific `GUILDWATCH_CACHE_NAMESPACE` and an independent 64-character hexadecimal `GUILDWATCH_CACHE_SIGNING_KEY`. Use a private, authenticated Redis or Valkey instance with a configured memory limit and eviction policy. CI exercises Valkey GET, SET and TTL.

Cache keys include deployment, committed item catalog generation, locale and item ID. The two item catalog writers update the generation in the same transaction as the item data. The cache reads only public item metadata. Entries expire after five minutes, are limited to 4 KiB and carry a signature bound to their key. Missing, invalid and unavailable cache entries fall back to the database. Test coverage includes locale and deployment isolation, replay, rollback, invalidation and Redis outages.

## Isolated application measurement

The fixture used the actual tooltip endpoint with local PostgreSQL 16.2 and Redis 6.2. It ran 750 requests with Redis disabled and 750 with Redis enabled, alternating three measurement rounds after warmup.

| Tooltip metadata source | p50 (ms) | p95 (ms) |
|---|---:|---:|
| PostgreSQL | 1.104 | 2.475 |
| PostgreSQL and Redis | 1.251 | 3.297 |

The Redis hit rate was 99.9% and p95 was 33% higher. This did not meet the 20% p95 improvement required by #174. Keep the optional cache disabled in production.

The combined native regression uses PostgreSQL transactions and a real Valkey cache, verifies locale isolation and generation rollback/invalidation, and forces a real Redis connection refusal on an isolated loopback port. The database remains authoritative throughout. The prior measured latency decision is unchanged: cache disabled by default.
