CREATE TABLE IF NOT EXISTS ah_snapshots (
 id bigserial PRIMARY KEY, market text NOT NULL, observed_at timestamptz NOT NULL,
 source_at timestamptz, fingerprint text NOT NULL
);
CREATE INDEX IF NOT EXISTS ah_snapshots_market_time ON ah_snapshots(market,observed_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS ah_prices (
 snapshot_id bigint NOT NULL REFERENCES ah_snapshots(id) ON DELETE CASCADE,
 item_id integer NOT NULL, units bigint NOT NULL, listings integer NOT NULL,
 minimum bigint, market bigint, maximum bigint, mad bigint, p10 bigint, p90 bigint,
 cheap_units bigint NOT NULL, depth20 bigint, PRIMARY KEY(snapshot_id,item_id)
);
CREATE INDEX IF NOT EXISTS ah_prices_item_snapshot ON ah_prices(item_id,snapshot_id);
CREATE TABLE IF NOT EXISTS ah_tasks (
 market text NOT NULL, name text NOT NULL, last_attempt timestamptz NOT NULL,
 last_success timestamptz, status text NOT NULL, detail text NOT NULL, PRIMARY KEY(market,name)
);
CREATE TABLE IF NOT EXISTS ah_ai_usage (day date PRIMARY KEY, calls integer NOT NULL);
CREATE TABLE IF NOT EXISTS ah_analyses (
 id bigserial PRIMARY KEY, market text NOT NULL, kind text NOT NULL, target text NOT NULL,
 snapshot_id bigint NOT NULL REFERENCES ah_snapshots(id), provider text NOT NULL, model text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), payload jsonb NOT NULL,
 UNIQUE(market,kind,target,snapshot_id,provider,model)
);
CREATE TABLE IF NOT EXISTS ah_item_jobs (
 market text NOT NULL, item_id integer NOT NULL, snapshot_id bigint NOT NULL REFERENCES ah_snapshots(id),
 provider text NOT NULL, model text NOT NULL, created_at timestamptz DEFAULT now(), attempts int NOT NULL DEFAULT 0,
 next_attempt timestamptz DEFAULT now(), state text NOT NULL DEFAULT 'pending',
 PRIMARY KEY(market,item_id,snapshot_id,provider,model)
);
CREATE TABLE IF NOT EXISTS ah_news (
 source_key text NOT NULL, revision text NOT NULL, topic text NOT NULL, title text NOT NULL,
 url text NOT NULL, published_at timestamptz NOT NULL, observed_at timestamptz NOT NULL,
 body text NOT NULL, PRIMARY KEY(source_key,revision)
);
CREATE TABLE IF NOT EXISTS ah_news_reviews (
 market text NOT NULL, source_key text NOT NULL, revision text NOT NULL, created_at timestamptz DEFAULT now(),
 payload jsonb NOT NULL, PRIMARY KEY(market,source_key,revision),
 FOREIGN KEY(source_key,revision) REFERENCES ah_news(source_key,revision)
);
CREATE TABLE IF NOT EXISTS ah_events (
 id bigserial PRIMARY KEY, market text NOT NULL, source_key text NOT NULL, revision text NOT NULL, topic text NOT NULL,
 event_type text NOT NULL, announced_at timestamptz NOT NULL, effective_at timestamptz,
 effective_confirmed boolean NOT NULL DEFAULT false, prediction jsonb NOT NULL,
 provider text NOT NULL, model text NOT NULL, created_at timestamptz DEFAULT now(),
 UNIQUE(market,source_key,revision), FOREIGN KEY(source_key,revision) REFERENCES ah_news(source_key,revision)
);
CREATE INDEX IF NOT EXISTS ah_events_similarity ON ah_events(market,event_type,created_at DESC);
CREATE TABLE IF NOT EXISTS ah_event_checks (
 event_id bigint NOT NULL REFERENCES ah_events(id) ON DELETE CASCADE, stage text NOT NULL,
 due_at timestamptz NOT NULL, completed_at timestamptz, result jsonb, ai_review jsonb,
 review_provider text, review_model text, PRIMARY KEY(event_id,stage)
);
CREATE INDEX IF NOT EXISTS ah_event_checks_due ON ah_event_checks(due_at) WHERE completed_at IS NULL;

-- Localized static metadata is independent of auction observations and item history.
CREATE TABLE IF NOT EXISTS ah_item_metadata (
 region text NOT NULL, locale text NOT NULL, item_id integer NOT NULL,
 name text, last_attempt timestamptz NOT NULL, last_success timestamptz, status text NOT NULL,
 PRIMARY KEY(region,locale,item_id)
);

-- Additive, locale-specific display metadata; existing ah_snapshots and names stay intact.
CREATE TABLE IF NOT EXISTS ah_item_visual_metadata (
 region text NOT NULL, locale text NOT NULL, item_id integer NOT NULL,
 icon_url text, tooltip jsonb, last_attempt timestamptz NOT NULL,
 PRIMARY KEY(region,locale,item_id)
);

-- Quotes belong to a single market observation and a pinned recipe definition.
CREATE TABLE IF NOT EXISTS ah_recipe_quotes (
 snapshot_id bigint NOT NULL REFERENCES ah_snapshots(id) ON DELETE CASCADE,
 item_id integer NOT NULL, recipe_signature text NOT NULL, variants jsonb NOT NULL,
 PRIMARY KEY(snapshot_id,item_id)
);

-- Original posts and revisions remain intact; only novel statements enter a new AI analysis.
CREATE TABLE IF NOT EXISTS ah_news_deltas (
 source_key text NOT NULL, revision text NOT NULL, novel_body text NOT NULL,
 relations jsonb NOT NULL, PRIMARY KEY(source_key,revision),
 FOREIGN KEY(source_key,revision) REFERENCES ah_news(source_key,revision)
);
