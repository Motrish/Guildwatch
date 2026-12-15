CREATE TABLE raid_dialog_tickets (
 token_hash TEXT PRIMARY KEY, guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 event_id TEXT NOT NULL, context_hash TEXT NOT NULL, expires BIGINT NOT NULL
);
CREATE INDEX raid_dialog_expiry ON raid_dialog_tickets(expires);
CREATE INDEX raid_dialog_event ON raid_dialog_tickets(guild_id,event_id);
CREATE TABLE discord_raid_guests (
 guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
 server_id TEXT NOT NULL, discord_id TEXT NOT NULL,
 character_key TEXT NOT NULL, name TEXT NOT NULL, class_token TEXT NOT NULL,
 spec TEXT NOT NULL, display_name TEXT NOT NULL, updated BIGINT NOT NULL,
 PRIMARY KEY(guild_id,server_id,discord_id)
);
CREATE TABLE discord_guest_signups (
 guild_id TEXT NOT NULL,event_id TEXT NOT NULL,server_id TEXT NOT NULL,discord_id TEXT NOT NULL,
 character_key TEXT NOT NULL,name TEXT NOT NULL,class_token TEXT NOT NULL,
 spec TEXT NOT NULL,role TEXT NOT NULL,status BIGINT NOT NULL,display_name TEXT NOT NULL,
 PRIMARY KEY(guild_id,event_id,server_id,discord_id),
 UNIQUE(guild_id,event_id,character_key),
 FOREIGN KEY(guild_id,server_id,discord_id) REFERENCES discord_raid_guests(guild_id,server_id,discord_id) ON DELETE CASCADE
);

CREATE TABLE raid_guest_plan_positions (
 guild_id TEXT NOT NULL,event_id TEXT NOT NULL,stage TEXT NOT NULL CHECK(stage IN ('draft','published')),
 server_id TEXT NOT NULL,discord_id TEXT NOT NULL,position BIGINT NOT NULL CHECK(position BETWEEN 0 AND 40),
 spec TEXT NOT NULL,role TEXT NOT NULL,
 PRIMARY KEY(guild_id,event_id,stage,server_id,discord_id),
 FOREIGN KEY(guild_id,event_id) REFERENCES raid_plans(guild_id,event_id) ON DELETE CASCADE,
 FOREIGN KEY(guild_id,event_id,server_id,discord_id) REFERENCES discord_guest_signups(guild_id,event_id,server_id,discord_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX raid_guest_plan_slot ON raid_guest_plan_positions(guild_id,event_id,stage,position) WHERE position>0;
