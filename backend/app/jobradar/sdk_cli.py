"""CLI for the Job Radar AI Job Search Engine SDK.

Usage:
    uv run python -m app.jobradar.sdk_cli setup
    uv run python -m app.jobradar.sdk_cli search "remote AI engineer jobs in India"
    uv run python -m app.jobradar.sdk_cli scan https://boards.greenhouse.io/razorpay
    uv run python -m app.jobradar.sdk_cli brief
    uv run python -m app.jobradar.sdk_cli audit <job_id>
    uv run python -m app.jobradar.sdk_cli pitch <job_id>
    uv run python -m app.jobradar.sdk_cli export jobs.csv
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from .sdk import EngineConfig, JobSearchEngine

ENV_TEMPLATE = """# Job Radar AI Job Search Engine SDK environment variables
# 1. Pick ONE AI provider (powers AI search, expansion, website extraction, JD audit, pitch & brief)
LLM_PROVIDER=gemini
GEMINI_API_KEY=
# OPENAI_API_KEY=
# OPENROUTER_API_KEY=

# 2. Live LinkedIn, Naukri, Indeed, Foundit & Glassdoor via JSearch (RapidAPI Google Jobs)
JSEARCH_API_KEY=

# 3. Optional extra aggregators
ADZUNA_APP_ID=
ADZUNA_APP_KEY=
JOOBLE_API_KEY=

# 4. Local SQLite database path for the SDK
JOBRADAR_SDK_DB=jobradar_sdk.db
"""


def _build_engine(db_path: str) -> JobSearchEngine:
    roles = [r.strip() for r in os.getenv("JOBRADAR_ROLES", "AI Engineer,Backend Engineer,Software Engineer").split(",") if r.strip()]
    skills = [s.strip() for s in os.getenv("JOBRADAR_SKILLS", "Python,FastAPI,RAG,Docker").split(",") if s.strip()]
    locations = [l.strip() for l in os.getenv("JOBRADAR_LOCATIONS", "India,Bengaluru,Remote").split(",") if l.strip()]
    return JobSearchEngine(EngineConfig(
        roles=roles,
        skills=skills,
        locations=locations,
        db_path=db_path,
        llm_provider=os.getenv("LLM_PROVIDER", ""),
    ))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobradar-sdk", description="Job Radar AI Job Search Engine SDK CLI")
    parser.add_argument("--db", default=os.getenv("JOBRADAR_SDK_DB", "jobradar_sdk.db"), help="SQLite DB path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("setup", help="Write .env.jobradar.example and check active AI/source keys")
    sub.add_parser("status", help="Show AI & platform key readiness")

    p_search = sub.add_parser("search", help="AI natural-language search across all platforms")
    p_search.add_argument("query", help="e.g. 'remote AI engineer jobs in India posted today'")
    p_search.add_argument("--location", default="")
    p_search.add_argument("--date", default="week", choices=["all", "today", "3days", "week", "month"])

    p_scan = sub.add_parser("scan", help="Scan a company website or ATS board (with AI extraction fallback)")
    p_scan.add_argument("url")

    sub.add_parser("brief", help="Generate AI Daily Career Copilot brief")

    p_audit = sub.add_parser("audit", help="Run deep AI JD validity & ghost-job audit on one job")
    p_audit.add_argument("job_id")

    p_pitch = sub.add_parser("pitch", help="Generate tailored AI outreach note, cover blurb & interview focus")
    p_pitch.add_argument("job_id")

    p_export = sub.add_parser("export", help="Export bucketed jobs to .json or .csv")
    p_export.add_argument("path")

    args = parser.parse_args(argv)
    if args.cmd == "setup":
        out = Path(".env.jobradar.example")
        if not out.exists():
            out.write_text(ENV_TEMPLATE, encoding="utf-8")
            print(f"Created {out}")
        else:
            print(f"{out} already exists (leaving untouched)")
        engine = _build_engine(":memory:")
        print(json.dumps(engine.status(), indent=2))
        return 0

    engine = _build_engine(args.db)
    if args.cmd == "status":
        print(json.dumps(engine.status(), indent=2))
    elif args.cmd == "search":
        res = asyncio.run(engine.search(args.query, location=args.location, date_posted=args.date))
        print(json.dumps({k: v for k, v in res.items() if k != "jobs"}, indent=2))
        print(f"Saved {res['saved']} jobs into {args.db}")
    elif args.cmd == "scan":
        res = asyncio.run(engine.scan_website(args.url))
        print(json.dumps({k: v for k, v in res.items() if k != "jobs"}, indent=2))
    elif args.cmd == "brief":
        print(json.dumps(asyncio.run(engine.daily_brief()), indent=2))
    elif args.cmd == "audit":
        print(json.dumps(asyncio.run(engine.audit_job(args.job_id)), indent=2))
    elif args.cmd == "pitch":
        print(json.dumps(asyncio.run(engine.pitch_job(args.job_id)), indent=2))
    elif args.cmd == "export":
        path = engine.export_json(args.path) if args.path.endswith(".json") else engine.export_csv(args.path)
        print(f"Exported to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
