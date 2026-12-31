# AutoLegacy backend

The FastAPI backend captures and reviews expert knowledge, retrieves approved records, and uses local Ollama models to prepare cited answers. It also transcribes audio and, in PostgreSQL mode, imports and triages source cases from datasets or uploaded company documents.

## Start the API

From `backend/`, with Ollama installed and running:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
ollama pull qwen3.5:9b
ollama pull bge-m3:latest
python -m uvicorn app.main:app --port 8000
```

The API is at <http://127.0.0.1:8000>; its interactive documentation is at <http://127.0.0.1:8000/docs>. Copy `.env.example` to `.env` to change models, paths, retrieval options, CORS origins, or storage mode. Relative paths resolve from `backend/`, and `.env` is ignored by Git. The repository-root `./run-app.sh` starts the API and frontend together.

## Storage and review boundary

`STORAGE_BACKEND=json` is the default. It uses bundled synthetic knowledge in `data/knowledge_base.json` and a generated `data/embeddings.json` cache. New interviews begin as drafts, are submitted for review, and enter search only after approval.

`STORAGE_BACKEND=postgres` enables PostgreSQL source cases, file collections, triage events, and pgvector retrieval. Set up and import data using [DATABASE.md](DATABASE.md) **before** switching. Imported owner complaints, industrial notes, and synthetic dialogue stay separate from approved knowledge. Triaging a source case does not approve an answer. A follow-up expert interview requires its own review and approval.

Triaging an automotive case also checks for a possible gap against approved records. The Gap page can scan earlier triaged cases 25 at a time, show a question for the next missing detail, and track open, clarification, review, and resolved states. An approved interview linked to the same source case can resolve its gap only when it documents a matching problem, confirmed cause, and repair. Model-based matching is advisory; the reviewer remains responsible for approving the interview.

Folder intake accepts `.txt`, `.md`, `.csv`, `.json`, and text-based `.pdf` files up to 2 MB each. CSV uploads support 1,000 rows per file and run in the background with row progress; other files allow 25 sections. It stores a copy, original text, relative path, source location, extracted fields, and supporting quotes. A text/PDF section or CSV/JSON row becomes one proposed case; a section containing multiple incidents needs manual review. For a previously verified file, a reviewer can bulk mark its unreviewed cases triaged after extraction finishes. This action records each case decision and does not approve any knowledge for search. Scanned PDFs require OCR, which is not yet included. Edits and replacements re-extract cases; deleting an upload removes its derived database records and links. Source-field corrections require an exact quote from the stored source. See [DATABASE.md](DATABASE.md) for deletion and import details.

## Search and citations

By default, the backend embeds approved records and questions with `bge-m3:latest`, ranks them by cosine distance, and passes relevant records to `qwen3.5:9b`. It validates source IDs and can ask for clarification or abstain when evidence is insufficient. PostgreSQL mode uses pgvector and can propose a fuzzy match when normal retrieval finds no source. The optional JSON `hybrid` method combines dense and BM25 ranking; `QUERY_EXPANSION=llm` is experimental and off by default. PostgreSQL currently supports dense retrieval with expansion off.

Citations identify approved records and their expert contributor. When an approved interview is linked to an uploaded source case, the response can also include the file name and recorded page or section. A file citation does not turn an unreviewed complaint into a confirmed diagnosis.

The terminal interface is available with `python -m app.cli`; enter `exit` to stop it. Run `python -m app.cli index` to rebuild the JSON embedding cache. PostgreSQL import and index commands are in [DATABASE.md](DATABASE.md).

## Audio

Transcription runs locally with faster-whisper (`tiny` by default). First use may download the model into ignored `.models/`. Supported uploads are WAV, MP3, M4A, WebM, Ogg, and MP4, up to 25 MB and five minutes. Temporary audio is removed after processing. See [AUDIO_PIPELINE.md](../AUDIO_PIPELINE.md).

## Checks

```sh
python -m pytest -q
python -m evaluate
python -m evaluate --store postgres  # after PostgreSQL setup and indexing
```

The 50 labeled questions measure known-case retrieval, correct abstentions, and exact source sets; they do not establish generated answer or repair accuracy. JSON tests use temporary files and fake model replies. PostgreSQL workflow tests need a separate test database as described in [DATABASE.md](DATABASE.md). For generated answers and a manual evidence review file, use `python -m evaluate --answers`; add `--check-claims` for advisory quote matching. Results go to ignored `evaluation/results/`.

See [API_CONTRACT.md](../API_CONTRACT.md) for endpoints and [SYSTEM_TEST_REPORT.md](../SYSTEM_TEST_REPORT.md) for the 1.0 baseline.
