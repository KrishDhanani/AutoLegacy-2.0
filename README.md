# AutoLegacy 2.0

AutoLegacy is a local-first automotive knowledge demo. It captures expert interviews, reviews them before they enter search, and answers workshop questions with citations to approved records. Imported documents and complaints stay in a separate case intake so reviewers can inspect what each source actually says.

## What works today

- **Ask:** Search approved knowledge with BGE-M3 embeddings and a local Qwen model. Inspect cited records and contributors. The app can ask for clarification or decline when approved evidence is missing.
- **Experts and interviews:** Browse profiles, capture text or audio, review extracted fields, and approve or reject records before search can cite them.
- **Knowledge gaps:** Report missing knowledge or detect possible gaps from triaged automotive source cases. The dashboard counts workflow states and recurring topics; suggested follow-up questions lead to a source-linked interview and review. A source gap closes only when an approved interview from that case supports its problem, cause, and repair.
- **Case intake:** Import the F-150, MaintNorm, and NHTSA samples into PostgreSQL as unreviewed source cases. Upload local folders containing text, Markdown, CSV, JSON, or text-based PDFs. CSV imports support up to 1,000 rows per file and show background progress. The local model proposes fields with supporting quotes; a reviewer can correct fields and record a triage decision.
- **Uploaded files:** Browse and search stored folder copies on a separate page. Edit text files, replace files, or delete files, folders, and collections. A reviewer can mark all unreviewed cases from a finished, previously verified file as triaged in one action. Changes re-extract or remove derived database records. Original files on your computer are unaffected.
- **Source provenance:** An approved interview linked to an uploaded case can cite its file name and captured PDF page or section alongside the expert record.

Imported cases are **not approved answers**. The bundled experts and knowledge records are synthetic demonstration data; owner complaints and model-extracted fields do not establish a confirmed repair. The local demo uses reviewer names as audit labels and has no authentication.

## Run locally

Install Python 3, Node.js/npm, and Ollama on macOS. From the repository root:

```sh
./run-app.sh
```

The launcher creates the backend virtual environment, installs missing dependencies, starts Ollama if needed, downloads configured models if absent, and starts the backend and frontend. Open <http://127.0.0.1:5173>. Press Ctrl+C to stop them. Run `bash run-app.sh` if the script is not executable in your checkout.

The default `STORAGE_BACKEND=json` runs the interview and search demo. **Case intake and Uploaded files require PostgreSQL mode.** Follow [backend/DATABASE.md](backend/DATABASE.md) to create the database, import source cases, index approved knowledge, and set `STORAGE_BACKEND=postgres` in the ignored `backend/.env`. The launcher applies pending database migrations but does not import datasets automatically.

For separate backend and frontend processes, see [backend/README.md](backend/README.md) and [frontend/README.md](frontend/README.md).

## Verification

```sh
cd backend
.venv/bin/python -m pytest -q
.venv/bin/python -m evaluate
.venv/bin/python -m evaluate --store postgres  # after PostgreSQL setup and indexing
```

```sh
cd frontend
npm ci
npx tsc --noEmit
npm run build
```

The 50 labeled questions measure source retrieval and abstention on the small synthetic knowledge set. They do not grade generated answer wording or automotive correctness. PostgreSQL workflow tests need a separate test database; see [backend/DATABASE.md](backend/DATABASE.md). The [1.0 system test report](SYSTEM_TEST_REPORT.md) records the earlier baseline.

## What remains for 2.0

The common source-case format, folder intake, triage, and reviewed-knowledge boundary are in place. A first conservative gap detector now runs when a case is triaged; the dashboard can scan already triaged cases in batches. Detection quality still needs a labeled false-positive evaluation before large-scale use. Historical replay evaluation and expert-departure impact analysis remain. OCR for scanned PDFs and authenticated reviewer roles are also outstanding. See [DATASET_PLAN.md](DATASET_PLAN.md) for dataset provenance and [backend/DATABASE.md](backend/DATABASE.md) for database details.

## Project layout

| Path | Purpose |
| --- | --- |
| `backend/app/` | FastAPI, retrieval, interview capture, source intake, and storage |
| `backend/db/migrations/` | PostgreSQL schema migrations |
| `backend/data/knowledge_base.json` | Bundled synthetic knowledge for the JSON demo |
| `backend/evaluation/` | Labeled retrieval questions |
| `backend/tests/` | Backend tests |
| `frontend/src/` | React interface |
| [API_CONTRACT.md](API_CONTRACT.md) | HTTP endpoint documentation |
| [AUDIO_PIPELINE.md](AUDIO_PIPELINE.md) | Audio processing flow |

Downloaded datasets, local uploads, embeddings, model files, query logs, and environment files are ignored by Git. Queries are logged locally to `backend/data/query_history.jsonl` by default.

## Attribution

AutoLegacy 1.0 was developed with a team. This repository continues that work independently toward 2.0. The original frontend was imported from [Shreyasgowda6/AutoLegacy](https://github.com/Shreyasgowda6/AutoLegacy/tree/frontend) at commit `e5e3de2`.
