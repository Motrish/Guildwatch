# Inactive native layout storage (#282, #291)

Version 10 is a forward-only additive migration from the existing PostgreSQL
schema. The migration keeps all existing raid plan IDs, stages, participants,
specs, revisions and signup data. Existing placements default to raid 1
with no Assignment reference and no lock. No profile, participant or
assignment is imported from legacy data.

The existing raid_plans row remains the sole event-wide revision owner.
Two scope metadata tables define stage context (profile and capability
digests) and per-raid size and role maxima. Existing registered and guest
position tables retain their event-wide participant primary keys.
The nullable Assignment reference is only for a new stage, and the composite
foreign key binds a placement to its exact guild, event, stage, raid and
capacity. Raid-local slot indexes allow equal slot numbers in different
raids. One registered lead per raid can be marked, only in a locked,
non-reserve position. Position zero stays the shared reserve (raid 1 in
storage, translated to (0,0) in the contract). Guest and account deletions
and event/stage deletion continue to cascade. No change to event_signups.

No Assignment runtime writer, endpoint or activation is added. Existing
manual routes continue using legacy positions, but refuse to edit any
event that already contains Assignment stage metadata. Published Assignment
stages cannot enter the legacy published plan or Discord attachment path.
An inactive Assignment draft does not hide a valid pre-existing legacy
publication. Data remains in the same tables, not a second roster.
Existing authorized personal-data export is not a public Assignment
publication or preview; the expanded export fields and task references
must be integrated before any Assignment runtime write is introduced.

This is a storage increment, not a completed foundation. Per-raid role
totals, canonical character/guest equivalence, cross-table slot uniqueness
and exactly two different authorized leads cannot be decided by the
individual registered/guest table constraints. The existing shared
raid_write_lock and whole-layout contract must enforce them atomically
before any new runtime write. Future service must use the existing
events_plan scope and revalidate current authorization, signups, capacity,
profile/capability fingerprints and revision under that lock. Task/profile
schema and scoped primary/backup references, preview and publication
transactions, privacy/rights integration, explicit module-off and activation
gates, race handling and full UI/Discord regression coverage remain open.
Do not enable the new feature based on successful migration alone.

Native CI tests cover upgrade from v9, legacy data preservation, repeated
initialization, placement/stage/capacity scope, same slot across two raids,
per-raid uniqueness and lead constraints, scoped cascades and inactive
legacy HTTP save/unpublish/publication guards. Existing CI fresh install,
legacy manual planning, benchmark, browser and Compose remain required.
No production deployment or activation.
