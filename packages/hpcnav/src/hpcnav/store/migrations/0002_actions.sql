-- HPC Navigator store, version 2 (WP2.1): what hpcnav submitted, so later commands know it.
-- `hpcnav stop` acts without approval only on jobs the same agent app submitted through hpcnav,
-- `hpcnav extend` moves the time cap of jobs started under hpcnav-run, and `hpcnav rerun` starts
-- from the spec that ran. The spec is kept here, on this machine, never in an event: its env
-- values are the researcher's. Events carry what was done, with the values left out.
CREATE TABLE submissions (
    site           TEXT NOT NULL,
    job_id         TEXT NOT NULL,               -- the scheduler's id (some use the name)
    name           TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    agent          TEXT,                        -- the agent app, or NULL when a person typed it
    session        TEXT,
    reason         TEXT,
    request_id     INTEGER REFERENCES approvals (id),
    spec           TEXT NOT NULL,               -- JSON: the job spec as submitted (hpcnav-run included)
    gpus           REAL NOT NULL,
    expected_hours REAL NOT NULL,
    extended_hours REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (site, job_id)
);
CREATE INDEX submissions_name ON submissions (site, name);
CREATE INDEX submissions_time ON submissions (created_at);

ALTER TABLE approvals ADD COLUMN session TEXT;
ALTER TABLE approvals ADD COLUMN result TEXT;  -- JSON: what approving did (a job id, an error)
