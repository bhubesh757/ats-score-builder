# TODO: role packs (tailor → score → OA estimate → outreach → zip)

Goal: for one target role, take the uploaded resume and the JD, produce an honest tailored resume, the ATS score
before and after, an estimate of the chance of being shortlisted and getting an online assessment (OA), a referral
request email and a LinkedIn message, and download all of it as one zip per role.

Legend: [x] done, [ ] open.

## Already in the repo (kept as is)
- [x] Upload PDF / DOCX / TXT and parse it in the browser (`src/parse/`)
- [x] Gemini rewrite of the resume for the JD (P4) behind a code-enforced fabrication guard (`backend/app/guard.py`)
- [x] Deterministic ATS score and fix loop with the score before and after (`src/score/`, `src/fix/fixer.ts`)
- [x] Diff of what changed, honest gaps list, "I really have this" ticks

## Backend (`backend/`)
- [x] `LLM_PROVIDER` setting: `gemini` (default), `openai` (any OpenAI-compatible API: OpenAI, Groq, Ollama, vLLM), `mock`
- [x] `app/llm.py`: provider factory; `OpenAICompatClient` (JSON mode, validated output, one retry); keys only from env vars
- [x] `app/mock_llm.py`: offline provider that answers P1-P5 with deterministic heuristics (no network, no key)
- [x] P5 outreach prompt: referral email (subject + body), LinkedIn connection note (≤ 300 chars), LinkedIn message
- [x] Outreach guard: no number that is not in the resume or JD; note length; falls back to an honest template
- [x] `POST /api/outreach` route (rate limited like the others); `/api/health` reports the provider
- [x] Tests: provider factory, OpenAI-compatible client (mocked transport), mock provider, outreach route and guard

## Frontend (`src/`)
- [x] `src/estimate/oa.ts`: shortlist and OA chance estimate (range + band + reasons + risks), clearly labelled
- [x] `src/export/zip.ts`: dependency-free zip writer (stored entries, CRC-32)
- [x] `src/export/rolePack.ts`: one folder per role → tailored resume (.txt, .md), original, changes, ATS report
      before/after, OA estimate, referral email, LinkedIn note and message, `pack.json`
- [x] `src/pipeline.ts`: `outreach()` and `rolePack()`
- [x] UI: "OA chance" and "Outreach" tabs, editable drafts, "Download role pack (.zip)"
- [x] Promise.try polyfill (pdf.js 6 needs it on Node < 23 and older Safari; PDF tests timed out on Node 22)
- [x] Tests: estimate, zip format, role pack contents, pipeline outreach call, demo pack writer

## Demo
- [x] `npm run demo:pack` writes `demo/role-pack-sample.zip` from a made-up resume and JD (no real person)

## 0.2.0: OpenRouter and your own key
- [x] `LLM_PROVIDER=openrouter` (Gemini through OpenRouter, `google/<model>`), 402 "no credits" mapped to quota
- [x] Preferences: OpenRouter API key field, **Test key** (Pass / Fail with the reason), saved in the browser only
- [x] `X-LLM-Key` header per request, `POST /api/llm/test`, `ALLOW_CLIENT_KEYS` switch; key never stored or logged
- [x] Single-container Docker image (API + frontend) and `deploy/nova/docker-compose.yml`
- [x] PostgreSQL storage: workspace settings (key encrypted), role pack history (History panel), usage log
- [x] Pages frontend -> nova API over Tailscale Serve (`ATS_API_URL` repo variable); Private Network Access header
- [x] nova on Tailscale, `tailscale serve` -> https://nova.tail3f778a.ts.net, `ATS_API_URL` set
- [ ] Schema migrations (tables are created with IF NOT EXISTS today; add Alembic before the first schema change)

## 0.3.0: all providers, tailored resume downloads
- [x] Providers: OpenRouter, Google Gemini, OpenAI, Anthropic, Groq, Mistral, DeepSeek, xAI, Together (+ Ollama when configured);
      `X-LLM-Provider` per request, `GET /api/providers`, live model lists `GET /api/providers/{id}/models`, per-provider saved keys
- [x] Preferences: provider and model pickers (grouped, filter, custom id), key per provider, Get a key, Test key
- [x] Tailored resume download as DOCX, PDF, TXT, Markdown; edit before download; DOCX/PDF in the role pack

## 0.4.0: lean role pack, Overleaf CV, drag and drop
- [x] Drag and drop resume upload
- [x] Role pack = CV PDF + CV Overleaf .tex (user's template) + Outreach DOCX + Outreach PDF + README.txt
- [x] CV PDF styled like the Overleaf template (grey section bars, right-aligned dates, bold lead-ins)

## 0.5.0: Job Radar merged in
- [x] Job Radar (app/jobradar, src/jobradar): finds jobs from Greenhouse, Lever, Ashby, Adzuna and Gmail alerts every 6 hours, scores and triages them, and sends a job to the resume matcher with "Tailor"
- [x] Off unless JOBRADAR_ENABLED=true; set JOBRADAR_TOKEN on any shared server; its own SQLite file (JOBRADAR_DB_PATH)
- [x] Docs in docs/job-radar; contract fixtures regenerated against the merged backend
- [ ] Turn it on for nova: a volume for the SQLite file plus JOBRADAR_ENABLED and JOBRADAR_TOKEN in deploy/nova/.env

## 0.4.1: no more timeouts after analysing
- [x] Time limit 240s with a real `timeout` error (504) and no retry (tokens already spent); short connect timeout
- [x] Gemini 3+: thinkingLevel low (dropped automatically if a model refuses it); OpenRouter: reasoning effort low
- [x] Automatic model fallback (FallbackLLM): next working model on timeout / not found / overloaded / quota / bad output
- [x] Gemini defaults from a live check of every model: 3-flash-preview, then 3.5-flash-lite, 3.1-flash-lite
- [x] Context engineering (app/context.py): cleaned + capped text, pruned JSON, contact details never sent to the model
- Live run on nova: analyze 9.0s, rewrite 11.6s (was 36-190s and 502s)

## Later (not done)
- [ ] PDF / DOCX export of the tailored resume inside the pack (text and Markdown today)
- [ ] Anthropic provider
- [ ] Track several roles in one session and download every pack at once
- [ ] Calibrate the OA estimate against real outcomes (the weights are a reasoned guess, not trained)

## Rules that stay
- Never invent employers, titles, dates, numbers, skills or certifications. The guard rejects them in code.
- Drafts are drafts: the app never sends an email or a LinkedIn message.
- The OA figure is an estimate from the score report, not a prediction from any employer.
