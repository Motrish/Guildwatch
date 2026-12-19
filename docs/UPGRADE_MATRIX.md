# PostgreSQL upgrades and persistence (#107)

Use a disposable project and record the actual image digests, commit, database size and Compose version. Never run these tests against production volumes.

| Case | Expected outcome | Evidence |
|---|---|---|
| Fresh installation and restart | Health OK, schema created, persistent probe | Compose CI, tests/test_postgres_schema.py |
| Concurrent schema updates | Serialized initialization and transactional rollback | tests/test_postgres_schema.py and tests/test_database.py |
| Retire legacy integration | Existing data survives removal of legacy status mount; existing archives are unchanged | Compose CI, tests/test_auto_update.py |
| Signed updater accepted | Correct exact SHA, CI and out-of-band public key; previous image retained | tests/test_auto_update.py (mocked host, actual test signature); #47 live pending |
| Invalid/missing signature or CI | No deployment or volume changes | tests/test_auto_update.py; #47 live pending |
| Failed build/health check | Prior checkout/images restored; no automatic database overwrite | existing build-failure test; actual health failure and rollback pending |

## Host verification

1. Set up a disposable PostgreSQL deployment with test accounts and isolated integrations.
2. Record health, account and calendar counts, image digests and enabled modules. Follow [the retirement procedure](OPERATIONS.md) on the disposable project.
3. Upgrade the copy to the reviewed target commit, restart and compare permissions, counts, login and calendar behavior.
4. Test signature rejection and failed deployment with a test signing key. Restoring previous images does not reverse database changes.
5. Record sanitized evidence for #107 and #47. Live acceptance remains separate from automated tests.
