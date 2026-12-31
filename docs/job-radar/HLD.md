# Job Radar: HLD

## 1. Features

**First release (built)**
- Sources: company career feeds (Greenhouse, Lever, Ashby), LinkedIn and Naukri alert emails (read-only Gmail),
  Adzuna API, paste-a-link, and saved sample feeds for demos
- Filters you edit on the page: roles, experience, locations, allowed and blocked companies, skills, posted age,
  blocked words, match and review thresholds
- Match score with a reason ("Matched Python, MCP; missing Kubernetes") and a score breakdown
- Schedule every 6 hours (00, 06, 12, 18 Asia/Kolkata, editable), **Run now** and **Pause**
- Run history: counts, duration, per-source result and error, the agent chain, logs
- Job status from new to offer, with history
- Send to ApplyForge (safe to repeat)

**Also built (the design's "worth adding next")**
- Filter preview: how many stored jobs a change would keep, before saving
- Why rejected: every dropped job records the rule that dropped it
- Source health: flags a source that fails, or returns zero jobs, 3 runs in a row
- Missed-run alert: warns if no run has succeeded for 13 hours
- Cross-source merge: one job seen on two boards shows once, with both links
- Closed-job check: marks jobs whose links answer 404/410 (LinkedIn/Naukri links are never opened)
- Skill-gap trend: skills most often missing across match and review jobs
- Email digest: jobs new since the last digest (preview + mark as sent; not sent by the app)

**Added beyond the design**
- Agent workflow with one shared model, per-run LLM call budget, and rule fallbacks
- Triage agent: the model gives review-band jobs a second opinion with a reason
- Profile agent: suggests your skills from your resume text
- "Tailor resume" button: loads the job's JD into the ATS builder, so you can score and tailor against it
- Optional API token, CLI (`python -m app.jobradar run`), and a backend-to-frontend contract test

## 2. Components

```mermaid
flowchart TB
    subgraph UI["Job Radar page (src/jobradar)"]
        JOBS["Jobs"]
        RUNS["Runs, agents, logs"]
        SET["Filters, schedule, sources"]
        INS["Insights"]
    end
    API["FastAPI /api/jobradar"]
    SCH["Scheduler<br/>00/06/12/18 IST"]
    RUN["Runner + DB lock"]
    subgraph PIPE["Agent workflow (same model)"]
        direction LR
        F["Fetch"] --> N["Normalise"] --> DD["Dedupe"] --> FL["Filter"] --> RQ["Requirements (LLM)"] --> SC["Score"] --> TR["Triage (LLM)"] --> ST["Store"]
    end
    subgraph SRC["Sources"]
        CO["Greenhouse / Lever / Ashby"]
        GM["Gmail alerts (read-only)"]
        AZ["Adzuna"]
        SM["Samples"]
    end
    LLM["One LLM client<br/>(ATS LLM_PROVIDER + key)"]
    DB[("SQLite")]
    AF["ApplyForge /v1/jobs"]

    UI <--> API
    API --> DB
    API -- "Run now" --> RUN
    SCH --> RUN --> PIPE
    SRC --> F
    RQ -.-> LLM
    TR -.-> LLM
    ST --> DB
    API -- "selected jobs" --> AF

    classDef ui fill:#dbeafe,stroke:#2563eb,color:#111
    classDef core fill:#fef3c7,stroke:#d97706,color:#111
    classDef ext fill:#ede9fe,stroke:#7c3aed,color:#111
    classDef data fill:#dcfce7,stroke:#16a34a,color:#111
    classDef llm fill:#fee2e2,stroke:#dc2626,color:#111
    class JOBS,RUNS,SET,INS,API ui
    class SCH,RUN,F,N,DD,FL,SC,ST core
    class CO,GM,AZ,SM,AF ext
    class DB data
    class RQ,TR,LLM llm
```

## 3. Decisions

| Decision | Choice | Reason |
|---|---|---|
| Deployment | Inside the existing FastAPI app, scheduler in-process | Single user; no queue needed |
| Database | SQLite with Python's built-in `sqlite3` | No new dependency; all SQL in one file, easy to move to SQLAlchemy/Postgres in Kindred |
| Scheduler | Small asyncio scheduler (same rules as APScheduler's coalesce / max_instances=1 / 1 h misfire grace) | No new dependency; fully testable with a fake clock |
| Agents and model | One LLM client per run, shared by every agent | "Same model for every agent"; reuses the ATS app's provider and key |
| Matching | Rules score; the model extracts JD requirements and triages the review band | Repeatable and cheap; the model only where it adds value |
| Failure rule | One source failing makes the run `partial`, not `failed` | Keeps results from the others |
| Host | An always-on machine (your Ubuntu server) | A sleeping laptop misses runs |
| Access | Off by default; `JOBRADAR_TOKEN` for any public server | The ATS API is deployed on Render |

## 4. Limits

- LinkedIn sends job alerts daily or weekly, so most of the 4 daily runs find nothing new from LinkedIn.
- Alert emails carry only title, company and place. Those jobs score with neutral skill points and stay in
  "review" until you paste the JD text (Paste a link).
- Adzuna needs a key, requires attribution and has small free limits; the default is 1 page (50 jobs) per run.
- The Gmail token is a short-lived OAuth access token. A refresh-token flow is a TODO (see TODO.md).
- The score weights are a reasoned guess, not trained on outcomes.
