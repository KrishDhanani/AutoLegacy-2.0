# AutoLegacy 2.0 database foundation

The 1.0 JSON files remain available. PostgreSQL holds the 2.0 data and retrieval path when `STORAGE_BACKEND=postgres` is selected.

## The pieces

- **PostgreSQL** stores relationships, review states, and provenance. A foreign key keeps a passage tied to the knowledge record it came from.
- **pgvector** stores 1,024-number BGE-M3 embeddings in `knowledge_passages`. BGE-M3 creates the numbers; pgvector searches them. Qwen uses retrieved evidence to write an answer.
- **pg_trgm** compares misspelled question terms with terms observed in approved cases. If semantic search and fuzzy matching agree on one plausible case, the app asks the user to confirm it before answering. A declined or unmatched suggestion has no citation.
- **JSONB** holds dataset-specific extracted fields without requiring a new column for every source format.
- **Migrations** are numbered SQL files in `db/migrations/`. `schema_migrations` records their hashes, so an applied migration cannot be silently edited or rerun.

`source_cases` holds imported material, including potentially unverified owner complaints. `knowledge_records` holds structured cases that can be reviewed. Only approved records with an embedded passage appear in `approved_search_passages`. Imported cases cannot appear there automatically. A resolved gap must link to approved knowledge.

## Run locally on macOS with Homebrew

From the project root:

```sh
brew install postgresql@18 pgvector
brew services start postgresql@18
/opt/homebrew/opt/postgresql@18/bin/createdb autolegacy
cd backend
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.db migrate
python -m app.db import-demo
python -m app.db import-f150
python -m app.db import-maintnorm
python -m app.db import-nhtsa --limit 1000
python -m app.db import-local
python -m app.db index
python -m app.db status
python -m app.db source-cases --dataset nhtsa-complaints-2025-2026 --limit 10
python -m app.db source-case nhtsa-2052311
python -m app.db search "What caused the Ford Focus rough idle?"
python -m evaluate --store postgres
```

`createdb` is needed once. If it says the database already exists, continue. The default `DATABASE_URL=postgresql:///autolegacy` connects to the local Unix socket using your macOS username. Set `DATABASE_URL` in the ignored `backend/.env` for another host, database, or user. Do not commit credentials.

`import-demo` copies only the 10 synthetic experts and 11 synthetic knowledge records committed with 1.0. It is safe to rerun: existing IDs are skipped. It does not import private local files or the downloaded F-150 dataset. The 1.0 embeddings cache is not copied.

`import-f150` separately reads the ignored `backend/data/F150_Vehicle_Repair_Samples.txt` file. It imports each complete variation as an **unreviewed source case** with a stable ID based on block order, retaining the printed variation number as metadata. The file reuses variation numbers across three groups. A rerun skips identical cases and fails if an existing ID has changed text. Use `--file /path/to/samples.txt` if your copy is elsewhere. The sample file's header says “10,000” variations, but the local file contains 30 complete variation blocks; the importer counts blocks rather than trusting that header.

`import-maintnorm` reads `train_combined.norm`, `val_combined.norm`, and `test_combined.norm` from `backend/data/` (or `--dataset-dir`). It retains token annotations and normalization text as 12,000 unreviewed source cases. These are mining maintenance notes, not automotive diagnoses. `import-nhtsa` streams the local `COMPLAINTS_RECEIVED_2025-2026.txt`, importing up to 1,000 vehicle complaints by default; `--limit 0` processes all eligible rows. Only the complaint description, vehicle details, component, received date, and reference IDs are retained. The other flat-file columns, including VIN and operator name, are not imported. The narrative itself may still contain personal details, so keep the local database private. Reimporting unchanged cases is safe; a changed source record stops the import for review.

All three imported sources have the same case fields: subject, reported problem, conditions, tests, observed results, confirmed cause, repair, and an explicit list of missing fields. `source-cases` and `source-case` inspect these records in the terminal. They remain unreviewed and outside `approved_search_passages`; importing does not create answers or resolve gaps.

Open **Case intake** at `http://127.0.0.1:5173/#intake` to filter and inspect those records. A reviewer can mark a case **Needs expert detail**, **Triaged**, or **Rejected**, selecting an interview expert and adding a note. Each change is recorded in `source_case_triage_events` with the expert ID and a name snapshot. These are source-triage decisions, not knowledge approvals. For automotive source cases that have been triaged, the page can start a linked follow-up interview. The interview transcript supplies the new facts; the imported source is provenance, not input to extraction. The resulting knowledge record remains pending until the normal review approves it. MaintNorm industrial notes cannot be linked to automotive interviews.

