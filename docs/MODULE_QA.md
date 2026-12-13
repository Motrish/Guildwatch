# Module and permission regression matrix (#106)
 
Scope: single-guild site, admin controls, direct URLs, cached data and background work. Module toggles are not authentication or guild visibility grants. A disabled feature preserves its stored data. Distinguish shared profile gear from loot-only background imports; disabling loot does not disable character profiles.

| Module | Automated coverage | Remaining live acceptance |
|---|---|---|
| Signups | Web direct POST, stale Discord post, frozen stored rows, re-enable | Member and raid lead flows, concurrent toggle, real Discord |
| Dashboard | Widget availability, direct preferences POST | Browser on actual site, individual layout restoration |
| Loot | Direct page and settings POST, historical payload preserved, Discord news flag, worker rechecks disable between jobs | Actual cached profile/history visibility, in-flight network request behavior |
| Discord | Config filtering, stale signup interaction, OAuth identity and access tests | Channel cleanup, real OAuth and permission changes, bot reconnect |
| Warcraft Logs | Separate config switch and no network call when disabled | Forever report probe, future importer/permissions |

Roles: visitor, outsider, member, officer, raid lead, guild owner and platform administrator. Existing test_guild_roles verifies direct URL denial, role changes, cross-guild denial, key revocation, and audit entries. Repeat with real accounts and automatic Battle.net rank changes under #37. Test read/write endpoints and background activity with each applicable module disabled and enabled. A toggle cannot cancel a request already in flight; this patch prevents starting subsequent queued loot jobs, not synchronous cancellation.

Evidence: automated tests are synthetic and not a substitute for live QA. Record host/version, anonymized role, operation, status, cache/data before/after, Discord observations and results in #106. Keep open until complete, coordinate with #37/#85. Never delete live data to test toggles.
