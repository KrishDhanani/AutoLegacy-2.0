# Dataset preparation for AutoLegacy 2.0

Keep external case inputs separate from approved knowledge. A complaint, short work order, or generated dialogue does not by itself establish a confirmed repair.

| Source | Current state | Intended role | Provenance |
| --- | --- | --- | --- |
| [F-150 sample](https://huggingface.co/datasets/CJJones/F150_Truck_Repair_LLM_Synthetic_Training_Data_Sample) | Downloaded and imported as 30 unreviewed variation blocks | Synthetic dialogue experiments after cleaning | Generated sample; dataset page lists CC BY-SA 4.0 |
| [MaintNorm](https://huggingface.co/datasets/nlp-tlp/MaintNorm) | Train, validation, and test combined files imported as 12,000 unreviewed cases | Noisy industrial-note normalization and missing-field tests | Mining work-order snippets, masked; dataset page lists MIT |
| [NHTSA complaints](https://www.nhtsa.gov/nhtsa-datasets-and-apis) | 2025–2026 file downloaded; first 1,000 vehicle complaints imported as unreviewed cases | Real automotive problem descriptions | Owner complaints, not verified diagnoses |

## Local F-150 sample audit

- File size: 126,918 bytes; SHA-256: `90dcceebe275053687a378154b797477fc7f73de3be9ae22d57ad6651c66f22f`.
- 30 `VARIATION` blocks with 300 `Input` and 300 `Output` lines, but only 198 distinct input lines.
- The file is plain text. It has no structured `root_cause`, `resolution`, or `diagnostic_code` fields, despite those fields being described on the dataset card.
- The steps within a variation should not be assumed to be one continuous repair history. Review each candidate example manually before creating a labelled case.
- The file is not connected to `knowledge_base.json` or search.

## Import rule for 2.0

The separate case store records the dataset, source URL, source record ID, data type (`synthetic_dialogue`, `technician_note`, or `owner_complaint`), original text, and triage status. Reviewers can inspect and triage cases on the Case intake page, with a recorded name, note, and audit event. A conservative gap check runs after automotive case triage; existing triaged cases can be scanned from the dashboard. Detection quality still needs a labeled false-positive evaluation. Keep diagnosis and repair fields empty unless the source explicitly states them and a reviewer accepts them. A triaged source case is still not approved knowledge. Only separately approved knowledge records enter search.

The first generic folder intake path now adds `company_document` collections. It reads supported local files, runs source-backed extraction with Ollama, and records the original path, content hash, and field quotes. The reviewer can correct a field using an exact source quote. Each text/PDF section or CSV/JSON row becomes one proposed case; splitting multiple incidents inside one section, OCR, and large asynchronous imports remain future work. No folder-uploaded case enters approved search automatically.

That separate PostgreSQL store now exists. All three sources use a shared `extracted_fields` format with subject, reported problem, conditions, tests, observed results, confirmed cause, repair, and missing fields. The importers only fill details explicit in each source. F-150 variation blocks are not assumed to be one repair history. MaintNorm is industrial rather than automotive data. NHTSA's first batch is deliberately limited to 1,000 vehicle complaints while the review process is evaluated; `python -m app.db import-nhtsa --limit 0` can stream the full file later.
