# AutoLegacy frontend

The React frontend provides separate views for Explore, Ask, Experts, Expert Interview, and Knowledge Gaps. It uses the FastAPI backend for search, expert profiles, interview capture, approval, and gap reports.

## Main workflows

1. **Ask:** Search approved knowledge. Answers show cited records; missing evidence can be reported as a gap.
2. **Experts:** Browse profiles, add a local expert, or start an interview for a selected expert.
3. **Expert Interview:** Write notes or record/upload audio, extract a draft, check and edit its fields, then submit it for review. A reviewer approves or rejects the pending record before search can use it.
4. **Knowledge Gaps:** Clarify a reported issue, then link an approved knowledge record to resolve it. Resolved reports leave the active list.

The bundled profiles and records are synthetic. The local demo has no accounts or notifications; reviewer names are audit labels rather than authentication.

## Run locally

Start the backend first, then from `frontend/`:

```sh
npm ci
npm run dev
```

Open the URL printed by Vite, normally <http://127.0.0.1:5173>. Vite proxies `/api` to `http://127.0.0.1:8000`. For another backend origin, copy `.env.example` to `.env`, set `VITE_API_BASE_URL`, and configure the backend CORS origin.

Browser microphone permission is needed for recording. Text interviews do not require microphone access. Audio is transcribed on the backend; see [AUDIO_PIPELINE.md](../AUDIO_PIPELINE.md).

## Build

```sh
npx tsc --noEmit
npm run build
```

The production files are written to `dist/`. Production hosting needs an `/api` proxy to FastAPI or a configured `VITE_API_BASE_URL`. See [API_CONTRACT.md](../API_CONTRACT.md) for response shapes.

## Attribution

The original frontend was imported from [Shreyasgowda6/AutoLegacy](https://github.com/Shreyasgowda6/AutoLegacy/tree/frontend) at commit `e5e3de2`. The current interface and connected workflows extend that team-built foundation.
