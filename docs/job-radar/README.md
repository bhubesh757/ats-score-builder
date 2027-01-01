# Job Radar

A page in this app that collects jobs every 6 hours, filters and scores them against your skills, shows run and job
status with logs, and sends chosen jobs to ApplyForge. Built so it can be merged into Kindred later.

![End to end](end-to-end.png)

| Doc | What's in it |
|---|---|
| [HLD.md](HLD.md) | Features, components, decisions, limits |
| [LLD.md](LLD.md) | Modules, agent workflow, data model, run lifecycle, scheduler, filters and score, errors, tests, differences from the original design |
| [API.md](API.md) | The HTTP contract the page uses (checked by a contract test) |
| [MERGE-INTO-KINDRED.md](MERGE-INTO-KINDRED.md) | What to copy and what to change when moving it into Kindred |

## Run it locally (sample data, no keys)

```bash
cd backend
cp .env.example .env            # then set JOBRADAR_ENABLED=true and LLM_PROVIDER=mock (or keep your Gemini key)
uv sync
uv run python -m app.jobradar run --db jobradar.db     # one run in the terminal, prints ranked jobs
uv run uvicorn app.main:app --reload --port 8000        # API + 6-hourly scheduler
# other terminal, repo root:
npm ci && npm run dev                                   # open http://localhost:5173, click the radar icon
```

Expected terminal output of the first command (sample feeds, mock model):

```
run #1: success  fetched 18, new 16, matched 3
  agent fetch  ... agent store   (8 agents, all model=mock)
   88  match     AI Engineer, Agents            Northwind Labs  sample:greenhouse | Matched Python, REST APIs, LangChain, LangGraph, MCP; missing RAG, vector database
    0  rejected  Python Automation Engineer     Accenture       sample:adzuna | blocked company: Accenture
```

## Turn on real sources

On the **Schedule & sources** tab, or in `PUT /api/jobradar/settings`:

| Source | What you set | Server env |
|---|---|---|
| Greenhouse / Lever / Ashby | board names, e.g. `stripe`, `netflix` | none |
| Adzuna | on, what, where, pages | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |
| LinkedIn + Naukri alerts | Gmail on, search query | `GMAIL_ACCESS_TOKEN` (gmail.readonly only) |
| Samples | turn off once real sources work | none |

ApplyForge: `APPLYFORGE_BASE_URL` and `APPLYFORGE_TOKEN` (from ApplyForge's `/v1/auth/token`).

Keep `JOBRADAR_TOKEN` set on any server reachable from the internet; the page asks for it once and keeps it locally.

## Left out on purpose

No logging in to LinkedIn or Naukri, no scraping them, no CAPTCHA solving, no automatic application submission.
Gmail access is read-only. The email digest is built as text and HTML; the app does not send email.
