# Warcraft Logs Forever — implementation and live acceptance

References: #54–#60; existing OAuth/control-center implementation #89 and numeric-quota validation #270.

## Status and safety

This first development slice is an **inactive candidate contract and read-model foundation**, not a runtime integration. An operator's authenticated OAuth, public report, identity and Barrow Deeps zone sample succeeded; the boss/fight/actor, guild page, metrics and live upload contracts are still unverified. The current WCL module switch, existing activation/release restrictions, and other modules remain unchanged. No new worker, DB migration, route, widget, external resource or production activation is included. Tests use fictional data. Never present fixture data as real raid progress.

Provider references:
- [Official Forever API guide](https://www.archon.gg/wow-forever/articles/help/api-documentation) — public client-credentials endpoint, quotas, live log caching. It recommends 5–10 minutes for recent fight-list data.
- [Official v2 Report](https://www.warcraftlogs.com/v2-api-docs/warcraft/report.doc.html), [ReportData](https://www.warcraftlogs.com/v2-api-docs/warcraft/reportdata.doc.html), [ReportFight](https://www.warcraftlogs.com/v2-api-docs/warcraft/reportfight.doc.html), [ReportActor](https://www.warcraftlogs.com/v2-api-docs/warcraft/reportactor.doc.html), [ReportPagination](https://www.warcraftlogs.com/v2-api-docs/warcraft/reportpagination.doc.html). Candidate fields are based on the published generic v2 schema; these references are **not** proof of their authenticated Forever availability.
- [Public Forever Onyxia zone 3001](https://forever.warcraftlogs.com/zone/rankings/3001/). The isolated operator allowlist additionally includes Barrow Deeps (3003), confirmed by the operator's authenticated public identity query on 28 December 2026, [test report](https://de.forever.warcraftlogs.com/reports/fGnk1ZvPqy9aVwTz), guild Rejected (834264), realm `normal`, region `EU`. This is a separate public test guild, not proof of the configured guild. Additional zones require independent verification; do not infer IDs. The runtime control-center Onyxia-only probe is unchanged until separately accepted.

## Isolated operator test (#54)

Use only a separate test checkout and dedicated test OAuth client on docker-test, no production credentials, mounts, DB, worker or configuration. The command uses the existing application's fixed public HTTPS client but never opens a DB or writes application state. It defaults to a dry run. Run in a repository Python environment with the existing requirements installed:

```bash
PYTHONPATH=. python3 scripts/wcl_live_acceptance.py
PYTHONPATH=. python3 scripts/wcl_live_acceptance.py --execute --metrics  # Onyxia (default)
PYTHONPATH=. python3 scripts/wcl_live_acceptance.py --execute --metrics --zone 3003  # Barrow Deeps
```

With `--execute`, confirm isolation with `LIVE-TEST`. Enter a 16-character **public** Forever guild report code matching the explicit expected zone; the independently verified WCL guild ID, realm slug and region from the guild's public page; and dedicated client ID/secret at the hidden terminal prompts. Never put secrets into command arguments, screenshots, issue comments, chat, shell history, or source. No private/unlisted or personal logs are accepted. A personal log does not establish a guild relationship.

The tool performs an isolated, exact expected-zone public probe using the existing quota-protected HTTPS client, candidate report/fight/actor detail, a bounded first page of the known guild/zone in the report's time window and, if requested and a completed kill exists, a single candidate damage/healing/rankings container-shape query. It reuses the client quota protection (90% threshold), blocks further calls after rate-limit errors, issues no writes and never outputs raw provider response, player names, report codes, credentials or tokens. The result is shareable evidence, not proof of all downstream functions. Exit 2 on an incomplete required sample or failure; examine fixed `error_code`, `error_stage` and, for contract validation failures, `error_field`. The latter contains static schema paths (e.g. `reportData.report.guild` for `guild_required`, `reportData.report.masterData` for an object-shape failure), not provider values, names or IDs. Missing dependencies are reported separately; use `python3 -m pip install -r requirements.txt` in the isolated venv. Do not retry repeatedly. A metric container being nonempty does not establish metric semantics, actor identity or ranking accuracy.

A complete *base sample* requires at least one explicitly completed boss attempt (kill or wipe), at least one completed attempt referencing a resolved player actor ID, no unresolved referenced actor IDs, and the sample report on the bounded first guild page. Empty participant arrays, unknown outcomes and an ongoing first pull alone are incomplete evidence, even when the API transport and live hint succeed. `sample_missing` lists fixed, non-sensitive reasons; failures after probe start retain the UTC timestamp and incomplete status. This gate is evidence quality only: it does not claim that every optional metric field is available or valid, nor does it validate live upload cadence.

For #54 record the UTC result, HTTP/GraphQL success and sanitized evidence, independently compare the actual public report to its displayed fights, realm, guild, participants and kill/wipe state. Repeat on a currently live public guild upload and then a completed upload to validate update behavior. A live state is not guaranteed from a historical report. Separate isolated GUI tests still required. CI alone cannot close #54; no production activation.

## Integration phases

| Phase | Current slice | Subsequent integration/acceptance |
|---|---|---|
| 1 — #54 | One-shot operator probe; existing OAuth client reused. | Authenticated schema and sample evidence; control-center diagnostics. |
| 2 — #55 | Exact report/guild/realm/region/zone scope, bounded page contract, actor IDs scoped to report. | PostgreSQL upserts with stable composite keys; bounded pagination/cursor and worker lease; verified guild selection; explicit confirmed actor mapping and audit; quota reset persistence across worker restarts; private/deleted report revocation. |
| 3 — #56 | Normalized boss attempts, report links and live hint model. | Raid & Loot report listing/detail/filter/pagination and live dashboard widget described below, DE/EN, ACL, browser and live regressions. |
| 4 — #57 | Bounded candidate metrics shape probe. | Verify actual damage/healing/ranking JSON, parse context (metric/spec/difficulty/timeframe), avoid zero for unknown and avoid incorrect actor linkage. No inferred DPS/HPS/parses. |
| 5 — #58 | Pure observed first/last-kill grouping by zone/encounter/difficulty. | Verified encounter catalog/phase context; deduplicate overlapping reports without inventing counts; progression view and ACL; unknown boss total remains unknown. |
| 6 — #59 | Pure non-mutating calendar suggestions from same verified guild, zone, UTC overlapping event and confirmed participant overlap. | Explicit raidlead confirmation/correction/unlink; audit and optimistic version checks; allow multiple reports per event, hidden/deleted event checks and DST regressions. Never auto-assign a suggestion. |
| 7 — #60 | Pure history from explicitly confirmed report-local actor mappings, spec and nullable metric placeholders. | Profile integration/pagination, permissions, revocation and validated metrics; no cross-character/name-only matching. |

## Phase 3 addition — live raid dashboard

Compact existing-style dashboard tile (optional/reorderable using the existing dashboard layout once implemented). Example only:

> Live-Raid · Onyxia · aktualisiert vor 2 Min.  
> Try 3 – Wipe bei 12,5 % Boss-HP  
> Try 2 – Wipe bei 31,2 % Boss-HP  
> Try 1 – Wipe · Boss-HP unbekannt  
> Warcraft Logs: Live-Report öffnen

- A public guild-uploaded raid report must match the configured, verified WCL guild, region, realm and allowed Forever raid zone. Personal reports, unlisted/private reports and unverified zones must not be surfaced.
- Distinguish `live` (recent actual in-progress fight), `recent` (recent upload but no proven ongoing fight), `stale` (last successful refresh older than ten minutes) and `inactive` (no report event in the past 30 minutes). Recent does not prove a live raid. Stale must never be shown as live. On privacy revocation/403/404 or disabled module, suppress the tile immediately; do not show stale data in those cases. An ordinary transient failure can show a clearly marked stale snapshot only while authorized.
- Proposed worker interval: 5 min for live/recent reports, 15 min for idle discovery; UI reads local cache and can refresh more frequently without WCL calls. These are initial conservative defaults, not user-approved fixed settings. Preserve quota gate, honor reset/backoff, pause lower-priority backfill under budget pressure, enforce one lease per guild/report and bounded parallelism. No API calls per dashboard render. Never run queries when the integration is off.
- Show a maximum of three latest completed boss attempts, ordered by true end time. Use provider `kill` only when `inProgress` is explicitly false; null and in-progress are never counted as wipes. The percent label is the actual `bossPercentage` (remaining HP), not `fightPercentage`, not an inferred estimate; missing value displays unknown. Link only to canonical Forever report URLs constructed from validated codes. Multiple simultaneously active reports must stay distinct; do not merge on report title.
- Verify DE/EN, mobile desktop, accessibility, module and raid-view permissions, invalid/empty report data, inactive/temporary stale transitions, logout/cache segregation, privacy changes, simultaneous raids, quota exhaustion, repeated paginated imports, worker restart and actual live report updates.

## Technical gate

Run fixture tests with `PYTHONPATH=. python -m unittest discover -s tests -p 'test_warcraft_logs_*.py' -v`. Keep unrelated modules unchanged. Full native PostgreSQL, Chromium, security and Compose CI must pass before any merge under the existing protected main ruleset, followed by exact-merge push CI. No issue closure or activation based purely on candidate/fixture work.
