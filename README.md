# Kindred ATS match

ATS score builder (spec: `ATS.md`). **Architecture note:** `ATS.md` describes a browser-only app deployed on GitHub Pages with no server.
That changed: AI calls now go through a small Python (FastAPI) backend deployed on Render, because the Gemini key must stay on a server.

| Where | What |
| --- | --- |
| Browser (`src/`) | file parsing (PDF/DOCX/TXT), deterministic scorer, fix-loop orchestration (max 3 iterations, stop at target or gain < 2, re-score locally), UI |
| Server (`backend/`) | LLM provider (Gemini, any OpenAI-compatible API, or offline mock), prompts P1-P5, pydantic schemas, rewrite + fabrication guard (with one violations retry), referral/LinkedIn drafts + outreach guard |

## Role packs (one zip per job)

Upload a resume, paste the JD, score, then **Fix resume**. Under the report:

1. **Shortlist and OA chance**: a range and band for being shortlisted and for getting an online assessment, cold and
   with a referral, with what helps and what hurts. It is an estimate from fixed rules (`src/estimate/oa.ts`), not data
   from any employer.
2. **Referral email and LinkedIn**: add the company, the referrer's name and the job link (optional), then
   **Draft referral messages**. You get a referral email, a LinkedIn connection note (300 characters or fewer) and a
   LinkedIn message. They are editable drafts. The app never sends anything.
3. **Download role pack (.zip)**: `Company_Role_date/` with the tailored resume (.md, .txt), the original, the diff and
   reasons, the ATS report before and after, the OA estimate, the three drafts and `pack.json`.

A sample made from a made-up resume and JD is in `demo/role-pack-sample.zip`. See `TODO.md` for what is done and open.

The Gemini key exists only as the server env var `GEMINI_API_KEY`; the browser never sees it.

### LLM provider

| `LLM_PROVIDER` | Needs | Notes |
| --- | --- | --- |
| `gemini` (default) | `GEMINI_API_KEY` | Model chosen in the app, checked against `ALLOWED_MODELS` |
| `openrouter` | `OPENROUTER_API_KEY` (optional, see below) | Gemini through OpenRouter: the app's model name becomes `google/<name>` |
| `openai` | `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` | Any OpenAI-compatible API: OpenAI, Groq, vLLM, or Ollama (`http://localhost:11434/v1`, no key) |
| `mock` | nothing | Offline and deterministic. For tests, demos and trying the UI without a key | Resumes are sent to the server and Google Gemini; nothing is stored.

### Your own OpenRouter key (Preferences)

Open **Preferences**, paste an OpenRouter key (`sk-or-v1-...`), press **Test key** (one tiny real call; shows Pass with
the model and latency, or Fail with the reason: rejected key, no credits, rate limit), then **Save preferences**.
The key is kept in this browser's localStorage and sent only to this app's API in the `X-LLM-Key` header. The server
uses it for that one request (always via OpenRouter, whatever `LLM_PROVIDER` says), never stores or logs it, and never
echoes it back. With no key in the browser, the server's own provider and key are used. Set `ALLOW_CLIENT_KEYS=false`
to refuse user keys. `POST /api/llm/test` is the endpoint behind the button.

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
cd backend && uv run pytest      # guard, providers (mocked transport), mock LLM, outreach, routes
npm test && npm run typecheck && npm run build

# Live end-to-end run that also rewrites demo/role-pack-sample.zip (no key needed):
cd backend && LLM_PROVIDER=mock uv run uvicorn app.main:app --port 8000   # terminal 1
DEMO_API=http://127.0.0.1:8000 npm run demo:pack                         # terminal 2
```

## API (JSON; errors are `{"error": {"kind", "message"}}`)

`GET /api/health` (status, version, provider, models), `POST /api/llm/test` (key check), `POST /api/resume/structure`, `POST /api/jd/analyze`, `POST /api/requirements/fit`,
`POST /api/analyze` (P1+P2 in parallel, then P3), `POST /api/fix/rewrite` (P4 + guard + one retry),
`POST /api/outreach` (P5 + outreach guard + one retry, then an honest template; returns `source: "ai" | "template"`).
AI endpoints are rate limited per IP (`RATE_LIMIT_PER_MINUTE`, default 20). Models are validated against `ALLOWED_MODELS`.

## Storage (PostgreSQL)

With `DATABASE_URL` set, the API keeps three things per **workspace** (a random secret each browser generates and
sends as `X-Workspace`; the database holds only its SHA-256):

| Table | What | Endpoints |
| --- | --- | --- |
| `settings` | model, target score, the OpenRouter key encrypted with `SETTINGS_SECRET` (Fernet) and its last 4 chars | `GET/PUT /api/settings` |
| `role_packs` | each run: JD, resume, scores before/after, rewrite, drafts (reopened from **History**) | `GET/POST /api/history`, `GET/PUT/DELETE /api/history/{id}` |
| `usage_log` | endpoint, provider, model, status, latency, error kind; no text, no keys | `GET /api/usage` |

Tables are created on startup. Without `DATABASE_URL` these endpoints answer 503 and the app keeps working (key in the
browser, no history). Key order for an AI call: `X-LLM-Key` header, else the workspace's saved key, else the server's.
Anyone holding a browser's workspace secret can read that workspace, so it stays in that browser's localStorage.

## Deploy on nova (Docker)

PostgreSQL plus one container that serves the API (and a same-origin copy of the frontend) on `127.0.0.1:8250`:

```sh
# on nova, in a checkout of this repo
cp deploy/nova/.env.example deploy/nova/.env      # fill POSTGRES_PASSWORD and SETTINGS_SECRET (commands in the file)
docker compose -f deploy/nova/docker-compose.yml up -d --build
curl -s http://127.0.0.1:8250/api/health          # "storage":"postgres"
```

GitHub Pages runs the frontend and calls nova over **Tailscale Serve** (private to your tailnet, real HTTPS
certificate; no Cloudflare, nothing opened on the router):

```sh
# on nova, once
sudo tailscale up                                   # if nova is logged out
sudo tailscale set --operator=$USER                 # optional: lets your user run serve without sudo
tailscale serve --bg --https=443 http://127.0.0.1:8250
tailscale status --json | python3 -c "import sys,json;print(json.load(sys.stdin)['Self']['DNSName'])"
```

Set the repo variable `ATS_API_URL=https://<that name without the trailing dot>` and re-run CI (Pages bakes the URL in at
build time). The Pages app then works on devices signed in to the same tailnet. The API answers Chrome's Private
Network Access preflight for allowed origins. `CORS_ORIGINS` already allows `https://bhubesh757.github.io`.

## Deploy on Render

1. Push the repo, then in Render choose New > Blueprint and select it (`render.yaml`: `ats-score-builder-api` web service, `ats-score-builder-web` static site).
2. When prompted, set `GEMINI_API_KEY` (a secret; not in the repo).
3. After the first deploy set `VITE_API_URL` on `ats-score-builder-web` to the `ats-score-builder-api` public URL and redeploy it; set `CORS_ORIGINS` on `ats-score-builder-api` to the `ats-score-builder-web` URL.
4. Check `https://<ats-score-builder-api>/api/health`.

`backend/requirements.txt` is generated: `cd backend && uv export --no-dev --no-hashes --no-emit-project -o requirements.txt`.
