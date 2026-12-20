# Central isolated P0 staging acceptance (Phase 2)

Scope: #102, #85, #179, #35, #37, #105, #106, #79. No production deployment, data deletion, release, signing, or activation. This runbook is a test plan, not a live attestation.

## Verified baseline (20 December 2026)

- main [eaffe974](https://github.com/Motrish/Guildwatch/commit/eaffe974fc9ed763f55f13b29d93e3fdda8b2141), [push CI #1282](https://github.com/Motrish/Guildwatch/actions/runs/50551621725): all five required jobs completed successfully, including isolated PostgreSQL, Chromium, fresh Compose and upgrade steps. No open PRs at review time.
- [Ruleset 29755502](https://github.com/Motrish/Guildwatch/rules/29755502): active, main/default branch, no bypass actors, current user never bypasses, PR/merge method, resolved conversations, strict updates, five GitHub Actions checks (integration 15368), deletion and non-fast-forward protection. Negative PR #243 already closed unmerged; no new deliberately failing PR required. Classical branch protection GET still returns 403 to this integration. Historical alert inventory is not attested by green jobs.
- Reviewed relevant routes in portal.py, rank activation and permission modules, existing native PostgreSQL tests (including rank/ICS/session/Discord/rollback/legacy grants), and QA documentation. Existing tests explicitly exercise both HTTP 409 mutation gates; GUI locks remain unchanged. No production application changes in this QA-tool patch. The QA CSP parser previously overwrote repeated directives and could pass an unsafe first directive followed by a safe duplicate; reject duplicates/ambiguous policy headers rather than produce a false pass.

## Isolation checklist before any requests

1. Use a separate disposable VM/LXC with its own Docker daemon and a fresh checkout pinned to the reviewed SHA. Do not mount production disks, volumes, app connection files, credentials, or database dumps. Use independent network/host and DNS, distinct HTTPS origin and reverse proxy, firewall web container access to the trusted proxy, no database published port. Do not use shared proxy credentials or production OAuth callbacks.
2. Follow [INSTALLATION](INSTALLATION.md) and [CONFIGURATION](CONFIGURATION.md), set the staged canonical origin and proxy/trusted-host settings, bind web only to the appropriate trusted interface. Choose a distinct Compose project and verify local Docker context and fresh volumes before startup. Do not use production git auto-update, updater/signing or any production secrets. Use PostgreSQL only. No integrated Backup/DR.
3. Dedicated Battle.net test application, test guild, disposable characters/accounts; dedicated Discord test app/server with minimum permissions. Use separate synthetic raid/calendar/member data. Start with all optional modules disabled, no AH worker/AI, no external cache, no Warcraft Logs calls. Record actual deployment SHA from trusted host git rev-parse HEAD; health version is not a SHA attestation. Never share credentials or private identifiers.
4. Verify the isolated private guild is configured and approved; identify the real internal guild ID locally. Accounts: anonymous, outsider, ordinary member, raidlead, officer, guild owner and platform administrator (separate identities). The read tool supports anonymous, outsider, member, raidlead and admin; admin is a platform administrator, not simply owner. Owner/officer must be checked manually. No role activation, no enablement of gated trackers/AH, no test changes on production.

## Common bounded read pass

From reviewed checkout on a trusted terminal, run one profile at a time (replace uppercase placeholders locally):

    python scripts/live_qa.py --url https://STAGING-HOST --p0-staging --confirm-isolated --expect-private --guild-id TEST_ID --commit FULL_DEPLOYED_SHA --expected-version VERSION --role anonymous --output qa-p0-anonymous

Repeat with member, outsider, raidlead, admin and unique output directories. For authenticated runs use only the disposable session prompted via hidden terminal. The operator attests isolation; the tool cannot independently verify it. Failed health or version mismatch stops further HTTP probes. Canonical and legacy owner-only routes and private guild negatives are individually probed; select --expect-loot-disabled only when the actual staging module is disabled. Read pass does not prove actual role mapping, data content, revocation, stateful effects or activation readiness. Optional --compose-check and --service-check only from isolated deployment checkout. Inspect all FAIL, SKIP and MANUAL; never treat skip as acceptance. See [LIVE_QA](LIVE_QA.md).

## Stateful evidence matrix (only on isolated instance)

| Issue | Rehearsal and expected observation | Outstanding dependency |
|---|---|---|
| #102 | Owner reads classical main branch protection and all applicable rules, required checks and bypass inventory; compare with recorded negative PR and active ruleset. No config edits. | Owner UI/CLI permitted read, export redacted summary. |
| #85 | Owner inventories open CodeQL, Dependabot and secret-scanning alerts (including disabled/unavailable features), classify all high/critical findings, record decisions; inspect HTTPS/headers/proxy, secret redaction, OAuth state and expiry, controlled negative CSRF/direct access. | Owner alert inventory and actual host/credentials. |
| #35 | Start outsider, attempt private read and Main selection; join test guild, actual successful manual refresh, permitted access; leave, scheduled refresh, confirm automatic grant removal, stale/failed refresh cannot grant or overwrite valid data. | Test guild and actual character transitions. |
| #37 | Compare member, raidlead, officer, guild owner and platform admin; actual rank change and refresh; verify allowed/denied UI, direct HTTP/API, private calendar/Discord and audit; distinguish manual delegation from Blizzard grants. | Test accounts/rank change and Discord server. |
| #179 | Confirm owner-only preview; assert both unconditional mutation HTTP 409s using valid owner/CSRF/revision and both GUI controls locked. Compare revision/permissions before/after. Rehearse outage/recovery using existing isolated native regression harness, never remove runtime gates or initiate production migration. | Real roster/recovery evidence and separate explicit operator decision. |
| #105 | Create disposable account/raid note, inventory data, export own data and deny another account; unlink OAuth/Discord, revoke personal ICS, delete only disposable data using documented workflow; verify residuals and retention, Discord copies separately. | Test account and operator retention policy including any externally held archives. |
| #106 | On disposable fixtures only, compare each permitted non-gated module enabled/disabled via UI and direct read/write, worker queue, cached data and Discord actions; verify stored data preserved, no new work when disabled; already in-flight requests distinguished. Never enable AH/trackers/rank matrix or optional cache. | Actual staged worker/bot and controlled fixture. |
| #79 | Create disposable invitation and independent Battle.net grant, exercise valid/invalid/cross-guild key, revoke and verify key-only access denied while independent grant remains. Separate calendar credentials and owner/claim paths. | Test users, actual membership and explicit decision before any legacy path removal. |

For each case record UTC, trusted deployed SHA, environment label (not host/IP), test role alias, expected vs actual, status/boolean, and PASS/FAIL/SKIP/MANUAL, plus sanitized evidence reference. For failures reproduce on synthetic fixtures, add a regression and fix by PR; do not extend privileges or loosen gates. Do not include cookies, key digests, raw token URLs, account names, OAuth secrets or raw response payloads in tickets. Operator verifies reports before sharing. All eight issues stay open until their own actual criteria are fulfilled.

## Exit gates

No production rollout, automatic release or activation follows these tests. Retain the rank HTTP/GUI gates, tracker locks, AH RUNTIME_READY=False and default disabled, production release gate, optional cache disabled. No backup/restore feature restoration. Merge QA-tool work only after all branch and PR checks, current main and review resolution; verify actual main push CI afterwards. Document evidence and real blockers without claiming fixture results as live acceptance.
