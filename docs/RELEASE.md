# Release candidate procedure (#82)

VERSION is the single source for the application footer and health version. Development baseline: 0.9.0-dev.1; use reviewed version changes and update CHANGELOG.md before a release. This is not a public release declaration.

1. Complete acceptance gates in ROADMAP.md and review the exact current main commit.
2. Run the manually dispatched Release candidate workflow on main with vVERSION and the full reviewed commit SHA. It verifies clean checkout, matching version, current main and every required push CI job. It builds a deterministic Git source archive and SHA-256 checksum as workflow artifacts.
3. Download and independently review the artifacts and checksum. A checksum is not an approval signature.
4. Only after explicit operator approval create the version tag/release targeting that exact commit. Do not approve a stale main commit. No workflow creates tags, publishes releases or holds a private signing key.
5. The existing independent RSA approval remains mandatory for auto-updates. The legacy signed manifest domain separator Guildwatch_Server must not change accidentally. The signer and updater target Motrish/Guildwatch; verify the deployed copies and complete the [repository migration](REPOSITORY_MIGRATION.md) before live use. See README signed updates and #47.
6. Back up PostgreSQL and configuration before installing; rollback images do not reverse database changes. Follow recovery documentation and validate on a separate host.

Live signing, updater acceptance and operator release approval remain outstanding.
