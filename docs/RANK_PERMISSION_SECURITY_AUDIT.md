# Rank permission security review (PR #180)

## Release status

Activation is deliberately locked (HTTP 409). PR #180 was merged at eeb28a7;
push CI #993 passed 428 tests and five jobs. Integration is not activation.
See [activation gates and recovery](RANK_PERMISSION_ACTIVATION.md) for the next release decision.
Database migration 0005 creates storage only. Native PostgreSQL tests activate
policies directly in isolated schemas; this does not authorize production activation.
The baseline at 4b1bb2e passed Server CI #965 (416 tests); this audit changes
that baseline. Require successful CI for the final commit, current main and
a final manual review before any separate decision to release the lock.

## Authorization boundary

| Surface | Effective policy after activation |
| --- | --- |
| Guild calendar, month, event API | events_read, current session and guild visibility; consistent event projection |
| Event creation/edit/delete/visibility | Individual events_* write grant plus events_read; current site, authoritative identity, serialized writes |
| Raid participants, plans and series | Corresponding events_roster, events_plan, events_series grant; transaction-bound actor and data |
| Own raid signup / spec switch | events_signup write and events_read, current ownership, event revision, deadline and capacity |
| Guild member list | roster_read |
| Character profiles, Attunement and Legendary | roster_read plus characters_read and section/own-character policy; recheck after external work |
| Legendary dashboard and background fetch | Same rank, visibility and selected-character policy in HTTP and worker |
| Gear / loot and recipes | loot_read or recipes_read as applicable, section visibility and module controls |
| Personal wishlist | characters_read and independently verified ownership; no access to another user's wishlist; account export/deletion remain separate |
| Public or shared calendar links | Fail closed when rank policy is active; personal feeds recheck user and character grants |
| Discord broadcast / raid board / public recipe replies | Stop rank-unbound publication after activation; validate current server/channel and visibility before send |
| Discord ephemeral recipe responses | Linked actor, recipes_read and discord_recipe |
| Discord personal raid reminders | Linked actor, events_read and discord_reminders, opt-in and current signup |
| Gildensichtbarkeit | guild_visibility read/write for visibility settings only; timezone remains owner/admin-only |
| Member, profession, loot, Discord settings | Corresponding settings_* grant; Discord server binding remains admin-only |
| Rank matrix, rank names, invitation and calendar key administration | Owner/admin-only; not delegated by a rank grant |
| Platform modules, credentials, Warcraft Logs, Discord role configuration, diagnostics and security audit | Platform administrator only; session revalidated on protected reads/writes |
| Personal account settings, privacy rights and verified own-character preferences | Independent own-account boundary, not a way to acquire guild privileges |
| Discord nickname and game-rank synchronization | Explicit separate configuration/consent, verified account/server/roster proof; no Guildwatch rank-policy privilege escalation |
| Internal cache import and recurring events | Trusted system maintenance, not a user principal; scope to configured guild, use current configuration and existing write locks |

The guild_visibility entry previously had no effective operation. It now
delegates guild visibility flags (including Armory section visibility), not
global module enablement, credentials, ownership or timezone. The character
grant intentionally gates the wishlist UI; own-account privacy export and
deletion remain independent. Missing or stale proof for any known account
character in the current roster denies rank authorization rather than promoting
the remaining ranks. Discord role reconciliation independently treats malformed
rosters and partial account proof as uncertain, not as a role removal instruction.

## Verification and residual limits

- Test negative authorization and concurrent revocation for HTTP, ICS, Discord,
  tracker refresh, wishlist, administrator credential changes, rank proofs and
  guild visibility delegation. Existing successful tests must remain intact.
- External calls cannot be part of a PostgreSQL transaction. Recheck authorization
  and binding as close as possible to external I/O; no database lock across network
  waits. Previously delivered Discord content or calendar client caches cannot
  reliably be recalled. A request already holding a consistent authorized read
  snapshot may finish before a subsequent revocation takes effect.
- Public Blizzard catalog/image assets and health checks are not guild-private
  permission surfaces. Signed media identifiers must be validated before fetch.
- Warcraft Logs currently implements administrator-controlled public-report API
  verification, not report import, boss/loot history or private report access.
  Any future import or UI requires its own access policy and tests.
- This is a rank-policy integration audit, not a new independent full backup,
  operating-system, infrastructure or live OAuth penetration test. Actual live
  Discord/Battle.net/Warcraft Logs credentials were not used.
- Keep the activation lock until the complete current-head test suite, responsive
  browser tests, Docker/persistence checks and independent rank rollback rehearsal, security scans and final review succeed.
