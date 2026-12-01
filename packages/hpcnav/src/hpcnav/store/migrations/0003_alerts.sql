-- HPC Navigator store, version 3 (WP2.4): alerts. One open alert per (site, rule, subject): it
-- opens once its condition has held long enough (opened_at), and closes when it clears.
-- Each opening is also an alert.sent event; this table is what the in-app list shows.
CREATE TABLE alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    site        TEXT NOT NULL,
    rule        TEXT NOT NULL,
    subject     TEXT NOT NULL,                  -- a job id, "request:<id>", "allocation", ...
    first_seen  TEXT NOT NULL,                  -- when the condition began, as far as known
    opened_at   TEXT,                           -- NULL while it waits for the rule's minimum age
    closed_at   TEXT,
    title       TEXT NOT NULL,
    severity    TEXT NOT NULL CHECK (severity IN ('info', 'warn', 'bad')),
    link        TEXT NOT NULL,                  -- the dashboard page that explains it
    gpu_hours   REAL NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX alerts_one_open ON alerts (site, rule, subject) WHERE closed_at IS NULL;
CREATE INDEX alerts_site ON alerts (site, closed_at);
