# Dataset preparation for AutoLegacy 2.0

Keep external case inputs separate from approved knowledge. A complaint, short work order, or generated dialogue does not by itself establish a confirmed repair.

| Source | Current state | Intended role | Provenance |
| --- | --- | --- | --- |
| [F-150 sample](https://huggingface.co/datasets/CJJones/F150_Truck_Repair_LLM_Synthetic_Training_Data_Sample) | Downloaded to `backend/data/F150_Vehicle_Repair_Samples.txt` | Synthetic dialogue experiments after cleaning | Generated sample; dataset page lists CC BY-SA 4.0 |
| [MaintNorm](https://huggingface.co/datasets/nlp-tlp/MaintNorm) | Not downloaded | Real technician-note extraction test | Mining work-order snippets, masked; dataset page lists MIT |
| [NHTSA complaints](https://www.nhtsa.gov/nhtsa-datasets-and-apis) | Not downloaded | Real automotive problem descriptions | Owner complaints, not verified diagnoses |

## Local F-150 sample audit

- File size: 126,918 bytes; SHA-256: `90dcceebe275053687a378154b797477fc7f73de3be9ae22d57ad6651c66f22f`.
- 30 `VARIATION` blocks with 300 `Input` and 300 `Output` lines, but only 198 distinct input lines.
- The file is plain text. It has no structured `root_cause`, `resolution`, or `diagnostic_code` fields, despite those fields being described on the dataset card.
- The steps within a variation should not be assumed to be one continuous repair history. Review each candidate example manually before creating a labelled case.
- The file is not connected to `knowledge_base.json` or search.

## Import rule for 2.0

First create a separate case table with `source_dataset`, `source_url`, `source_record_id`, `data_type` (`synthetic_dialogue`, `technician_note`, or `owner_complaint`), original text, and review status. Deduplicate and inspect the records. Keep diagnosis and repair fields empty unless the source explicitly states them and a reviewer accepts them. Only reviewed knowledge records may enter the searchable knowledge base.
