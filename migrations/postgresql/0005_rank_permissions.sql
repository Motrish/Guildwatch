
CREATE TABLE IF NOT EXISTS guild_rank_names (
    guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
    rank INTEGER NOT NULL CHECK(rank BETWEEN 0 AND 100),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 80),
    PRIMARY KEY(guild_id,rank)
);
CREATE TABLE IF NOT EXISTS guild_rank_name_revisions (
    guild_id TEXT PRIMARY KEY REFERENCES guilds(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1)
);

CREATE TABLE IF NOT EXISTS rank_permission_revisions (
 guild_id TEXT PRIMARY KEY REFERENCES guilds(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL CHECK(revision>=1));
CREATE TABLE IF NOT EXISTS rank_permissions (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 rank INTEGER NOT NULL CHECK(rank BETWEEN 0 AND 100),
 permission TEXT NOT NULL,
 level INTEGER NOT NULL CHECK(level BETWEEN 0 AND 2),
 PRIMARY KEY(guild_id,rank,permission));
