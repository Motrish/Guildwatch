# Optional public catalog cache (phase 5, #174)

This draft provides a cache-aside primitive only for public item metadata
(id, localized name, icon and quality). It is not connected to application
routes or enabled by the production Docker image. Optional redis-py dependency
is separate. CI uses Valkey 8.1.13 to exercise real GET/SET/TTL.

Keys include deployment namespace, committed catalog generation, locale and
item ID. No generation means bypass. TTL is bounded, entries are bounded to
4 KiB, signatures authenticate the exact key and payload, and Redis failures
fall back to the authoritative database. There is no negative caching and no
session, guild, signup or permission API. Metrics expose counts, not keys.
A separate signing key is required; do not reuse authentication secrets.

Before integration: version catalog writes transactionally, obtain generation
and metadata from consistent committed state, verify cross-guild/role behavior
of all callers (public cache only), configure a private authenticated cache
with bounded maxmemory/eviction and no published port, and compare p95/hit
rate with cache disabled. Require the #174 improvement criterion before
enabling. Production remains disabled. No private guild views added.

Dependencies: #171, #173, #175. No production service or data changes.
Client reference: https://pypi.org/project/redis/8.2.0/
Test service: https://valkey.io/download/releases/v8-1-13/
