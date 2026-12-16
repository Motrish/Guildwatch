-- Scoped prior policy only; never restores a legacy activation revision.
CREATE TABLE IF NOT EXISTS rank_policy_rollback (
    guild_id TEXT PRIMARY KEY REFERENCES guilds(id) ON DELETE CASCADE,
    applied_revision INTEGER NOT NULL CHECK(applied_revision >= 1),
    previous_revision INTEGER NOT NULL CHECK(previous_revision >= 0),
    payload TEXT NOT NULL CHECK(length(payload) <= 262144),
    CHECK(applied_revision = previous_revision + 1)
);
