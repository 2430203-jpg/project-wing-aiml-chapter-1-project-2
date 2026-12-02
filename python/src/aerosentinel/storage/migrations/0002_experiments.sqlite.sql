CREATE TABLE IF NOT EXISTS experiment_documents (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS experiment_commands (
    run_id TEXT NOT NULL,
    id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (run_id, id)
);
CREATE TABLE IF NOT EXISTS experiment_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    sim_s REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS experiment_event_time ON experiment_events (run_id, sim_s, sequence);
CREATE INDEX IF NOT EXISTS experiment_event_kind_time
    ON experiment_events (run_id, json_extract(payload, '$.kind'), sim_s, sequence);
CREATE TABLE IF NOT EXISTS experiment_observations (
    run_id TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    available_sim_s REAL NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (run_id, observation_id)
);
CREATE INDEX IF NOT EXISTS experiment_observation_time
    ON experiment_observations (run_id, available_sim_s);
CREATE TABLE IF NOT EXISTS experiment_migrations (
    version INTEGER PRIMARY KEY
);
INSERT OR IGNORE INTO experiment_migrations VALUES (2);
