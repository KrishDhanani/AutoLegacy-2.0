ALTER TABLE datasets DROP CONSTRAINT datasets_data_type_check;
ALTER TABLE datasets ADD CONSTRAINT datasets_data_type_check
    CHECK (data_type IN ('synthetic_dialogue', 'technician_note', 'owner_complaint',
                        'demo_knowledge', 'company_document'));

CREATE TABLE ingested_files (
    id TEXT PRIMARY KEY,
    dataset_slug TEXT NOT NULL REFERENCES datasets(slug),
    relative_path TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    file_type TEXT NOT NULL,
    text_content TEXT NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (dataset_slug, relative_path)
);

ALTER TABLE source_cases ADD COLUMN ingested_file_id TEXT REFERENCES ingested_files(id);
CREATE INDEX source_cases_ingested_file_idx ON source_cases (ingested_file_id);
