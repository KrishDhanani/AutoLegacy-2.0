CREATE TABLE intake_jobs (
    id TEXT PRIMARY KEY,
    ingested_file_id TEXT NOT NULL REFERENCES ingested_files(id) ON DELETE CASCADE,
    content_sha256 TEXT NOT NULL,
    total_units INTEGER NOT NULL CHECK (total_units BETWEEN 1 AND 1000),
    completed_units INTEGER NOT NULL DEFAULT 0 CHECK (completed_units >= 0),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'complete', 'failed')),
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (completed_units <= total_units)
);
CREATE INDEX intake_jobs_status_idx ON intake_jobs (status, created_at);
CREATE UNIQUE INDEX intake_jobs_active_file_idx ON intake_jobs (ingested_file_id)
    WHERE status IN ('queued', 'running');
