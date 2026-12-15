CREATE TABLE worker_jobs (
    name TEXT PRIMARY KEY,
    token TEXT NOT NULL,
    lease_until BIGINT NOT NULL,
    next_run BIGINT NOT NULL,
    failures BIGINT NOT NULL,
    last_started BIGINT NOT NULL,
    last_success BIGINT NOT NULL,
    heartbeat BIGINT NOT NULL
);
