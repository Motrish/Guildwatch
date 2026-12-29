# Raid Assignment task validation — inactive contract (part of #282)

The v11 storage increment is complemented by pure, offline validation. The
canonical profile digest covers the guild, profile key, revision and complete
sorted requirement contents. It is not a permission or a secret. The future
writer must persist immutable revisions and recompute this digest from
authoritative rows in the same transaction as the existing signup/context
signature.

Each concrete task belongs to one raid and carries a type, machine target,
primary/backup demand and lock. Each placement references a validated existing
seat, must have confirmed eligibility supplied by the server, and must fit the
requested ordinal/demand. Reserve, duplicate, stale and cross-raid assignments
are rejected. Incomplete demand is reported without declaring any ability
covered. Required tasks cannot be dropped or changed relative to the selected
profile. Extra explicitly validated tasks may be added. Prior locks are
evaluated against authoritative draft data. A locked task freezes its task
definition and all members, while a locked member freezes that exact placement.
Unlocking must be a separate authorized operation.

The contract intentionally does not infer a player's capability, apply
class/talent/element/target/stacking rules or decide publication completeness.
Callers must first use validate_layout with freshly authorized leads and
admitted reserves, then compute confirmed eligibility and validate tasks in the
same protected context. No runtime registration, schema change, enablement,
read/write endpoint, publication or export is introduced.
