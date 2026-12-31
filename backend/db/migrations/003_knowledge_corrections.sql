-- Preserve the prior structured record whenever approved knowledge is corrected.
CREATE TABLE knowledge_corrections (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    knowledge_record_id TEXT NOT NULL REFERENCES knowledge_records(id),
    previous_content JSONB NOT NULL,
    corrected_content JSONB NOT NULL,
    reason TEXT NOT NULL,
    corrected_by TEXT NOT NULL,
    corrected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX knowledge_corrections_record_idx
    ON knowledge_corrections (knowledge_record_id, corrected_at);
