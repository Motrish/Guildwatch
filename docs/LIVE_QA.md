# Guildwatch Live QA

Refs #33–#48, #54, #61–#86, #102, #105–#109. This tool reports evidence per check; it does not close issues or grant release approval.

For the combined P0 isolated rehearsal and operator checklist, see [Phase 2 staging acceptance](P0_STAGING_ACCEPTANCE.md).

## Run on a reviewed checkout

Python 3.10+; default checks use only the standard library. Run on a trusted workstation or the operator's host, not as a web endpoint. Use your actual HTTPS origin (no path or credentials). The default is anonymous, sequential, bounded GET requests with verified TLS, no automatic external redirects, no POST, no OAuth flows, no production database access, no Discord API writes, no setup/recovery-token generation, and no server restart. GET is non-destructive at the protocol level, but application pages may renew a session, write cache/diagnostic data, or call Blizzard; deeper guild pages are opt-in. Server access logs still record requests. Do not use this as a scanner against other hosts.

    python scripts/live_qa.py --url https://YOUR-HOST

Private-guild negative tests (use the actual internal guild ID, not its name):

    python scripts/live_qa.py --url https://YOUR-HOST --guild-id YOUR_ID --expect-private

Authenticated read checks: sign in manually as a disposable test account. Copy only the session cookie value from the browser's developer tools into the hidden terminal prompt. Do not paste it into chat, commands, environment variables, reports or files. Use an interactive terminal on a trusted host; close the browser session afterwards. Repeat separately for member, raidlead, outsider and admin, with the expected role and guild visibility. The script does not authenticate or verify actual role assignment independently; it tests expected access. Use --expect-private only for a known private guild. An expired session fails the dashboard probe and skips further authenticated checks.

    python scripts/live_qa.py --url https://YOUR-HOST --role member --guild-id YOUR_ID --expect-private --guild-pages --character YOUR_OWN_TEST_CHARACTER

For ordinary single-guild page checks, omit --guild-id and use --guild-pages. The internal ID is still required for explicit private API and public ICS checks. Use --role admin with an administrator session; never relabel a member denial as a success.

Guild pages may refresh server-side caches or make upstream API calls. Only select them when that is acceptable. For the own-character wishlist use a verified owned character. Pages disabled by operator policy may return 403/404; review expected configuration rather than interpreting every HTTP failure as a defect. The optional public ICS check requires a known public/unlisted guild with feeds enabled; private token URLs are never accepted.

    python scripts/live_qa.py --url https://YOUR-HOST --guild-id YOUR_ID --public-ics

Optional initial-load browser checks: install Playwright in a virtual environment and Chromium on a workstation. At 375, 768 and 1280 pixels the tool checks page overflow and records blocked external/non-read requests. It blocks other navigation, WebSockets and service workers, uses ephemeral contexts, never clicks or submits, and bounds total requests. Browser mode can trigger normal cache fetches. It is not full user-interaction or real-device QA. Optional pages not explicitly selected are not crawled. Browser errors contain only exception type, not URLs or HTML.

    python -m pip install playwright
    python -m playwright install chromium
    python scripts/live_qa.py --url https://YOUR-HOST --role admin --browser --samples 3

