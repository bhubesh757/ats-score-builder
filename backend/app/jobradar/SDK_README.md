# Job Radar AI Job Search Engine — SDK Setup

Use Job Radar directly as a programmable **AI-first job search engine** from Python scripts, cron jobs, Telegram/Discord bots, or FastAPI apps.

## 1. Environment Setup

```bash
cd backend
uv run python -m app.jobradar.sdk_cli setup
cp .env.jobradar.example .env.jobradar
```

Fill in the keys you want (free APIs and public ATS boards work with **zero keys**):
- **AI for everything:** `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `OPENROUTER_API_KEY` (powers natural-language search parsing, title expansion, AI website job extraction, deep JD validity/ghost audit, recruiter pitches, and daily copilot briefs).
- **LinkedIn, Naukri, Indeed, Foundit & Glassdoor:** `JSEARCH_API_KEY` (RapidAPI Google for Jobs).
- **Optional aggregators:** `ADZUNA_APP_ID` + `ADZUNA_APP_KEY`, `JOOBLE_API_KEY`.

> Note: LinkedIn and Naukri are **never scraped directly** (`DENY_HOSTS = ("linkedin.com", "naukri.com")`). Use `JSEARCH_API_KEY` or Gmail job alerts for live ingestion.

## 2. Python SDK Usage

```python
import asyncio
from app.jobradar.sdk import EngineConfig, JobSearchEngine

async def main():
    engine = JobSearchEngine(EngineConfig(
        roles=["AI Engineer", "Backend Engineer"],
        skills=["Python", "FastAPI", "RAG", "LangChain", "Docker"],
        locations=["India", "Bengaluru", "Remote"],
        llm_provider="gemini",
        db_path="jobradar_sdk.db",
    ))

    # AI natural-language search across all active platforms
    res = await engine.search("remote AI engineer jobs in India posted today")
    print("Buckets:", res["buckets"])
    print("Top portal links:", res["portalLinks"])

    # Scan any company careers page (ATS -> JSON-LD -> sitemap -> AI HTML extractor)
    scan = await engine.scan_website("https://boards.greenhouse.io/razorpay")
    print("Scanned:", scan["saved"], scan["steps"])

    # AI Daily Copilot brief
    brief = await engine.daily_brief()
    print(brief["headline"])

    # Deep AI audit & tailored pitch for any job
    jobs = engine.list_jobs(bucket="strong")
    if jobs:
        jid = jobs[0]["id"]
        print(await engine.audit_job(jid))
        print(await engine.pitch_job(jid))

    engine.export_csv("jobs.csv")

asyncio.run(main())
```

## 3. CLI Usage

```bash
uv run python -m app.jobradar.sdk_cli status
uv run python -m app.jobradar.sdk_cli search "remote AI engineer jobs in India posted this week"
uv run python -m app.jobradar.sdk_cli scan https://boards.greenhouse.io/razorpay
uv run python -m app.jobradar.sdk_cli brief
uv run python -m app.jobradar.sdk_cli audit <job_id>
uv run python -m app.jobradar.sdk_cli pitch <job_id>
uv run python -m app.jobradar.sdk_cli export jobs.csv
```
