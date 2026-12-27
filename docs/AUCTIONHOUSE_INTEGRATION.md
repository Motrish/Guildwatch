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

## Phase 4 native UI and packaging
- Native portal pages /ah, /ah/items, /ah/items/<id>, /ah/news, /ah/events/<id>, and market-scoped cached history JSON. Uses the existing verified-session + approved site-guild membership policy in one read snapshot (public/unlisted guild visibility alone is not sufficient). No AH traffic occurs on reads. Module switch, stored activation and immutable readiness lock all apply.
- Five personal reorderable/hideable widgets, with independent projections for visible widgets; news-specific widgets/routes require the news switch. Existing dashboard layout preference IDs/order are preserved. No standalone top four count tiles on the AH Dashboard. Real price history is loaded from authenticated same-origin JSON; gaps and empty points are not invented. Native local icon proxy and CSP; no third-party executable scripts.
- Item analysis uses a CSRF-protected POST and transactionally revalidated member access, per-account rate limit and deduplicated snapshot/provider job queue. The worker independently enforces the daily paid-provider cap. Stale reports marked historical; stale snapshots suppress actionable signals.
- CI #1163 passed PostgreSQL and Chromium, but Compose build failed because .dockerignore excluded auctionhouse/. Explicitly allow the module source, pinned JSON and SQL migration files (not whole unrestricted build context).
- Test-only readiness patches exercise member/anonymous/revoked scenarios, cross-market history and event access, CSRF, deduplication, stale data and responsive 390/1280/1920 layouts. Production readiness remains false.

## Phase 5 optional import / worker lease fences
An explicit operator CLI, not an HTTP endpoint, imports the pinned standalone PostgreSQL schema. It requires the AH module disabled and a supported approved site guild. Mount a source DSN file with a dedicated read-only source role; inspect a read-only inventory first:
```sh
python -m auctionhouse.history_import --source-dsn-file /run/secrets/raidwatch_readonly_dsn
python -m auctionhouse.history_import --source-dsn-file /run/secrets/raidwatch_readonly_dsn --apply
```
Run in an isolated rehearsal or during an operator-approved maintenance window, with the destination set by the existing Guildwatch database configuration. The apply transaction remaps snapshot/event IDs, matches immutable natural keys, rejects ambiguous or divergent existing history, and imports only supported-market snapshots/prices/recipes, analyses, official Blueposts/revisions, predictions and completed or pending historical checkpoints. It never imports pending item requests, tasks, quotas, configuration, or credentials; never deletes or overwrites rows. No data migration has been run against live history. Dry-run is an inventory rather than a full conflict rehearsal; validate on a disposable restore before apply. Very large imports are maintenance operations.
AH worker checks durable token ownership before each upstream request and after return; no new paid calls after observed lease loss (a request already accepted by a vendor cannot be recalled). The daily cap still includes attempted calls. Closed networks and missing real credentials prevent live API acceptance in development. All activation gates remain unchanged.

## Native parity / acceptance
Item history also marks linked market-event announcement times; event detail includes current cached auction and crafting quotes with explicit freshness. Native item analysis acknowledges queue submission. Browser and server tests additionally cover activated-in-fixture approved membership, revoked viewer access, module switch, event/analysis ID remapping; no fixture patch alters production readiness. CI #1167 passed the PostgreSQL suite and security checks; browser/Compose acceptance requires the final reviewed head.
Repository rule audit (read-only): active BranchProtect ruleset targets main, empty bypass list, PR required, deletion/force-push blocked, strict up-to-date status checks and conversation resolution required. All five named checks exist. Only test is source-pinned to GitHub Actions; codeql, dependency-audit, guildwatch-merge-gate and secret-scan are set to Any source. That differs from docs/MERGE_POLICY.md; no merge or rule modification as part of this feature until the discrepancy is resolved and verified.

CI #1167 exposed a real mobile overflow in the native AH table at 390 px (document scroll width 707 px). The AH-only table wrapper now owns horizontal scrolling with a strict panel-width bound; page-level horizontal overflow remains forbidden, and the browser regression verifies containment. The browser fixture also seeds the pinned catalog's icon transport cache with synthetic test images instead of relying on external assets.

## Isolated live acceptance preparation (#229)
PR #230 was merged only after the five GitHub Actions source pins were verified, with successful push CI #1172. The earlier rule audit above records the historical discrepancy, not the current configuration.

The [isolated live acceptance runbook](AUCTIONHOUSE_LIVE_ACCEPTANCE.md) and opt-in `python -m scripts.ah_live_acceptance` prepare dedicated operator tests without a database, production deployment, or activation. Source-time validation and bounded AI requests are staged for review; real provider credentials, market identity evidence, isolated staging acceptance, and explicit release approval remain outstanding.

## Controlled basis release (#229)

The previous sections record historical locked phases. See [basis release and isolated target acceptance](AUCTIONHOUSE_BASIS_RELEASE.md) for the current two-stage gate. The default remains locked unless the operator explicitly sets `GUILDWATCH_AH_BASE_READY=1` on both web and worker. Even then a separate admin review/confirmation with a new version-2 receipt is required. Old receipts cannot activate a deployment; AI and news runtime remain hard-disabled. New installations default to a 30-minute capture interval; existing saved values are unchanged. No production activation is implied by merging the release code.


## Compact market overview

Both native AH dashboard and item overview expose the same compact, sortable
market table. All existing dashboard panels, item details, charts, signals,
news, widgets and administration remain available. Category chips use the
existing supported categories and item-ID-backed subsets for herbs, stones
and elementals; no empty invented categories or unverified catalog entries
are added. The search remains server-side and supports item IDs and both names.

The sparkline contains verified market-price medians in seven rolling 24-hour
buckets ending at the last snapshot; missing buckets are disconnected. The
percentage uses the oldest/newest available daily medians, not an assumed
full-week return. This is separate from the existing reference/market signal.
A single market- and catalog-scoped PostgreSQL aggregation supplies the table;
widgets and history API retain their existing queries. Listing counts and
available units are distinct; bars are normalized to the largest observed
listing count in the catalog. Unknown data are not displayed as zero.
Quality colors use known cached metadata only, otherwise neutral. Recipe
variants expand inline, show snapshot-based cost and missing quantities;
full item detail remains linked. Gross difference and its share of market
price are hypothetical, exclude fees, and are hidden if stale or incomplete.

Responsive tables scroll inside the panel, with keyboard-accessible row
expansion/sort and native GET-based filters. No vendor calls, extra schema,
settings, permissions or activation changes.
