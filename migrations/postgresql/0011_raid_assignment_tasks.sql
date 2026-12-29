-- Inactive storage only. Profile revisions are referenced by their exact guild and digest.
CREATE TABLE raid_assignment_profiles (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 profile_key TEXT NOT NULL CHECK(profile_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
 revision BIGINT NOT NULL CHECK(revision>0),
 digest TEXT NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(guild_id,profile_key,revision),
 UNIQUE(guild_id,profile_key,revision,digest)
);

CREATE TABLE raid_assignment_profile_requirements (
 guild_id TEXT NOT NULL, profile_key TEXT NOT NULL, revision BIGINT NOT NULL,
 requirement_key TEXT NOT NULL CHECK(requirement_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
 kind TEXT NOT NULL CHECK(kind IN ('buff','debuff','totem','kick','dispel','heal','tank')),
 target_key TEXT NOT NULL CHECK(target_key ~ '^[a-z0-9][a-z0-9_:.()-]{0,127}$'),
 primary_count SMALLINT NOT NULL CHECK(primary_count BETWEEN 1 AND 40),
 backup_count SMALLINT NOT NULL DEFAULT 0 CHECK(backup_count BETWEEN 0 AND 40),
 PRIMARY KEY(guild_id,profile_key,revision,requirement_key),
 FOREIGN KEY(guild_id,profile_key,revision)
   REFERENCES raid_assignment_profiles(guild_id,profile_key,revision) ON DELETE CASCADE
);

ALTER TABLE raid_assignment_stages
 ADD COLUMN profile_key TEXT,
 ADD COLUMN profile_revision BIGINT,
 ADD CONSTRAINT raid_assignment_profile_pair CHECK ((profile_key IS NULL)=(profile_revision IS NULL)),
 ADD CONSTRAINT raid_assignment_profile_fk FOREIGN KEY(guild_id,profile_key,profile_revision,profile_digest)
   REFERENCES raid_assignment_profiles(guild_id,profile_key,revision,digest);

CREATE TABLE raid_assignment_tasks (
 guild_id TEXT NOT NULL, event_id TEXT NOT NULL, stage TEXT NOT NULL, raid_index SMALLINT NOT NULL,
 task_key TEXT NOT NULL CHECK(task_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
 kind TEXT NOT NULL CHECK(kind IN ('buff','debuff','totem','kick','dispel','heal','tank')),
 target_key TEXT NOT NULL CHECK(target_key ~ '^[a-z0-9][a-z0-9_:.()-]{0,127}$'),
 primary_count SMALLINT NOT NULL CHECK(primary_count BETWEEN 1 AND 40),
 backup_count SMALLINT NOT NULL DEFAULT 0 CHECK(backup_count BETWEEN 0 AND 40),
 locked BOOLEAN NOT NULL DEFAULT FALSE,
 PRIMARY KEY(guild_id,event_id,stage,raid_index,task_key),
 FOREIGN KEY(guild_id,event_id,stage,raid_index)
   REFERENCES raid_assignment_raids(guild_id,event_id,stage,raid_index) ON DELETE CASCADE
);

-- Include assignment_stage rather than legacy stage in the reference.
-- A reserve has position zero and cannot be assigned a task.
ALTER TABLE raid_plan_positions ADD UNIQUE (guild_id,event_id,assignment_stage,raid_index,user_id,position);
ALTER TABLE raid_guest_plan_positions ADD UNIQUE (guild_id,event_id,assignment_stage,raid_index,server_id,discord_id,position);

CREATE TABLE raid_assignment_task_members (
 guild_id TEXT NOT NULL, event_id TEXT NOT NULL, stage TEXT NOT NULL, raid_index SMALLINT NOT NULL,
 task_key TEXT NOT NULL,
 assignment_role TEXT NOT NULL CHECK(assignment_role IN ('primary','backup')),
 ordinal SMALLINT NOT NULL CHECK(ordinal BETWEEN 1 AND 40),
 user_id BIGINT, server_id TEXT, discord_id TEXT,
 position BIGINT NOT NULL CHECK(position BETWEEN 1 AND 40),
 locked BOOLEAN NOT NULL DEFAULT FALSE,
 CHECK ((user_id IS NOT NULL AND server_id IS NULL AND discord_id IS NULL)
     OR (user_id IS NULL AND server_id IS NOT NULL AND discord_id IS NOT NULL)),
 PRIMARY KEY(guild_id,event_id,stage,raid_index,task_key,assignment_role,ordinal),
 FOREIGN KEY(guild_id,event_id,stage,raid_index,task_key)
   REFERENCES raid_assignment_tasks(guild_id,event_id,stage,raid_index,task_key) ON DELETE CASCADE,
 FOREIGN KEY(guild_id,event_id,stage,raid_index,user_id,position)
   REFERENCES raid_plan_positions(guild_id,event_id,assignment_stage,raid_index,user_id,position) ON DELETE CASCADE,
 FOREIGN KEY(guild_id,event_id,stage,raid_index,server_id,discord_id,position)
   REFERENCES raid_guest_plan_positions(guild_id,event_id,assignment_stage,raid_index,server_id,discord_id,position) ON DELETE CASCADE
);
CREATE UNIQUE INDEX raid_assignment_task_user ON raid_assignment_task_members(guild_id,event_id,stage,raid_index,task_key,user_id) WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX raid_assignment_task_guest ON raid_assignment_task_members(guild_id,event_id,stage,raid_index,task_key,server_id,discord_id) WHERE server_id IS NOT NULL;
-- Support cascades from positions without scanning other events or tasks.
CREATE INDEX raid_assignment_task_user_seat ON raid_assignment_task_members(guild_id,event_id,stage,raid_index,user_id,position) WHERE user_id IS NOT NULL;
CREATE INDEX raid_assignment_task_guest_seat ON raid_assignment_task_members(guild_id,event_id,stage,raid_index,server_id,discord_id,position) WHERE server_id IS NOT NULL;
