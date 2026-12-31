ALTER TABLE source_cases
ADD COLUMN triaged_by TEXT,
ADD COLUMN triaged_at TIMESTAMPTZ,
ADD COLUMN triage_note TEXT NOT NULL DEFAULT '';

CREATE TABLE source_case_triage_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_case_id TEXT NOT NULL REFERENCES source_cases(id) ON DELETE CASCADE,
    previous_status TEXT NOT NULL,
    next_status TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX source_case_triage_events_case_idx
ON source_case_triage_events (source_case_id, created_at);

CREATE INDEX source_cases_browse_idx
ON source_cases (dataset_slug, triage_status, imported_at, id);
