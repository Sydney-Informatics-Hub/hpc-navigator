-- HPC Navigator store, version 5: queued transfers. An approved transfer may wait for a job to
-- finish (`hpcnav move start ID --after JOB`): it is 'queued' until then. SQLite can't change a
-- CHECK constraint in place, so the table is copied into one with the new state.
CREATE TABLE transfers_v5 (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    site        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    state       TEXT NOT NULL
                CHECK (state IN ('planned', 'waiting', 'queued', 'started', 'running', 'done',
                                 'failed', 'declined')),
    route       TEXT NOT NULL,
    src         TEXT NOT NULL,
    dst         TEXT NOT NULL,
    agent       TEXT,
    plan        TEXT NOT NULL,                  -- JSON: steps, sizes, notes, the job it waits for
    manifest    TEXT,                           -- path of the source's manifest, if any
    request_id  INTEGER REFERENCES approvals (id),
    result      TEXT                            -- JSON: the check's or the run's outcome
);
INSERT INTO transfers_v5 SELECT * FROM transfers;
DROP TABLE transfers;
ALTER TABLE transfers_v5 RENAME TO transfers;
CREATE INDEX transfers_site ON transfers (site, id);
