# AutoLegacy frontend

The React and Vite frontend is the local interface for approved-knowledge search, expert interviews, knowledge gaps, and PostgreSQL source-case intake. It calls the FastAPI backend through `/api`.

## Pages and workflows

| Page | What it does |
| --- | --- |
| Explore (`#home`) | Introduces the workflow and links to the main tasks. |
| Ask (`#questions`) | Searches approved cases, shows citations and contributors, requests clarification when useful, and lets users report missing knowledge. |
| Experts (`#experts`) | Lists profiles, adds a local expert, and shows each expert's approved knowledge and linked resolved gaps. |
| Interview (`#interview`) | Captures text or audio, extracts an editable draft, submits it, and supports review before it becomes searchable. |
| Knowledge gaps (`#gaps`) | Shows a status dashboard and recurring topics, scans triaged automotive cases in batches, suggests a follow-up question, links to the source case and interview, and tracks review through resolution. When no suitable approved record exists, the Other choice opens a linked interview path and leaves the gap open. |
| Case intake (`#intake`) | Uploads folders, browses imported cases, inspects original text and extraction quotes, corrects fields, and records triage decisions. |
| Uploaded files (`#uploads`) | Searches stored collections, browses folder trees, edits text, replaces files, and deletes files, folders, or collections. Case intake links to this page. |

Case intake and Uploaded files require `STORAGE_BACKEND=postgres` on the backend. Imported source cases are not searchable answers until a separate expert interview has been approved. The bundled experts and records are synthetic. Reviewer names are audit labels; this local demo has no account authentication.

Uploaded folders are copied into AutoLegacy. Editing or deleting a copy does not change the original on the user's computer. Replacing a file re-extracts it as unreviewed cases and removes earlier derived approvals and gap links. Text files can be edited in the app; PDFs can be replaced with a corrected PDF. Scanned PDFs are not yet supported by OCR.

## Run locally

Start the backend first, then from `frontend/`:

```sh
npm ci
npm run dev
```

Open the URL printed by Vite, normally <http://127.0.0.1:5173>. Vite proxies `/api` to `http://127.0.0.1:8000`. For another backend origin, copy `.env.example` to `.env`, set `VITE_API_BASE_URL`, and configure the backend CORS origin. The repository-root `./run-app.sh` starts both services.

Browser microphone permission is needed for recording; text interviews do not require it. Audio is transcribed on the backend. See [AUDIO_PIPELINE.md](../AUDIO_PIPELINE.md).

## Build

```sh
npx tsc --noEmit
npm run build
```

The production files are written to `dist/`. Production hosting needs an `/api` proxy to FastAPI or a configured `VITE_API_BASE_URL`. See [API_CONTRACT.md](../API_CONTRACT.md) for response shapes and [backend/DATABASE.md](../backend/DATABASE.md) for the PostgreSQL workflow.

## Attribution

The original frontend was imported from [Shreyasgowda6/AutoLegacy](https://github.com/Shreyasgowda6/AutoLegacy/tree/frontend) at commit `e5e3de2`. The current interface and 2.0 workflows extend that team-built foundation.
