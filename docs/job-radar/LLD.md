# Job Radar: LLD (matches the code on branch feat/job-radar)

## 1. Modules

```
backend/app/jobradar/
  __init__.py          what Job Radar is and what it never does
  __main__.py          CLI: python -m app.jobradar run | jobs
  models.py            RawJob, Candidate, Requirements, settings schema (Filters, Sources, Schedule, LlmSettings), TRANSITIONS
  store.py             SQLite schema and every query; run lock
  runner.py            one run: lock, sources, agent workflow, final status; llm_for() builds the shared client
  scheduler.py         next_slot / prev_slot, coalescing, misfire grace, pause
  api.py               /api/jobradar routes, auth, serialisers
  applyforge.py        ApplyForge client (POST /v1/jobs)
  insights.py          preview, re-score, skill gaps, source health, alerts, closed-job check, digest
  paste.py             paste-a-link
  profile.py           profile agent (skills + years from a resume)
  sources/  base.py (SourceContext: retry rules, secrets)  greenhouse.py  lever.py  ashby.py  adzuna.py
            gmail_alerts.py (LinkedIn + Naukri alert parsers)  samples.py  util.py
  pipeline/ normalise.py (text, id, experience, dedupe)  filters.py  score.py  agents.py (the workflow)
  samples/  made-up Greenhouse, Lever, Ashby, Adzuna feeds and two alert emails
src/jobradar/  types.ts (zod)  api.ts (client)  format.ts (helpers)  JobRadar.tsx (page)  jobradar.css
```

A new platform is one file with a class that has `name` and `async fetch(since) -> list[RawJob]`, listed in
`sources/base.py:build_sources`.

## 2. Agent workflow

```mermaid
flowchart LR
    S["since = last success - 1 day<br/>(floor: now - maxAgeDays)"] --> A1
    A1["1 Fetch<br/>sources in parallel"] --> A2["2 Normalise"] --> A3["3 Dedupe"] --> A4["4 Filter"]
    A4 --> A5["5 Requirements<br/>LLM"] --> A6["6 Score"] --> A7["7 Triage<br/>LLM"] --> A8["8 Store"]
    L(("one LLM client")) -.-> A5
    L -.-> A7
    classDef llm fill:#fee2e2,stroke:#dc2626
    classDef core fill:#fef3c7,stroke:#d97706
    class A5,A7,L llm
    class A1,A2,A3,A4,A6,A8 core
```

