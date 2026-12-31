CREATE TABLE source_case_field_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_case_id TEXT NOT NULL REFERENCES source_cases(id),
    reviewer TEXT NOT NULL,
    field_name TEXT NOT NULL,
    previous_value JSONB,
    next_value JSONB,
    supporting_quote TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX source_case_field_events_case_idx ON source_case_field_events (source_case_id);
