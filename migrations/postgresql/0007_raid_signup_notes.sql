CREATE TABLE raid_signup_notes (
    guild_id TEXT NOT NULL REFERENCES guilds(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    note TEXT NOT NULL CHECK (char_length(note) BETWEEN 1 AND 160),
    PRIMARY KEY (guild_id,event_id,user_id),
    FOREIGN KEY (guild_id,event_id,user_id)
        REFERENCES event_signups(guild_id,event_id,user_id) ON DELETE CASCADE
);
