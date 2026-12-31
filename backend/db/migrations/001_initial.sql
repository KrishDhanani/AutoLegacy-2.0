CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE datasets (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_url TEXT,
    data_type TEXT NOT NULL CHECK (data_type IN ('synthetic_dialogue', 'technician_note', 'owner_complaint', 'demo_knowledge')),
    license_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Imported material is evidence to inspect; it is not automatically answerable knowledge.
CREATE TABLE source_cases (
    id TEXT PRIMARY KEY,
    dataset_slug TEXT NOT NULL REFERENCES datasets(slug),
    source_record_id TEXT NOT NULL,
    source_url TEXT,
    raw_text TEXT NOT NULL,
    extracted_fields JSONB NOT NULL DEFAULT '{}'::jsonb,
    triage_status TEXT NOT NULL DEFAULT 'unreviewed'
        CHECK (triage_status IN ('unreviewed', 'needs_review', 'reviewed', 'rejected')),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (dataset_slug, source_record_id)
);
CREATE INDEX source_cases_dataset_idx ON source_cases (dataset_slug);
CREATE INDEX source_cases_triage_idx ON source_cases (triage_status);

CREATE TABLE experts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    specialty TEXT NOT NULL,
    experience_years INTEGER NOT NULL CHECK (experience_years BETWEEN 0 AND 80),
    bio TEXT NOT NULL,
    synthetic BOOLEAN NOT NULL,
    photo TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE knowledge_records (
    id TEXT PRIMARY KEY,
    source_case_id TEXT REFERENCES source_cases(id),
    expert_id TEXT REFERENCES experts(id),
    problem TEXT NOT NULL,
    content JSONB NOT NULL,
    original_transcript TEXT,
    provenance_kind TEXT NOT NULL CHECK (provenance_kind IN ('synthetic', 'real')),
    review_status TEXT NOT NULL CHECK (review_status IN ('pending', 'approved', 'rejected')),
    reviewed_by TEXT,
    reviewed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX knowledge_records_review_idx ON knowledge_records (review_status);
CREATE INDEX knowledge_records_source_case_idx ON knowledge_records (source_case_id);

-- A passage keeps its parent record ID so a future answer can cite the record.
-- BGE-M3's current local embedding output is 1024 dimensions.
CREATE TABLE knowledge_passages (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    knowledge_record_id TEXT NOT NULL REFERENCES knowledge_records(id) ON DELETE CASCADE,
    section_key TEXT NOT NULL,
    passage_text TEXT NOT NULL,
    embedding vector(1024),
    embedding_model TEXT,
    content_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (knowledge_record_id, section_key, content_hash)
);
CREATE INDEX knowledge_passages_record_idx ON knowledge_passages (knowledge_record_id);

CREATE VIEW approved_search_passages AS
SELECT p.id, p.knowledge_record_id, p.section_key, p.passage_text,
       p.embedding, p.embedding_model, k.problem, k.provenance_kind
FROM knowledge_passages AS p
JOIN knowledge_records AS k ON k.id = p.knowledge_record_id
WHERE k.review_status = 'approved' AND p.embedding IS NOT NULL;

CREATE TABLE review_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    knowledge_record_id TEXT NOT NULL REFERENCES knowledge_records(id),
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    reviewer TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE gaps (
    id TEXT PRIMARY KEY,
    source_case_id TEXT REFERENCES source_cases(id),
    topic TEXT NOT NULL,
    details TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'awaiting_clarification', 'awaiting_review', 'resolved')),
    linked_knowledge_id TEXT REFERENCES knowledge_records(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (status <> 'resolved' OR linked_knowledge_id IS NOT NULL)
);
CREATE INDEX gaps_status_idx ON gaps (status);
CREATE INDEX gaps_source_case_idx ON gaps (source_case_id);

CREATE TABLE gap_messages (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    gap_id TEXT NOT NULL REFERENCES gaps(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('expert', 'reporter')),
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX gap_messages_gap_idx ON gap_messages (gap_id, created_at);

-- A resolved gap must point to a record that passed review.
CREATE FUNCTION check_gap_resolution() RETURNS trigger AS $$
BEGIN
    IF NEW.status = 'resolved' AND NOT EXISTS (
        SELECT 1 FROM knowledge_records
        WHERE id = NEW.linked_knowledge_id AND review_status = 'approved'
    ) THEN
        RAISE EXCEPTION 'A resolved gap must link to approved knowledge';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER gaps_require_approved_knowledge
BEFORE INSERT OR UPDATE OF status, linked_knowledge_id ON gaps
FOR EACH ROW EXECUTE FUNCTION check_gap_resolution();

CREATE FUNCTION prevent_unapproving_linked_knowledge() RETURNS trigger AS $$
BEGIN
    IF OLD.review_status = 'approved' AND NEW.review_status <> 'approved'
       AND EXISTS (
           SELECT 1 FROM gaps
           WHERE linked_knowledge_id = NEW.id AND status = 'resolved'
       ) THEN
        RAISE EXCEPTION 'This knowledge resolves a gap; reopen the gap before removing approval';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER linked_knowledge_keeps_approval
BEFORE UPDATE OF review_status ON knowledge_records
FOR EACH ROW EXECUTE FUNCTION prevent_unapproving_linked_knowledge();
