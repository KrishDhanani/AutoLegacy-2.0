ALTER TABLE source_cases ADD COLUMN triaged_expert_id TEXT REFERENCES experts(id) ON DELETE SET NULL;
ALTER TABLE source_case_triage_events ADD COLUMN reviewer_expert_id TEXT REFERENCES experts(id) ON DELETE SET NULL;
ALTER TABLE source_case_field_events ADD COLUMN reviewer_expert_id TEXT REFERENCES experts(id) ON DELETE SET NULL;
