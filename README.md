# Kindred ATS match

ATS score builder (spec: `ATS.md`). **Architecture note:** `ATS.md` describes a browser-only app deployed on GitHub Pages with no server.
That changed: AI calls now go through a small Python (FastAPI) backend deployed on Render, because the Gemini key must stay on a server.

| Where | What |
| --- | --- |
| Browser (`src/`) | file parsing (PDF/DOCX/TXT), deterministic scorer, fix-loop orchestration (max 3 iterations, stop at target or gain < 2, re-score locally), UI |
| Server (`backend/`) | Gemini client, prompts P1-P4, pydantic schemas, rewrite + fabrication guard (with one violations retry) |

The Gemini key exists only as the server env var `GEMINI_API_KEY`; the browser never sees it. Resumes are sent to the server and Google Gemini; nothing is stored.

## Run locally

```sh
# terminal 1: API
cd backend && uv sync
GEMINI_API_KEY=your-key uv run uvicorn app.main:app --reload --port 8000   # or copy .env.example to .env

# terminal 2: frontend (Vite proxies /api to localhost:8000)
npm install
npm run dev
```

## Tests

```sh
cd backend && uv run pytest      # guard, Gemini client (mocked transport), routes
npm test && npm run typecheck && npm run build
```

## API (JSON; errors are `{"error": {"kind", "message"}}`)

`GET /api/health`, `POST /api/resume/structure`, `POST /api/jd/analyze`, `POST /api/requirements/fit`,
`POST /api/analyze` (P1+P2 in parallel, then P3), `POST /api/fix/rewrite` (P4 + guard + one retry).
Gemini endpoints are rate limited per IP (`RATE_LIMIT_PER_MINUTE`, default 20). Models are validated against `ALLOWED_MODELS`.

## Deploy on Render

1. Push the repo, then in Render choose New > Blueprint and select it (`render.yaml`: `ats-score-builder-api` web service, `ats-score-builder-web` static site).
2. When prompted, set `GEMINI_API_KEY` (a secret; not in the repo).
3. After the first deploy set `VITE_API_URL` on `ats-score-builder-web` to the `ats-score-builder-api` public URL and redeploy it; set `CORS_ORIGINS` on `ats-score-builder-api` to the `ats-score-builder-web` URL.
4. Check `https://<ats-score-builder-api>/api/health`.

`backend/requirements.txt` is generated: `cd backend && uv export --no-dev --no-hashes --no-emit-project -o requirements.txt`.
