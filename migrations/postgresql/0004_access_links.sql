ALTER TABLE guild_keys ADD COLUMN expires BIGINT;
ALTER TABLE guild_keys ADD COLUMN max_uses BIGINT CHECK (max_uses IS NULL OR max_uses > 0);
ALTER TABLE guild_keys ADD COLUMN use_count BIGINT NOT NULL DEFAULT 0 CHECK (use_count >= 0);
ALTER TABLE guild_keys ADD COLUMN closed BIGINT NOT NULL DEFAULT 0 CHECK (closed IN (0,1));
UPDATE guild_keys SET use_count=(SELECT count(*) FROM members m WHERE m.guild_id=guild_keys.guild_id AND m.key_id=guild_keys.id) WHERE kind='viewer';
