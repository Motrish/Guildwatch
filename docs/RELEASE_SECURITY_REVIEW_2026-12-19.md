# Release security review – Phase 1 (19 December 2026)

Refs #85, #102, #41, #45, #105, #106, #179, #229. Reviewed baseline
`8ce136b5118281a2a272c28e8d7e484d8cfc1c96` (main CI #1267, 472 tests, five jobs).
Scope: repository-side source and configuration review, not a penetration test against a real
installation. No production credentials, deployment, paid requests, or activation.

## Findings and changes

- Authenticated Discord API transport used default urllib redirect handling and unbounded
  json.load. A redirect could forward authentication headers to an unintended origin;
  excessive responses could exhaust worker memory. Reject all redirects, cap the response
  at 2 MiB, validate the JSON container, and handle empty HTTP 204 revocation responses.
- Public item/recipe catalog, tooltip and Discord image retrieval also followed redirects
  despite fixed provider endpoints. Use a no-redirect opener in these paths, retaining
  existing response caps and fallbacks. No new external hosts or credential forwarding.
- Dependabot generated incompatible CodeQL init and analyze versions separately; both
  now use the same pinned revision. Group future CodeQL updates and psycopg/pool updates.
  Consolidate all six pending exact bot updates; retain pinned action commits and CI rules.

## Review inventory and evidence

85 production Python, shell, YAML and Dockerfile files inventoried and scanned for
network, subprocess, dynamic evaluation and unsafe deserialization patterns; 36 HTML and
JavaScript files scanned for direct unsafe DOM/HTML sinks. Manual targeted review of
session/CSRF/origin, OAuth configuration and callback, privilege and rank resolver,
PostgreSQL transactions and migration, privacy export/deletion, HTTP/Discord/ICS/asset
boundaries, AH settings/worker blocks, public catalog/tooltip paths, CI/signing/updater,
and Compose runtime settings. Automated tests are necessary, not proof of all paths.

| Area | Observed protections / limits |
|---|---|
| Identity and HTTP | Battle.net-only server-side session records, subject binding, expiry, CSRF, secure cookies, CSP, HSTS on HTTPS, host/proxy deployment configuration. Live OAuth and trusted proxy still require #33/#34/#35/#37. Account recovery was subsequently removed from scope. |
| Access | Central role/rank resolver, transaction-bound writes, fresh roster proofs, private signups, ICS revocation and public projection. Both unconditional rank mutation 409 gates remain. Real role revocation/Discord delivery and #179 rehearsal remain. |
| External data | Fixed Blizzard TLS destinations, capped JSON, no redirects in Blizzard, AH, WCL, image proxy; this PR closes the remaining inspected Discord and public catalog/asset redirect paths. Actual provider availability and semantic correctness remain separate. |
| PostgreSQL / privacy | Native PostgreSQL, parameterized values and fixed internal SQL identifiers, transaction-based deletion/export and migrations, restricted DB network. Test-account deletion/export, retention policy and target host privilege configuration remain #105/#107. |
| Browser | Jinja autoescape and DOM construction, restrictive CSP, same-origin asset policy. No direct innerHTML/outerHTML/insertAdjacentHTML or template safe filter found in inventoried files. Live device and network evidence remains #45/#46. |
| Supply chain | Pinned actions, dependency audit, secret scan, CodeQL, strict server rules and independently signed exact SHA update. No auto-deploy; host proxy, actual signed updater and rollback remain #47/#82/#87. |
| Runtime | Non-root application image, read-only filesystem, dropped capabilities, no-new-privileges, bounded resources, private DB network. Published port remains configurable; ensure only trusted proxy/network can reach it. No actual host inspection performed. |
| AH | RUNTIME_READY=False, disabled default, locked HTTP/GUI path and receipt/scope checks. No change. |

## Negative enforcement probe

Non-draft QA PR #243 from the baseline: GitHub reported mergeable=true, mergeable_state=blocked
during pending checks and after the intentional failure; no conflicts or draft gate.
Push #1270 and PR #1273 completed with exactly one deliberate failing test out of 473,
test and merge-gate failed as intended. PR closed without merge. Ruleset 29755502
active, strict, five GitHub Actions checks (15368), PR and resolved threads, no bypass.
Classic branch-protection endpoint is inaccessible to this integration (403); actual
owner UI/CLI test remains separate, as does live operator dry-run. No attempt to merge
red code. Keep existing guard fail-closed.

## Release gate

Require CI on exact reviewed new head, all five jobs, asset audit if triggered, current
main ancestry, resolved review threads and strict ruleset; then independently verify
main push CI. Direct access to repository security-alert inventories is not available
through this integration; job success does not establish that every historical alert
is closed. Live infrastructure/security audit, authorized accounts, final operator
approval and the outstanding QA issues remain separate. No activation gates removed.
