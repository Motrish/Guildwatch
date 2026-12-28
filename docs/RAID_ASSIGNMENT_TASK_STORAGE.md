# Raid Assignment Lite — inactive task/profile storage (v11)

Part of #282, with the layout contract from v10 and double-raid boundaries from
#291. This migration introduces no runtime consumer, endpoint, configuration,
feature enablement or publication path.

- A guild-local profile revision contains digest metadata and keyed requirements
  (kind, target key, primary/backup demand). A stage may refer to exactly that
  guild, key, revision and digest. Existing stage rows retain their digest-only
  representation. Deleting a referenced profile is rejected.
- Concrete tasks belong to an existing raid in exactly one event and stage.
  A task may be locked; individual primary/backup placements may be locked.
  Ordinals are unique per task and role. A participant cannot be both primary
  and backup for one task, but may be used for different tasks.
- Identity is a registered participant or an existing Discord guest seat,
  never a second roster. Composite foreign keys include the assignment stage,
  raid, identity and seat, so legacy seats, reserves, other stages, other raids
  and other events cannot satisfy a task reference. User or guest/seat deletion
  cascades placements; task/raid/stage deletion cascades corresponding task
  rows. Legacy plans and signups are unchanged by this migration itself.
- Profile and target keys are bounded machine identifiers, not public labels
  or free-form notes. No new public audit fields or exports.

This is a storage increment, not a feature-complete #282. The future writer
must create immutable profile revisions (including canonical digest checks),
resolve requirements and targets against validated capability/profile data,
enforce demand, role and lock semantics, and validate both raids under the
existing shared write lock/revision before atomic publish or unpublish.
Moving an assigned seat requires removing/revalidating task placements in the
same transaction; a foreign key deliberately rejects stale placements.
Group/element/encounter semantics, complete lead constraints, rights and
revocation, lifecycle/export/privacy review, feature-off controls and runtime
regression coverage remain outstanding. Do not expose these rows before that
work and separately authorized activation.