| Agent | Uses model | Does | Falls back to |
|---|---|---|---|
| Fetch | no | runs every source at once, records `run_sources` | a failing source is logged; others continue |
| Normalise | no | HTML to text, tidy fields, `id`, minimum years | skips items with no title or link |
| Dedupe | no | merges same `id`, keeps every link and the longest JD | |
| Filter | no | blocked company/word, age, location, role, experience, allow list | unknown values become review flags |
| Requirements | yes (`jd` task, the ATS app's P2 prompt) | must-have, nice-to-have, years for each JD that passed | stored result from an earlier run; keyword rules |
| Score | no | re-checks filters (years may be known now), scores, reason | |
| Triage | yes (`jobradar_triage`) | second opinion on review-band jobs: match / review / reject + reason | job stays in review |
| Store | no | upserts jobs and links, never changes your status | |

- `AgentContext` carries the store, run id, settings, clock, `llm`, `model` and the log writer. Every agent gets the
  same context, so the same client and model. `agent_steps` stores `model` per step; a test checks it is one value.
- `settings.llm.maxCallsPerRun` (default 40) caps model calls per run. Triage may promote a review job to match only
  when no rule check is open (unknown age, experience, location or an experience stretch).
- Mock provider (`LLM_PROVIDER=mock`) answers both tasks offline, so tests and demos need no key.

## 3. Data model

```mermaid
erDiagram
    RUNS ||--o{ RUN_SOURCES : has
    RUNS ||--o{ AGENT_STEPS : has
    RUNS ||--o{ LOGS : writes
    JOBS ||--o{ JOB_LINKS : "seen at"
    JOBS ||--o{ JOB_EVENTS : history
    RUNS ||--o{ JOBS : discovers
    RUNS { int id PK  string trigger  string status  text started_at  text finished_at  int fetched  int new_jobs  int matched  text error }
    RUN_SOURCES { int run_id FK  string source  string status  int fetched  int duration_ms  string error_code  string error_text }
    AGENT_STEPS { int run_id FK  int seq  string agent  string model  string status  int items_in  int items_out  int llm_calls  int duration_ms  string note }
    LOGS { int run_id FK  text at  string level  string stage  string source  string message }
    JOBS { string id PK  string company  string title  string location  text posted_at  text jd_text  int score  string decision  string reject_reason  string reason  string status  json requirements  json breakdown  json matched  json missing  real min_experience  string salary  int closed  string applyforge_job_id  int first_run_id  text first_seen_at  text last_seen_at }
    JOB_LINKS { string job_id FK  string source  string url UK }
    JOB_EVENTS { string job_id FK  string from_status  string to_status  text at }
```

Plus `kv` (settings JSON, paused flag, digest time) and `run_lock` (one row at most).

- `job.id` = first 32 hex chars of SHA-256 of normalised company, title and **city** (so "Hyderabad, India" and
  "Hyderabad, Telangana, India" merge across boards).
- Indexes: `jobs(status, score)`, `runs(started_at)`, `logs(run_id, level)`. Logs older than 30 days are deleted at
  the start of each run; runs and jobs are kept.

## 4. Run lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running : lock taken
    queued --> skipped : another run holds the lock
    running --> success : every source ok
    running --> partial : some sources failed
    running --> failed : all sources failed, none on, or pipeline error
    running --> interrupted : service restarted (fixed on next start)
```

Run now and the scheduler take the same `run_lock` row. Run now answers 409 while a run is active.

## 5. Scheduler

- `next_slot` / `prev_slot` work in the schedule's timezone (default `Asia/Kolkata`, hours `[0, 6, 12, 18]`).
- A tick runs the latest past slot if it is at most 1 hour old and no scheduled run has started since it
  (coalesce + misfire grace). Older missed slots are not replayed.
- Paused: no ticks, `nextRunAt` is null. Saving settings or pausing wakes the loop.
- `JOBRADAR_SCHEDULER=true` on exactly one process.

## 6. Filters and score

Order: blocked company, blocked word, age, location, role, experience, allowed company. Then the score:
skills 40 (must-haves count double), experience 20, title 15, domain 15, company 10.
Match at 70+, review at 50+, else rejected with `score N is below 50`.
Unknown age, experience or location, or an experience stretch (above 2, up to 3 years), caps a job at review.
Saving filters re-scores stored jobs (statuses are not touched). Preview does the same without saving.

## 7. Errors

| Error | Action |
|---|---|
| Timeout, network, 5xx | Retry 3 times, 1 s / 2 s / 4 s backoff |
| 429 | Stop that source until the next run (`rate_limited`) |
| 401 or 403, missing key | No retry; page shows "reconnect" (`auth`, `config`) |
| One board of several fails | Logged as a warning; the source still returns the others |
| Email or JSON won't parse | Logged, counted, run continues |
| Model error or budget used | Keyword rules (requirements), job stays in review (triage) |
| ApplyForge unreachable | Job stays shortlisted; the page offers a retry |

Logs carry `run_id` and `source`, and never contain tokens, email bodies or prompts.

## 8. Tests

| Area | File | Count |
|---|---|---|
| Sources, parsers, retry rules, Gmail read-only | backend/tests/test_jobradar_sources.py | 25 |
| Normalise, dedupe, filters, score, agents, same model | backend/tests/test_jobradar_pipeline.py | 40 |
| Runner, lock, partial/failed, scheduler, insights | backend/tests/test_jobradar_runner.py | 22 |
| API, auth, ApplyForge, paste, CORS, lifespan | backend/tests/test_jobradar_api.py | 23 |
| Page API client, helpers | tests/jobradarApi.test.ts, tests/jobradarFormat.test.ts | 86 |
| Backend answers parse with the page schemas | tests/jobradarContract.test.ts (+ backend/scripts/jobradar_contract_fixtures.py) | 16 |

## 9. Differences from the original design

| Design said | Built | Why |
|---|---|---|
| SQLAlchemy | stdlib `sqlite3`, all SQL in `store.py` | the repo has no ORM; zero new dependencies |
| APScheduler 3.x | asyncio scheduler with the same rules | zero new dependencies; testable with a fake clock |
| `jobradar/` package at top level | `backend/app/jobradar/` | lives inside the ATS backend for the merge |
| `api/jobs.py, runs.py, settings.py` | one `api.py` | small enough for one file |
| SETTINGS row | `kv` table key `settings` | same idea |
| Model only for requirements | requirements + triage + profile, all on the same client | "use agents" ask |
| ApplyForge receives score and requirements | only url, title, company, location, description, platform | ApplyForge's `JobIn` forbids extra fields; score stays in Job Radar |
| `allowed company` in filter order | hard filter when the allow list is not empty | matches the order in the design |
