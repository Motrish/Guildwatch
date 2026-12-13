# Upgrade and migration matrix (#107)

**Status:** automated synthetic tests plus pending isolated operator acceptance. Never run these tests against production volumes. Pin source/target commits and record the actual image digests, Compose version, database size and test date. Coordinate #48 and #75–#81 before changing production.

| Case | Expected outcome | Evidence |
|---|---|---|
| Empty DB and restart | Health OK, schema created, stable session secret | tests/test_upgrade_matrix.py; live HTTPS setup #33 still required |
| Synthetic legacy authentication and pre-spec schema | IDs/roles/events retained; local credentials removed, manual claims archived, spec column added, restart idempotent | tests/test_upgrade_matrix.py; actual old release clone pending |
| Consistent SQLite copy before migration | quick_check OK, recovery copy retains old schema and data; separate restored copy can migrate | tests/test_upgrade_matrix.py; #48 host restore pending |
| Signed updater accepted | Correct exact SHA, CI and out-of-band public key; previous image retained | tests/test_auto_update.py (mocked host, actual test signature); #47 live pending |
| Invalid/missing signature or CI | No deployment or volume changes | tests/test_auto_update.py; #47 live pending |
| Failed build/health check | Prior checkout/images restored; database backup retained, no automatic overwrite | existing build-failure test; actual health failure and rollback pending |
| Service/env/repo/domain changes | Legacy names remain compatible until approved migration | #75–#78 pending |
| Viewer keys, calendar, SQLite scale | Existing rights/events/ICS survive; no unauthorized access, no data loss | #79–#81 pending |

## Isolated acceptance procedure
1. Prepare an isolated Docker project/host with different port, volume and OAuth callback. Never connect a test bot to the production Discord server. Use synthetic data or an authorized sanitized backup; no production secrets in evidence.
2. On the old source commit, record health, guild/account/role counts, calendar and ICS, recipe/loot counts and enabled modules; save configuration, image digests and a consistent SQLite online backup. Verify integrity and protect backup access. An old authentication backup may retain credentials.
3. Restore a **copy** to a separate test volume; verify old version reads it. Upgrade only that copy using the reviewed target SHA and configuration, check logs, /health, database integrity and foreign keys, login/recovery and member/role visibility. Repeat restart and compare counts; distinguish documented removals from data loss.
4. Test signature rejection and failed deployment in isolation with a test signing key, never the production key. Observe actual checkout/image rollback and health. Database schema changes may be irreversible; do not assume old images can read new DB. Restore old DB only on a separate test volume; any production restore requires separate approval and a plan for writes after backup.
5. Record source/target SHA, sanitized outputs and results for each row in #107/#48/#47. Do not mark live acceptance from mocks or synthetic schema alone.

Known blocker: current updater still uses legacy repository names and manifest identifiers; #76/#77 must preserve existing signed approval compatibility before changing those identifiers. No signing, deployment or destructive migration performed in this PR.
