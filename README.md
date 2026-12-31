# AutoLegacy

AutoLegacy is a local automotive knowledge demo. It captures workshop interviews, extracts reviewable case records, and answers questions from approved records with source references. When evidence is missing, users can report a knowledge gap and work through clarification and review.

The current application builds on the improved **1.0 baseline** for AutoLegacy 2.0. PostgreSQL holds F-150, MaintNorm, and an initial NHTSA complaint batch in a common source-case format. The **Case intake** page accepts local folders of text, Markdown, CSV, JSON, and text-based PDFs, then links to a separate **Uploaded files** page where users can inspect folders, edit or replace files, and delete uploads together with their derived database records. The local model proposes fields with source quotes; a reviewer can correct and triage them, then link an automotive case to a separate expert interview. Approved answer citations show the related uploaded file and captured PDF page or section when one exists. Imported cases are not part of live search; the remaining gap-analysis work is described in [DATASET_PLAN.md](DATASET_PLAN.md).

## Features

- Ask questions against approved JSON records using BGE-M3 embeddings and a local Qwen model.
- Inspect the records cited by an answer; unsupported questions can be declined.
- Capture an expert interview as text or audio, then review and edit the extracted fields.
- Approve or reject submitted records before they become searchable.
- Report knowledge gaps, request clarification, and resolve a gap by linking approved knowledge.
- Add expert profiles to the local directory.

The bundled expert profiles and knowledge records are synthetic demonstration data. This application does not provide verified repair advice.

## Run locally

On macOS, install Python 3, Node.js/npm, and Ollama. From the repository root:

```sh
bash run-app.sh
```

The launcher creates a Python environment, installs missing dependencies, checks the configured Ollama models, and starts the backend and frontend. Model downloads may take time on the first run. Open <http://127.0.0.1:5173> and press Ctrl+C in the terminal to stop the app.

For separate services, create the Python environment and install dependencies first:

```sh
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
ollama pull qwen3.5:9b
ollama pull bge-m3:latest
python -m uvicorn app.main:app --port 8000
```

In a second terminal:

```sh
cd frontend
npm ci
npm run dev
```

Ollama must be running for search answers and interview extraction. The backend also has a terminal interface: from `backend/`, run `python -m app.cli`.

## Project layout

| Path | Purpose |
| --- | --- |
| `backend/app/` | FastAPI endpoints, RAG retrieval, interview capture, and storage |
| `backend/data/knowledge_base.json` | Bundled synthetic knowledge used by search |
| `backend/evaluation/` | Labeled retrieval cases |
| `backend/tests/` | Backend tests |
| `frontend/src/` | React interface |
| `API_CONTRACT.md` | HTTP endpoint documentation |
| `AUDIO_PIPELINE.md` | Audio capture and transcription flow |

Generated embeddings, local feedback, query logs, uploaded audio, and model files are ignored by Git. Search queries are written to the local ignored `backend/data/query_history.jsonl` for debugging.

## Verification

```sh
cd backend
.venv/bin/python -m pytest -q
.venv/bin/python -m evaluate
```

```sh
cd frontend
npm run build
npx tsc --noEmit
```

The evaluation scores source retrieval on synthetic cases; it does not establish that generated answers are mechanically correct. See [SYSTEM_TEST_REPORT.md](SYSTEM_TEST_REPORT.md) for the 1.0 baseline and its limits.

## Project history

AutoLegacy 1.0 was developed with a team. This repository is an independent continuation toward 2.0, with credit for the earlier work retained. The original frontend was imported from [Shreyasgowda6/AutoLegacy](https://github.com/Shreyasgowda6/AutoLegacy/tree/frontend) at commit `e5e3de2`. New 2.0 work should be identified separately from the team-built baseline.
