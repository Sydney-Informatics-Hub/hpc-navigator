-- HPC Navigator store, version 1. SQLite in WAL mode, on local disk only (never on the PVC).
-- The JSONL event files on shared storage are the source of truth for in-job events; this store
-- can always be rebuilt from them (hpcnav store rebuild --from DIR).

CREATE TABLE events (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    id           TEXT NOT NULL UNIQUE,          -- UUIDv7 from the writer; ingest is idempotent on it
    time         TEXT NOT NULL,
    site         TEXT NOT NULL,
    project      TEXT,
    user         TEXT,
    source       TEXT NOT NULL,
    kind         TEXT NOT NULL,
    subject_type TEXT,
    subject_id   TEXT,
    subject_name TEXT,
    severity     TEXT NOT NULL,
    body         TEXT NOT NULL,                 -- the whole event as JSON, unknown fields included
    ingested_at  TEXT NOT NULL
);
CREATE INDEX events_site_time ON events (site, time);
CREATE INDEX events_kind_time ON events (kind, time);
CREATE INDEX events_subject ON events (site, subject_id);

-- Append-only: rows are never changed. Only retention removes old rows.
CREATE TRIGGER events_append_only BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

-- Current state of each job, materialised from events; rebuilt by replaying them.
CREATE TABLE workloads (
    site        TEXT NOT NULL,
    job_id      TEXT NOT NULL,                  -- the scheduler's job id, or the name if no id
    name        TEXT,
    project     TEXT,
    user        TEXT,
    state       TEXT,
    state_time  TEXT,
    plain       TEXT,
    raw_state   TEXT,
    node        TEXT,
    restarts    INTEGER NOT NULL DEFAULT 0,
    waiting     TEXT,                           -- JSON: latest job.waiting payload with its time
    progress    TEXT,                           -- JSON: latest progress
    checkpoint  TEXT,                           -- JSON: latest checkpoint.saved
    metrics     TEXT,                           -- JSON: latest job.metrics
    verdict     TEXT,                           -- JSON: latest job.verdict
    exit        TEXT,                           -- JSON: job.exit
    guard       TEXT,                           -- JSON: latest job.guard
    record      TEXT,                           -- JSON: job.record
    first_seen  TEXT NOT NULL,
    last_event  TEXT NOT NULL,
    PRIMARY KEY (site, job_id)
);

-- How far each JSONL file has been read, per site.
CREATE TABLE ingest_offsets (
    site       TEXT NOT NULL,
    path       TEXT NOT NULL,
    read_to    INTEGER NOT NULL,                -- byte offset after the last complete line read
    size       INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (site, path)
);

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,                   -- JSON
    updated_at TEXT NOT NULL
);

-- Approval requests (used from Stage 2, WP2.2). Approving submits the stored spec, never a new one.
CREATE TABLE approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    site        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('requested', 'approved', 'declined', 'expired')),
    command     TEXT NOT NULL,
    agent       TEXT,
    reason      TEXT,
    spec        TEXT NOT NULL,                  -- JSON: the stored request
    gpus        REAL NOT NULL,
    gpu_hours   REAL NOT NULL,
    summary     TEXT NOT NULL,
    decided_at  TEXT,
    decided_by  TEXT,
    via         TEXT CHECK (via IS NULL OR via IN ('chat', 'system-dialog', 'dashboard'))
);
