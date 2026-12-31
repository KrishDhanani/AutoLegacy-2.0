ALTER TABLE gaps ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'
    CHECK (origin IN ('manual', 'source_case'));
ALTER TABLE gaps DROP CONSTRAINT gaps_status_check;
ALTER TABLE gaps ADD CONSTRAINT gaps_status_check
    CHECK (status IN ('open', 'awaiting_clarification', 'awaiting_review', 'resolved', 'dismissed'));
ALTER TABLE gaps ADD COLUMN detection_reason TEXT;
ALTER TABLE gaps ADD COLUMN suggested_question TEXT;
CREATE UNIQUE INDEX gaps_one_source_case_detection
    ON gaps (source_case_id) WHERE origin = 'source_case';

CREATE TABLE source_case_gap_checks (
    source_case_id TEXT PRIMARY KEY REFERENCES source_cases(id) ON DELETE CASCADE,
    outcome TEXT NOT NULL CHECK (outcome IN ('gap', 'supported', 'skipped')),
    matched_knowledge_id TEXT REFERENCES knowledge_records(id) ON DELETE SET NULL,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX source_case_gap_checks_outcome_idx ON source_case_gap_checks (outcome);
