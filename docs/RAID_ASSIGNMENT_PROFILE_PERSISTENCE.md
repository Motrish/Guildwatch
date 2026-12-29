# Inactive profile persistence (part of #282)

The bounded profile/requirement models and v11 storage now have a small
internal persistence helper. Exact and latest revision reads are guild-scoped
single SQL statements and recompute the canonical digest from all requirements.
A mismatching stored digest fails closed. Empty profiles are represented
without fake requirements.

Revision creation appends only. The shared raid transaction advisory lock
serializes concurrent writers, while the expected predecessor digest and
consecutive revision reject stale attempts. A savepoint protects all inserts
as one unit, and the caller owns the outer transaction. This is not a public
API, permission check, or activation mechanism. Future runtime callers must
use READ COMMITTED for writes, freshly authorize guild/event/actor under the
shared lock, and recompute profile, signup, event, and capability inputs in
that same transaction. For multi-query reads use the existing consistent-read
contract. Direct database modification is not a supported profile editor.

Native regressions cover empty and nonempty profile roundtrips, guild scope,
prior revision preservation, stale writes, digest mismatch, outer rollback and
competing append attempts. The next integration still needs the authoritative
capability context, revision-bound stage writes, atomic publish/unpublish,
rights/feature-off controls, privacy checks and full workflow acceptance.
No schema version, public surface, or activation restriction is changed.
