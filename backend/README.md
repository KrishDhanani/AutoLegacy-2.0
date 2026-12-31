# AutoLegacy backend

The FastAPI backend stores structured automotive knowledge in JSON or PostgreSQL, retrieves approved records, and uses local Ollama models to produce answers with citations. It also handles expert profiles, interview extraction, review, knowledge gaps, and audio transcription.

The PostgreSQL 2.0 setup, import, and storage switch are described in [DATABASE.md](DATABASE.md). JSON remains the default storage mode until `STORAGE_BACKEND=postgres` is set locally.

## Setup

From `backend/`, with Ollama installed and running:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
ollama pull qwen3.5:9b
ollama pull bge-m3:latest
python -m uvicorn app.main:app --port 8000
```

Copy `.env.example` to `.env` to change model names, paths, retrieval settings, or allowed frontend origins. Relative data paths are resolved from `backend/`. The `.env` file is ignored by Git.

The terminal interface is available with `python -m app.cli`; enter `exit` to stop it. Run `python -m app.cli index` to explicitly rebuild the embedding cache.

## Data and retrieval

In the default JSON mode, `data/knowledge_base.json` is the active knowledge source. The bundled records are synthetic. New interviews are extracted as drafts, saved as pending records, and become searchable only after approval. `data/embeddings.json` is a generated cache that rebuilds when approved knowledge or the embedding model changes. PostgreSQL mode stores these records and vectors in the database; see [DATABASE.md](DATABASE.md).

By default, retrieval embeds the question with `bge-m3:latest`, ranks records by cosine distance, and sends relevant approved records to `qwen3.5:9b`. The answer includes source IDs. Unsupported questions can return “No information available.” The optional `hybrid` method combines dense and BM25 ranks; `QUERY_EXPANSION=llm` is experimental and off by default.

The local review queue records a reviewer name but has no user authentication or notifications. Gap reports support expert questions, reporter replies, notes, and resolution linked to approved knowledge. Use one backend process per data directory.

## Audio

Audio transcription runs locally with faster-whisper (`tiny` model by default). The first use may download the model into ignored `.models/`. Supported uploads are WAV, MP3, M4A, WebM, Ogg, and MP4, up to 25 MB and five minutes. Temporary audio is removed after processing. See [AUDIO_PIPELINE.md](../AUDIO_PIPELINE.md) for the processing flow.

## Evaluation and tests

From `backend/`:

```sh
python -m pytest -q
python -m evaluate
```

The 50 labeled questions in `evaluation/cases.json` measure known-case recall, correct abstentions, and exact source sets. This checks retrieval, not answer wording or diagnostic accuracy. To compare optional retrieval settings, use `python -m evaluate --method hybrid` or `python -m evaluate --expansion llm`. For generated answers and a manual evidence review file, use `python -m evaluate --answers`; add `--check-claims` for advisory quote matching. These commands write results under the ignored `evaluation/results/` directory.

The JSON tests use temporary files and fake Ollama replies. PostgreSQL workflow tests use an isolated schema and a fake Ollama; instructions are in [DATABASE.md](DATABASE.md). See [API_CONTRACT.md](../API_CONTRACT.md) for endpoints and [SYSTEM_TEST_REPORT.md](../SYSTEM_TEST_REPORT.md) for the 1.0 system check.
