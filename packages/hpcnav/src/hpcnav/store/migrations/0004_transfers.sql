-- HPC Navigator store, version 4 (WP2.3): data transfers. A plan is stored first (nothing is
-- sent), starting it needs approval, and checking compares the copy with the source's manifest.
-- The manifest itself is a file next to the store (it can be large); events carry the progress.
CREATE TABLE transfers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    site        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    state       TEXT NOT NULL
                CHECK (state IN ('planned', 'waiting', 'started', 'running', 'done', 'failed',
                                 'declined')),
    route       TEXT NOT NULL,
    src         TEXT NOT NULL,
    dst         TEXT NOT NULL,
    agent       TEXT,
    plan        TEXT NOT NULL,                  -- JSON: steps, sizes, notes
    manifest    TEXT,                           -- path of the source's manifest, if any
    request_id  INTEGER REFERENCES approvals (id),
    result      TEXT                            -- JSON: the check's or the run's outcome
);
CREATE INDEX transfers_site ON transfers (site, id);
