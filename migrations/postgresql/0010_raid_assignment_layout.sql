-- Inactive layout storage only. Existing raid_plans remains the revision owner.
CREATE TABLE raid_assignment_stages (
 guild_id TEXT NOT NULL, event_id TEXT NOT NULL,
 stage TEXT NOT NULL CHECK(stage IN ('draft','published')),
 raid_count SMALLINT NOT NULL CHECK(raid_count BETWEEN 1 AND 2),
 profile_digest TEXT NOT NULL CHECK(profile_digest ~ '^[0-9a-f]{64}$'),
 capability_digest TEXT NOT NULL CHECK(capability_digest ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(guild_id,event_id,stage),
 UNIQUE(guild_id,event_id,stage,raid_count),
 FOREIGN KEY(guild_id,event_id) REFERENCES raid_plans(guild_id,event_id) ON DELETE CASCADE
);

CREATE TABLE raid_assignment_raids (
 guild_id TEXT NOT NULL, event_id TEXT NOT NULL, stage TEXT NOT NULL,
 raid_count SMALLINT NOT NULL, raid_index SMALLINT NOT NULL CHECK(raid_index BETWEEN 1 AND 2 AND raid_index<=raid_count),
 capacity SMALLINT NOT NULL CHECK(capacity BETWEEN 1 AND 40),
 tank_limit SMALLINT NOT NULL DEFAULT 0 CHECK(tank_limit BETWEEN 0 AND capacity),
 healer_limit SMALLINT NOT NULL DEFAULT 0 CHECK(healer_limit BETWEEN 0 AND capacity),
 dps_limit SMALLINT NOT NULL DEFAULT 0 CHECK(dps_limit BETWEEN 0 AND capacity),
 melee_limit SMALLINT NOT NULL DEFAULT 0 CHECK(melee_limit BETWEEN 0 AND capacity),
 ranged_limit SMALLINT NOT NULL DEFAULT 0 CHECK(ranged_limit BETWEEN 0 AND capacity),
 PRIMARY KEY(guild_id,event_id,stage,raid_index),
 UNIQUE(guild_id,event_id,stage,raid_index,capacity),
 FOREIGN KEY(guild_id,event_id,stage,raid_count)
   REFERENCES raid_assignment_stages(guild_id,event_id,stage,raid_count) ON DELETE CASCADE
);

-- No second participant table. Existing primary keys remain event-wide.
-- Legacy rows retain default raid_index=1 with no assignment reference.
ALTER TABLE raid_plan_positions
 ADD COLUMN assignment_stage TEXT,
 ADD COLUMN raid_index SMALLINT NOT NULL DEFAULT 1,
 ADD COLUMN raid_capacity SMALLINT,
 ADD COLUMN locked BOOLEAN NOT NULL DEFAULT FALSE,
 ADD COLUMN is_lead BOOLEAN NOT NULL DEFAULT FALSE,
 ADD CONSTRAINT raid_plan_assignment_scope CHECK (
   (assignment_stage IS NULL AND raid_capacity IS NULL AND raid_index=1 AND NOT locked AND NOT is_lead)
   OR (assignment_stage IS NOT NULL AND assignment_stage=stage AND raid_capacity IS NOT NULL
       AND raid_index BETWEEN 1 AND 2 AND position<=raid_capacity
       AND (position>0 OR raid_index=1) AND (NOT is_lead OR (position>0 AND locked)))
 ),
 ADD CONSTRAINT raid_plan_assignment_raid_fk FOREIGN KEY(guild_id,event_id,assignment_stage,raid_index,raid_capacity)
   REFERENCES raid_assignment_raids(guild_id,event_id,stage,raid_index,capacity) ON DELETE CASCADE;

ALTER TABLE raid_guest_plan_positions
 ADD COLUMN assignment_stage TEXT,
 ADD COLUMN raid_index SMALLINT NOT NULL DEFAULT 1,
 ADD COLUMN raid_capacity SMALLINT,
 ADD COLUMN locked BOOLEAN NOT NULL DEFAULT FALSE,
 ADD CONSTRAINT raid_guest_plan_assignment_scope CHECK (
   (assignment_stage IS NULL AND raid_capacity IS NULL AND raid_index=1 AND NOT locked)
   OR (assignment_stage IS NOT NULL AND assignment_stage=stage AND raid_capacity IS NOT NULL
       AND raid_index BETWEEN 1 AND 2 AND position<=raid_capacity
       AND (position>0 OR raid_index=1))
 ),
 ADD CONSTRAINT raid_guest_plan_assignment_raid_fk FOREIGN KEY(guild_id,event_id,assignment_stage,raid_index,raid_capacity)
   REFERENCES raid_assignment_raids(guild_id,event_id,stage,raid_index,capacity) ON DELETE CASCADE;

DROP INDEX raid_plan_slot;
CREATE UNIQUE INDEX raid_plan_slot ON raid_plan_positions(guild_id,event_id,stage,raid_index,position) WHERE position>0;
DROP INDEX raid_guest_plan_slot;
CREATE UNIQUE INDEX raid_guest_plan_slot ON raid_guest_plan_positions(guild_id,event_id,stage,raid_index,position) WHERE position>0;
CREATE UNIQUE INDEX raid_assignment_lead ON raid_plan_positions(guild_id,event_id,stage,raid_index) WHERE is_lead;
