# Raid Assignment Manager: inactive validation contract

Refs #281, #282, #291. This is the first isolated foundation increment, not a
runtime implementation, migration, activation receipt, or complete issue.
There is no HTTP, Discord, worker, template, export, Docker or module
registration, and existing single-raid operation is unchanged.

## Current integration inventory (base ccd49465)

- `raid_plan.py`: authoritative registered and Discord guest signups, stable
  guest plan keys, existing event/answer signature, a shared revision and
  draft/published state, server-validated spec changes, publication confirmation,
  `raid_write_lock` and `begin_consistent_read`.
- PostgreSQL `raid_plans`, `raid_plan_positions`, and
  `raid_guest_plan_positions`: keep these as the single authoritative plan
  storage. The existing member primary keys are event/stage scoped. Existing
  slot indexes and readers currently assume one raid; they cannot be reused
  unchanged for the second raid. The next increment must migrate them together
  with all writers/readers, with default single-raid semantics and native
  constraints. Do not copy signup rows into another roster.
- Existing portal uses `events_plan`, `read_owner`, `write_owner` and
  signup-module checks; extend this authorization rather than introducing a
  second role system. Lead selection is not a permission grant.
- Preserve shared signup capacity and role semantics; validate two per-raid
  capacities against the authoritative event configuration. The contract's
  structural upper bound is 40 per raid, not a verified Forever encounter size.

## Pure boundary

A raid-local positive slot identifies a placement; (0,0) is common reserve.
The legacy plan representation of position 0 must be translated at the
adapter boundary. Both raid layouts are validated in one operation. This
prevents two independently valid raids from assigning the same signup or
canonical character, allows the same slot number in different raids, limits
each role including combined DPS, checks fixed authorized attending leads,
and requires explicit reserve admissions and preservation of exact locks.

The caller must use authoritative account/guest IDs, canonical character
identities, eligible status, and server-validated planned specs; candidate
objects are not a client-facing DTO. The existing resolver is responsible for
canonical character identity and any provable cross-account/guest equivalence.
Do not invent equivalence from display name. Exclude unknown or invalid
statuses before building candidates. Guest lead selection is intentionally
not supported; lead permission belongs to an authenticated registered user.

The validator does not grant authorization, select participants, assign
abilities, assert an encounter size, or imply completeness. An incomplete
draft may be structurally valid with unfilled slots. Warnings/policy and
publication eligibility must be evaluated by the service; both leads must
be valid and placed in every double-raid proposal.

The versioned assignment source binds existing signup/event signature,
guild/event scope, shared revision, canonical raid configuration, and
profile/capability fingerprints. The server must compute all fingerprints
from current data including role/capability and lead authorization changes.
Recompute after acquiring the existing raid write lock and reject stale
requests with HTTP 409. It is not a secret or a substitute for authorization.

## Remaining foundation acceptance

- Native PostgreSQL forward migration and integrated shared revision,
  positions/partition/locks, profiles, task and primary/backup references;
  event-scoped uniqueness, foreign keys/cascades and atomic publish/unpublish.
- Legacy readers must not expose assignment data through disabled module,
  API, ICS, Discord or export; implement default-off fail-closed activation
  gate without changing existing activation locks. Privacy export/deletion
  and account/guest transitions must be checked for new personal references.
- Endpoint-level CSRF, permission recheck under lock, stale revision,
  concurrent publish and rollback; fresh/upgrade and Chromium tests.
- Verified Forever catalogue #283; deterministic optimization only after
  foundations and catalogue integration, then #284–#291. Final gate #290
  remains mandatory. No existing issue is closed by this increment.
