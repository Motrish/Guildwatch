CREATE TABLE recipe_activity_baseline (
    region text NOT NULL,
    slug text NOT NULL,
    profession_id integer NOT NULL CHECK (profession_id > 0),
    fetched bigint NOT NULL CHECK (fetched > 0),
    known integer[] NOT NULL,
    PRIMARY KEY (region,slug,profession_id)
);
CREATE INDEX recipe_activity_baseline_fetched ON recipe_activity_baseline(fetched);
CREATE TABLE recipe_activity_events (
    region text NOT NULL,
    slug text NOT NULL,
    profession_id integer NOT NULL CHECK (profession_id > 0),
    recipe_id integer NOT NULL CHECK (recipe_id > 0),
    spell_id integer NOT NULL CHECK (spell_id > 0),
    fetched bigint NOT NULL CHECK (fetched > 0),
    PRIMARY KEY (region,slug,profession_id,recipe_id)
);
CREATE INDEX recipe_activity_events_lookup ON recipe_activity_events(region,slug,fetched DESC);
CREATE INDEX recipe_activity_events_fetched ON recipe_activity_events(fetched);