Optional local checks (explicit opt-in; no live DB access):
- --compose-check: run from the actual deployment checkout with Docker access; only compose config --quiet, compose ps -q guildwatch a formatted docker inspect and docker exec id -u under the default configured user. No logs, environment dump, privileged exec, restart, build or deployment. Reports individual hardening flags and numeric effective UID.
- --service-check: inspect the deployment's PostgreSQL, web, dedicated worker and optional Discord containers, including stopped/restarting containers. Require PostgreSQL healthy with no published host ports; report only allowlisted process/health states, exit codes, restart counts and a database-port boolean. No environment, container IDs, raw logs or port addresses appear in the report. Use --expect-discord with this flag if the bot is required. An absent or intentionally stopped optional bot is SKIP; a restart loop fails. A running process is not proof of gateway readiness or successful background jobs. Combine with --compose-check for web hardening.
- --samples 1–5: small sequential latency smoke sample on up to five selected pages; when --guild-pages is enabled, prioritize guild overview, roster, recipes, calendar and dashboard. Measures elapsed HTTP time across allowed redirects excluding deliberate request pacing; no concurrency, cache flush or performance SLA assertion. Response size is reported for successful reads, and oversized responses fail explicitly at the unchanged 2 MiB limit.
- --expected-version 0.9.0-dev.1 and --commit YOUR_SHA: compare health version and record operator-supplied deployed SHA, not a cryptographic attestation.
- --allow-loopback-http: only explicit anonymous local CI/test use. No insecure TLS override.
- --check-http-redirect: opt-in only for an anonymous, operator-attested isolated HTTPS P0 run (see P0 runbook). After the HTTPS health/version check, one GET to port 80 on the same hostname checks for a redirect to the exact selected canonical HTTPS origin plus /login, with no Set-Cookie. No credentials, redirect following, response body reading, or raw Location reporting. A failed redirect stops further HTTP probes. A passing redirect does not establish trusted-proxy/backend network isolation.

Security-header checks expect Guildwatch's application policy, not arbitrary equivalent proxy policies. Duplicate singleton security headers, ambiguous HSTS (including duplicate or invalid max-age), contradictory Cache-Control fields, external or unsafe CSP fetch overrides, and duplicate session-cookie attributes are FAIL rather than evidence of acceptance. The application intentionally permits inline styles, not inline scripts. Compatible split Cache-Control fields are combined, and the canonical application headers still pass. Unexpected but independently valid policies require manual review; the tool never returns raw header or cookie values and does not change proxy or application configuration.

## Reports and exit codes

A new guildwatch-qa-UTC directory (or --output NEW_DIRECTORY) contains report.md and report.json. Existing paths are rejected. Restrictive file/directory permissions are applied on POSIX. Output includes UTC, selected profile, observed health version, optional operator-supplied SHA, issue IDs, PASS/FAIL/SKIP/MANUAL, HTTP statuses, bounded timings, counts and remaining operator tasks. No session cookies, API credentials, response bodies, raw URLs, character/guild IDs, private calendar tokens, raw headers, screenshots or raw exception messages are included. Review reports before sharing, especially platform/benchmark metadata. Exit 0 means no observed FAIL, not full acceptance; exit 1 means at least one failure; usage errors exit 2. SKIP/MANUAL remain unverified. A partial failure (e.g. unavailable browser) does not turn other tests into a release approval.

## Coverage and limits

| Issues | Automated evidence | Still needs operator/isolated acceptance |
|---|---|---|
| #33–#35, #37, #79 | health, anonymous/authenticated route status, private-guild denial | real setup, registration, recovery, membership/rank transitions, key revocation |
| #38–#40, #69–#74 | selected views, HTTP, static HTML/runtime asset and viewport checks | data accuracy, talent/spec/locale completeness, themes, hidden content with known fixture |
| #41–#44, #61–#66, #68 | account/calendar/series pages where applicable | real OAuth, Discord posts/roles/DMs, signup/plan/series writes and concurrency |
| #45–#46, #85 | security headers, invalid signed-asset URL, initial browser network and overflow | full interaction, real devices, security audit and controlled negative write tests |
| #54–#60, #67 | no automatic WCL credential use | #54 authenticated Forever probe; dependent development remains open |
| #47, #75–#80, #107 | health, retired API, optional Compose inspection, public ICS structure | isolated host upgrade, signed deployment/rollback, migrations, UID stability across changes; external data protection remains operator responsibility |
| #105–#106 | account/admin route status | export/delete and module toggles/worker effects on disposable fixtures |
| #82–#84, #86–#87, #102, #108–#109 | version and optional smoke latency | release artifact, branch protection, full performance, docs and operator approval |

For write-dependent flows use existing synthetic unit/browser CI regressions on a reviewed checkout and an isolated test instance per docs/UPGRADE_MATRIX.md. Never run destructive negative tests, account deletion, role changes, calendar writes, or signing against production as part of this tool. Follow the actual issue acceptance criteria; a successful read does not prove a feature's semantics or absence of vulnerabilities.