Case intake accepts nested folders or files as a named local collection and links to the separate **Uploaded files** page at `http://127.0.0.1:5173/#uploads`. Supported inputs are UTF-8 `.txt` and `.md`, row-oriented `.csv`, JSON objects or arrays, and PDFs with selectable text. Each uploaded file is limited to 2 MB. CSV uploads allow 1,000 rows; other files allow 25 sections. CSV extraction runs in the background, records each completed row, and resumes unfinished jobs after a backend restart. The Case intake page shows row progress, including after returning to the page. A failed job can be retried by uploading the same file again. A text/PDF section and each CSV/JSON row become one proposed source case, so a section containing multiple incidents needs manual separation before it can become reliable knowledge. PDF sections retain their page number. The local Ollama model proposes fields and supporting quotes; unsupported quotes are discarded. It distinguishes a reported diagnosis and recommended repair from a confirmed cause and completed repair. The original source and relative path remain available in Case intake. Unchanged files are skipped by content hash. A routine reimport stops if a changed file has been corrected, triaged, or linked. Uploaded files lets a user deliberately edit text, replace a file, or delete files, folders, and collections. These actions remove all cases and approved knowledge derived from the affected files, plus their review events, search passages, and linked gaps. Replacement then creates new unreviewed cases; it does not restore prior approvals. Files cannot be edited or deleted while their CSV extraction is running. Reviewer field corrections require an exact source quote and are recorded in `source_case_field_events`. Search citations for an approved interview linked to an uploaded case show the related file name and its recorded page or section; the uploaded file alone is not evidence that a repair was confirmed. Scanned PDFs require OCR, which is not yet included. The local demo has no authentication; keep company documents on a private local deployment.

The locally supplied `data/dataset_with_expert_solutions.csv` contains 508 rows. Its original service data came from the [Kaggle vehicle service dataset](https://www.kaggle.com/datasets/neerugattivikram/vehicle-service-and-repair-dataset-for-analysis); expert details and solutions were added with Claude and are synthetic. The CSV is ignored by Git. It was imported into a separate unreviewed collection, and its source metadata records that distinction. CSV header roles are mapped once by the local model, then explicit cell values provide grounded problem, manufacturer, and completed-solution fields for each row.

After a file finishes importing, **Mark all unreviewed cases triaged** is available in Case intake and on its Uploaded files detail. The reviewer selects an interview expert, explains how the file was verified, and confirms the file-level decision. The endpoint checks the file hash, updates only unreviewed cases, preserves earlier needs-detail or rejection decisions, and writes one `source_case_triage_events` row per changed case. It does not create approved knowledge or make these cases searchable as answers. A file being extracted or one whose extraction failed must finish successfully before bulk triage.

`index` embeds each approved case with the locally installed BGE-M3 model and writes its 1,024-number vector to pgvector. It skips passages whose text and model have not changed. For the small cases, one record is one passage, matching 1.0's embedding unit. The 30 unreviewed F-150 conversations are excluded. `search` prints candidate record IDs and cosine distances; it does not generate an answer. `evaluate --store postgres` runs the labeled source-retrieval checks against this path.

`import-local` copies the ignored `knowledge_base.local.json` (when present), the configured experts JSON, and the configured feedback JSON. It preserves pending or approved knowledge, gap statuses, and clarification messages. It updates a bundled record only when the database still holds the bundled baseline; conflicting newer database edits stop the import. Re-running an unchanged import adds nothing. Run `index` afterward so newly imported approved records become searchable.

## Use PostgreSQL for the app workflow

Set `STORAGE_BACKEND=postgres` in the ignored `backend/.env`, then restart `./run-app.sh` from the project root. On a Homebrew Mac, the launcher starts PostgreSQL when needed and applies pending migrations. In this mode, expert creation, interview drafts and saves, review decisions, feedback, and gap messages use PostgreSQL. Approval embeds the reviewed record and writes its search passage in the same transaction as the decision and review event. An embedding failure leaves the interview pending. The terminal CLI uses the selected storage mode too. The app still allows switching back to JSON by setting `STORAGE_BACKEND=json`, but changes made in PostgreSQL are not copied back to JSON.

The live PostgreSQL retrieval path currently supports `RETRIEVAL_METHOD=dense` and `QUERY_EXPANSION=off`. Fuzzy recovery runs only when normal retrieval finds no source. It uses vocabulary from approved cases; it does not fetch external answers or make an unreviewed case searchable. Run the labeled evaluation after each import; the scores check source retrieval, not answer accuracy.

For the isolated PostgreSQL workflow tests, use a test database URL. The tests create and remove their own schema:

```sh
AUTOLEGACY_TEST_DATABASE_URL=postgresql:///autolegacy python -m pytest -q tests/test_postgres_workflow.py
```

## Next database steps

1. Evaluate the new conservative gap detector over labeled triaged cases, including false positives and missed gaps. A complaint remains an unverified report unless an expert establishes a cause and repair. Single-case triage checks automatically; the Gap page scans previously triaged automotive cases in batches and stores each check in `source_case_gap_checks`. Detected gaps retain a source-case link and targeted question. Approval closes a source gap only for a matching, source-linked interview with a confirmed cause and repair.
2. Expand the evaluation set for the newly imported interviews and future datasets. Add section-sized passages only if they improve the labeled results.
3. Implement keyword plus vector retrieval at dataset scale, then repeat evaluation before adding those cases to the live search path.
4. Add account roles and reviewer authentication before any public deployment. Selecting a stored expert records attribution but does not authenticate the reviewer.
