# Pillow security exception history and remediation (#265)

**2027-01-02: removal of the temporary exception.** Pillow 13.1.0 is officially
released and published on PyPI. The server requirements pin is updated, the
exception code and its temporary tests are removed, and CI uses unconditional
strict server and cache dependency audits. The CPython 3.13 Linux x86-64 wheel
was downloaded from PyPI, not yanked, and SHA-256 verified against the official
PyPI JSON metadata: `1c15209a9b4597e39a83f3a125ffc84cb093b616e34ecd219cd42a37b250e626`.
Installation and import of 13.1.0 were also verified in an isolated CPython 3.12
virtual environment. Exact-head [push #1593](https://github.com/Motrish/Guildwatch/actions/runs/53285592940)
and [PR #1594](https://github.com/Motrish/Guildwatch/actions/runs/53285618087)
for [PR #315](https://github.com/Motrish/Guildwatch/pull/315), and exact
[main-push #1595](https://github.com/Motrish/Guildwatch/actions/runs/53291738816)
at merge SHA `3d0ee6103e4c1dea20a5d3a336c9e32df36940b9` all succeeded:
five required jobs, 523 PostgreSQL tests, logo/asset proxy/Discord image regressions,
benchmark matrix, Chromium, visual artifacts, fresh Compose and upgrade.
Both strict dependency audits found no known vulnerabilities, and merge gate passed.
[#265](https://github.com/Motrish/Guildwatch/issues/265) was closed after that verification.
Neither the change nor the security fix authorizes production deployment or runtime activation.

Sources: [13.1.0 release](https://github.com/python-pillow/Pillow/releases/tag/13.1.0),
[PyPI](https://pypi.org/project/pillow/),
[upstream advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9).

## Historical owner decision (superseded by this remediation)

**Owner risk acceptance, 2026-12-22:** Continue development and CI on the currently
latest released Pillow 13.0.0 despite CVE-2026-137940. This is not a security
clearance or production release authorization.

- Scope: only CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), only for the exact existing
  Pillow==13.0.0 pin in server requirements.
- Expiration: 2027-01-03 00:00 UTC, exclusive. The strict audit automatically
  resumes without the exception on that date or when the pin changes. No
  automatic extension.
- Other dependency findings remain blocking, the cache requirements audit stays
  unchanged, and all five required CI checks and branch rules remain mandatory.
  The exception is explicit in the CI log.
- The affected ImageMath arithmetic path is not directly used according to the
  source inventory in #265; Guildwatch still needs Pillow for validated image
  conversion and rendering. This does not establish that the dependency is safe.
- Track remediation in [#265](https://github.com/Motrish/Guildwatch/issues/265).
  Once an official fixed release is available, update the exact pin, remove the
  exception and its temporary tests, run strict audits and complete full
  PostgreSQL, benchmark, Chromium and Compose PR and main-push CI. Close #265 only
  after that evidence. The public release gate and all runtime activation locks
  remain unchanged.

Sources: [vendor advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9),
[official releases](https://github.com/python-pillow/Pillow/releases),
[release plan](https://github.com/python-pillow/Pillow/issues/10276),
[pip-audit scoped exception documentation](https://github.com/pypa/pip-audit#ignoring-vulnerabilities).
