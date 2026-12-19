# AuctionHouse integration (#229) — phase 1 foundation

Source: [AuctionHouseRaidWatch v0.1.9, pinned commit 524be02](https://github.com/Motrish/AuctionHouseRaidWatch/commit/524be02a23b326676a13067eb6e2c4c5344f5692).
The copied domain code/catalogs were verified against the source commit's blob SHAs. Recipe data attribution: [Data by Umbral Market](https://umbralmarket.com/forever/developers); Forever icons: Wowhead. No new item IDs, prices or recipes invented.

## Phase 1
- Market statistics, crafting estimates, catalog, bounded API transport, Bluepost reconciliation, event checkpoints, validated AI reports and job bodies ported into `auctionhouse/`.
- Shared connection factory; pay attention to dict row scope. All tables and indexes namespaced `ah_*` in the current Guildwatch database schema, with independent version tracking and atomic initialization. This permits isolation of test schemas and avoids a migration-number collision with #224.
- No second database, service, public route, standalone app/scheduler, or API credential loading. The startup runs only trusted additive DDL. It does not activate the module or make network requests.
- Upstream deterministic regression tests and dedicated native PostgreSQL tests cover storage isolation, deduplication, recipe quotes and atomic AI call accounting.

## Follow-up gates before enabling
1. Guildwatch settings/authorization and exact validated market resolution; reuse Blizzard credentials; provider-specific secret configuration and module disable gates.
2. Leased, bounded concurrent job scheduling without blocking existing tasks; no external calls while disabled. Preserve all existing security locks.
3. Native AH Dashboard and existing functionality (remove only the four top stat counters); five widgets, local assets, language integration, stale/no-data UI, native system diagnostics.
4. Optional non-destructive, idempotent history import (not backup/DR). Integration/browser/security/live tests, branch protection, CI and explicit operator approval.

No production activation or migration of existing RaidWatch history is part of phase 1.

## Phase 2 configuration/diagnostic staging
A new platform-admin Auktionshaus settings section stores revision-protected, server-side settings and masked API keys; the current realm maps only to the source project's documented EU PvE Alliance market (111, ruleset 2). Other markets fail closed until verified. The native system diagnostics include configuration presence, snapshots, source timestamp, Blueposts/events, and today's usage. All activation requests still return HTTP 409; no live provider call, worker or new market route is enabled. Provider switches do not reuse another provider's key. The remaining activation, scheduling, market UI and user widgets are still gated.

## Phase 3 worker staging
The existing external Guildwatch worker can start a separate AH scheduling thread, not another Compose service. It uses the same durable job lease implementation, connection pool and stop event; locked deployments start no AH thread and make no AH network requests. Explicit activation remains blocked at both the HTTP configuration boundary and runtime guard. Tests can mock readiness only in isolation. Provider calls and each upstream HTTP request revalidate current configuration before starting; already in-flight network calls cannot be cancelled by module shutdown. AH Blizzard data calls reserve the existing eight-per-minute background Armory budget (three together for an indivisible index/market fetch). UTC daily AI budget remains atomic. The AH job projection in existing diagnostics contains no lease tokens or raw exceptions. Real API probes, live verification of supported market, UI and further full scheduling/lease-expiry acceptance remain open.
