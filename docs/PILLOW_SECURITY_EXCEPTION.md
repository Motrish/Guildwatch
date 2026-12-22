# Temporary Pillow security exception (#265)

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
