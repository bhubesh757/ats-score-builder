"""Job Radar AI Job Search Engine SDK.

Standalone Python SDK to use Job Radar as a programmable AI-first job search engine
from scripts, cron jobs, bots, notebooks, or custom APIs — no frontend required.

Quickstart:
    import asyncio
    from app.jobradar.sdk import EngineConfig, JobSearchEngine

    async def main():
        engine = JobSearchEngine(EngineConfig(
            roles=["AI Engineer", "Backend Engineer"],
            skills=["Python", "FastAPI", "RAG", "Docker"],
            locations=["India", "Bengaluru", "Remote"],
            llm_provider="gemini",
            db_path="jobradar.db",
        ))
        res = await engine.search("remote AI engineer jobs in India posted this week")
        print(res["buckets"], len(res["jobs"]))
        brief = await engine.daily_brief()
        print(brief["headline"])

    asyncio.run(main())
"""
from __future__ import annotations

import asyncio
import csv
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

import httpx
from pydantic import BaseModel, Field

from ..config import Settings
from ..llm import LLMClient
from .ai_copilot import audit_job_with_ai, generate_daily_brief, generate_job_pitch, parse_nl_query
from .api import job_summary
from .expand import expand_roles, quick_search_urls
from .models import Filters, RawJob, Thresholds
from .pipeline.agents import (
    AgentContext, FilterAgent, NormaliseAgent, RequirementsAgent, ScoreAgent, StoreAgent, run_workflow,
)
from .plugins.base import PluginContext
from .plugins.builtin.more_sources import Arbeitnow, Himalayas, Jooble, JSearch, RemoteOk, Remotive
from .plugins.builtin.sources import Adzuna
from .plugins.netguard import SafeHttp
from .scanner import scan_website as _scan_website
from .sources.base import SourceContext, SourceError
from .store import Store
from .validator import validate_and_classify


class EngineConfig(BaseModel):
    """Configuration for the standalone JobSearchEngine SDK."""
    roles: list[str] = Field(default_factory=lambda: ["AI Engineer", "Software Engineer"])
    skills: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=lambda: ["India", "Remote"])
    max_experience: float = 3.0
    stretch_experience: float = 5.0
    block_words: list[str] = Field(default_factory=list)
    match_threshold: int = 75
    review_threshold: int = 50
    max_age_days: int = 30
    db_path: str = ":memory:"
    # AI settings (defaults to env vars if unset)
    llm_provider: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    ai_everywhere: bool = True
    # Job platform API keys (never logged or returned)
    jsearch_api_key: str = ""
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    jooble_api_key: str = ""


class JobSearchEngine:
    """AI-first Job Search Engine SDK wrapping discovery, scanning, validation, bucketing, and copilot tools."""

    def __init__(
        self,
        config: EngineConfig | None = None,
        *,
        llm: LLMClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config or EngineConfig()
        self.store = Store(self.config.db_path)
        self._llm = llm
        self._transport = transport
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self._sync_filters()

    def _sync_filters(self) -> Filters:
        st = self.store.get_settings()
        filters = Filters(
            roles=self.config.roles,
            skills=self.config.skills,
            locations=self.config.locations,
            maxMinExperience=self.config.max_experience,
            stretchExperience=self.config.stretch_experience,
            blockWords=self.config.block_words,
            maxAgeDays=self.config.max_age_days,
            thresholds=Thresholds(match=self.config.match_threshold, review=self.config.review_threshold),
        )
        self.store.save_settings(st.model_copy(update={"filters": filters}))
        return filters

    def _resolve_secrets(self) -> dict[str, str]:
        return {
            "JSEARCH_API_KEY": self.config.jsearch_api_key or os.getenv("JSEARCH_API_KEY", ""),
            "ADZUNA_APP_ID": self.config.adzuna_app_id or os.getenv("ADZUNA_APP_ID", ""),
            "ADZUNA_APP_KEY": self.config.adzuna_app_key or os.getenv("ADZUNA_APP_KEY", ""),
            "JOOBLE_API_KEY": self.config.jooble_api_key or os.getenv("JOOBLE_API_KEY", ""),
        }

    def _resolve_llm(self) -> tuple[LLMClient | None, str]:
        if not self.config.ai_everywhere:
            return None, "disabled"
        if self._llm is not None:
            return self._llm, getattr(self._llm, "model", "custom")
        provider = (self.config.llm_provider or os.getenv("LLM_PROVIDER", "")).strip().lower()
        if not provider:
            if os.getenv("GEMINI_API_KEY") or self.config.llm_api_key:
                provider = "gemini"
            elif os.getenv("OPENROUTER_API_KEY"):
                provider = "openrouter"
            elif os.getenv("OPENAI_API_KEY"):
                provider = "openai"
            else:
                return None, "none"
        if provider == "mock":
            from ..mock_llm import MockLLM
            return MockLLM(), "mock"
        try:
            from ..llm import build_client
            s = Settings(
                _env_file=None,
                LLM_PROVIDER=provider,
                LLM_MODEL=self.config.llm_model or os.getenv("LLM_MODEL", ""),
            )
            client = build_client(
                provider,
                api_key=self.config.llm_api_key or None,
                model=self.config.llm_model or None,
                settings=s,
            )
            return client, getattr(client, "model", provider)
        except Exception:  # noqa: BLE001
            return None, "none"

    def _safe_http(self) -> SafeHttp:
        return SafeHttp(transport=self._transport)

    async def _ingest(self, raw_jobs: list[RawJob]) -> list[dict[str, Any]]:
        if not raw_jobs:
            return []
        now = self._now_fn()
        settings = self.store.get_settings()
        llm, model = self._resolve_llm()
        ctx = AgentContext(
            store=self.store, run_id=None, settings=settings, now=now,
            llm=llm, model=model, log=lambda *a, **k: None,
        )
        items = await run_workflow(
            ctx, [NormaliseAgent(), FilterAgent(), RequirementsAgent(), ScoreAgent(), StoreAgent()], raw_jobs,
        )
        out: list[dict[str, Any]] = []
        for c in items:
            row = self.store.get_job(c.id)
            if row:
                out.append(job_summary(row, filters=settings.filters, now=now))
        return out

    async def search(
        self,
        query: str,
        *,
        location: str = "",
        date_posted: str = "week",
        remote_only: bool = False,
        include_watchlist: bool = True,
    ) -> dict[str, Any]:
        """AI natural-language search across LinkedIn/Naukri/Indeed (via JSearch), free APIs, and watchlist sites."""
        now = self._now_fn()
        filters = self.store.get_settings().filters
        llm, _ = self._resolve_llm()

        parsed = await parse_nl_query(llm, query, filters)
        title = parsed.get("searchTitle") or query.strip()
        loc = (location or parsed.get("location") or (self.config.locations[0] if self.config.locations else "India")).strip()
        effective_remote = remote_only or parsed.get("workMode") == "remote"
        expanded = await expand_roles(llm, title, filters.skills, loc)
        roles = expanded["roles"][:3] or [title]

        secrets = self._resolve_secrets()
        http = self._safe_http()
        src_ctx = SourceContext(transport=self._transport, http=http, sleep=asyncio.sleep, retries=1, secrets=secrets)
        country = "in" if "india" in loc.lower() or not loc else ""

        results: list[dict[str, Any]] = []
        all_raw: list[RawJob] = []

        async def _run_plugin(plugin, cfg: dict[str, Any], label: str, required_keys: tuple[str, ...] = ()) -> None:
            p_secrets = {k: secrets.get(k, "") for k in required_keys}
            if required_keys and not all(p_secrets.values()):
                results.append({"source": plugin.manifest.id, "label": label, "status": "needs_key",
                                "fetched": 0, "message": f"Set {', '.join(required_keys)} to enable"})
                return
            pctx = PluginContext(
                source=src_ctx, http=http, secrets=p_secrets, agent=None,
                log=lambda *a: None, warn=lambda *a: None, now=now,
                instance_id=f"sdk-{plugin.manifest.id}",
            )
            try:
                batch = await plugin.fetch(plugin.configure(cfg), pctx, now)
                all_raw.extend(batch)
                results.append({"source": plugin.manifest.id, "label": label, "status": "ok",
                                "fetched": len(batch), "message": f"Fetched {len(batch)}"})
            except SourceError as e:
                results.append({"source": plugin.manifest.id, "label": label, "status": "error",
                                "fetched": 0, "message": e.text})
            except Exception as e:  # noqa: BLE001
                results.append({"source": plugin.manifest.id, "label": label, "status": "error",
                                "fetched": 0, "message": type(e).__name__})

        await asyncio.gather(
            _run_plugin(JSearch(), {
                "roles": roles, "location": loc, "country": country or "in",
                "datePosted": date_posted, "remoteOnly": effective_remote, "pages": 1,
            }, "LinkedIn, Naukri, Indeed (JSearch)", ("JSEARCH_API_KEY",)),
            _run_plugin(Adzuna(), {
                "country": country or "in", "what": title, "where": loc,
                "maxDaysOld": {"today": 1, "3days": 3, "week": 7, "month": 30}.get(date_posted, 14), "pages": 1,
            }, "Adzuna", ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")),
            _run_plugin(Jooble(), {"keywords": title, "location": loc, "maxPages": 1, "perPage": 20},
                        "Jooble", ("JOOBLE_API_KEY",)),
            _run_plugin(Remotive(), {"search": title, "limit": 50}, "Remotive"),
            _run_plugin(Himalayas(), {"query": title, "country": "IN" if "india" in loc.lower() else "", "maxPages": 2},
                        "Himalayas"),
            _run_plugin(Arbeitnow(), {"maxPages": 1, "remoteOnly": effective_remote}, "Arbeitnow"),
            _run_plugin(RemoteOk(), {"limit": 50}, "Remote OK"),
        )

        if include_watchlist:
            for site in self.store.list_career_sites()[:5]:
                if not site["enabled"]:
                    continue
                try:
                    sr = await self.scan_website(site["url"], label=site["label"], save_to_watchlist=True, max_pages=5)
                    results.append({"source": "website_scan", "label": site["label"] or site["url"],
                                    "status": "ok", "fetched": sr["saved"], "message": f"Scanned {sr['saved']}"})
                except SourceError as e:
                    results.append({"source": "website_scan", "label": site["label"] or site["url"],
                                    "status": "error", "fetched": 0, "message": e.text})

        saved = await self._ingest(all_raw)
        buckets = _count_buckets(saved)
        return {
            "query": query,
            "parsedFilters": parsed,
            "expandedRoles": expanded["roles"],
            "fromAi": bool(parsed.get("fromAi") or expanded.get("fromAi")),
            "results": results,
            "fetched": len(all_raw),
            "saved": len(saved),
            "buckets": buckets,
            "jobs": saved,
            "portalLinks": quick_search_urls(title, loc or "India"),
        }

    async def scan_website(
        self,
        url: str,
        *,
        label: str = "",
        save_to_watchlist: bool = True,
        max_pages: int = 8,
    ) -> dict[str, Any]:
        """Scans any company careers website (ATS -> JSON-LD -> sitemap -> AI HTML extractor)."""
        now = self._now_fn()
        http = self._safe_http()
        src_ctx = SourceContext(transport=self._transport, http=http, sleep=asyncio.sleep, retries=1,
                                secrets=self._resolve_secrets())
        llm, _ = self._resolve_llm()
        res = await _scan_website(url, http, src_ctx, now, max_pages=max_pages, llm=llm)
        saved = await self._ingest(res["jobs"])
        if save_to_watchlist:
            self.store.upsert_career_site(
                url, label=label or res["url"], detected_ats=res["detectedAts"],
                last_scanned_at=now, last_job_count=len(saved), last_status="ok" if saved else "empty",
            )
        return {
            "url": res["url"],
            "steps": res["steps"],
            "detectedAts": res["detectedAts"],
            "warnings": res["warnings"],
            "discovered": len(res["jobs"]),
            "saved": len(saved),
            "buckets": _count_buckets(saved),
            "jobs": saved,
        }

    def list_jobs(
        self,
        *,
        bucket: str = "",
        validity: str = "",
        work_mode: str = "",
        direct_only: bool = False,
        q: str = "",
        sort: str = "newest",
        page: int = 1,
        page_size: int = 50,
    ) -> list[dict[str, Any]]:
        now = self._now_fn()
        filters = self.store.get_settings().filters
        rows, _ = self.store.list_jobs(q=q, page=1, page_size=5000)
        items = [job_summary(r, filters=filters, now=now) for r in rows]
        if bucket == "today":
            today = now.date().isoformat()
            items = [j for j in items if j.get("dateGroup") == today]
        elif bucket:
            items = [j for j in items if j.get("bucket") == bucket]
        if validity:
            items = [j for j in items if j.get("validity") == validity]
        if work_mode:
            items = [j for j in items if j.get("workMode") == work_mode]
        if direct_only:
            items = [j for j in items if j.get("directApply")]
        if sort == "score":
            items.sort(key=lambda j: j["score"], reverse=True)
        elif sort == "ghost":
            items.sort(key=lambda j: (j.get("ghostScore") or 0, -j["score"]))
        elif sort == "company":
            items.sort(key=lambda j: (j["company"] or "").lower())
        else:
            items.sort(key=lambda j: (j.get("dateGroup") or "", j["score"]), reverse=True)
        start = max(0, (page - 1) * page_size)
        return items[start:start + page_size]

    async def audit_job(self, job_id: str) -> dict[str, Any]:
        row = self.store.get_job(job_id)
        if not row:
            raise KeyError(f"Job not found: {job_id}")
        now = self._now_fn()
        filters = self.store.get_settings().filters
        base_val = validate_and_classify(row, filters, now)
        llm, _ = self._resolve_llm()
        return await audit_job_with_ai(llm, row, base_val, filters)

    async def pitch_job(self, job_id: str) -> dict[str, Any]:
        row = self.store.get_job(job_id)
        if not row:
            raise KeyError(f"Job not found: {job_id}")
        filters = self.store.get_settings().filters
        llm, _ = self._resolve_llm()
        return await generate_job_pitch(llm, row, filters)

    async def daily_brief(self) -> dict[str, Any]:
        now = self._now_fn()
        filters = self.store.get_settings().filters
        jobs = self.list_jobs(page=1, page_size=5000)
        today = now.date().isoformat()
        buckets = _count_buckets(jobs)
        buckets["today"] = sum(1 for j in jobs if j.get("dateGroup") == today)
        facets = {"todayIso": today, "buckets": buckets, "totalAll": len(jobs)}
        llm, _ = self._resolve_llm()
        return await generate_daily_brief(llm, jobs, facets, filters)

    def export_json(self, path: str | Path) -> Path:
        p = Path(path)
        p.write_text(json.dumps(self.list_jobs(page_size=5000), indent=2), encoding="utf-8")
        return p

    def export_csv(self, path: str | Path) -> Path:
        p = Path(path)
        jobs = self.list_jobs(page_size=5000)
        cols = ["score", "bucket", "validity", "title", "company", "location", "workMode", "directApply", "salaryLpa", "ghostScore", "dateGroup"]
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(jobs)
        return p

    def status(self) -> dict[str, Any]:
        secrets = self._resolve_secrets()
        llm, model = self._resolve_llm()
        return {
            "aiReady": llm is not None,
            "aiModel": model,
            "aiEverywhere": self.config.ai_everywhere,
            "keys": {
                "jsearch": bool(secrets["JSEARCH_API_KEY"]),
                "adzuna": bool(secrets["ADZUNA_APP_ID"] and secrets["ADZUNA_APP_KEY"]),
                "jooble": bool(secrets["JOOBLE_API_KEY"]),
            },
            "dbPath": self.config.db_path,
            "watchlistCount": len(self.store.list_career_sites()),
            "totalJobs": self.store.list_jobs(page=1, page_size=1)[1],
        }


def _count_buckets(jobs: list[dict[str, Any]]) -> dict[str, int]:
    buckets = {"strong": 0, "good": 0, "stretch": 0, "low": 0, "needs_jd": 0, "invalid": 0}
    for j in jobs:
        bk = j.get("bucket", "low")
        if bk in buckets:
            buckets[bk] += 1
    return buckets


def sdk_status_summary(s: Settings, store: Store) -> dict[str, Any]:
    """Returns SDK setup snippet, CLI commands, and key readiness (never exposes secret values)."""
    has_llm = bool(
        getattr(s, "GEMINI_API_KEY", "") or getattr(s, "OPENAI_API_KEY", "")
        or getattr(s, "OPENROUTER_API_KEY", "") or getattr(s, "LLM_PROVIDER", "") == "mock"
        or os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("OPENROUTER_API_KEY")
    )
    has_jsearch = bool(getattr(s, "JSEARCH_API_KEY", "") or os.getenv("JSEARCH_API_KEY"))
    has_adzuna = bool((getattr(s, "ADZUNA_APP_ID", "") or os.getenv("ADZUNA_APP_ID"))
                      and (getattr(s, "ADZUNA_APP_KEY", "") or os.getenv("ADZUNA_APP_KEY")))
    has_jooble = bool(getattr(s, "JOOBLE_API_KEY", "") or os.getenv("JOOBLE_API_KEY"))
    snippet = (
        "import asyncio\n"
        "from app.jobradar.sdk import EngineConfig, JobSearchEngine\n\n"
        "async def main():\n"
        "    engine = JobSearchEngine(EngineConfig(\n"
        "        roles=[\"AI Engineer\", \"Backend Engineer\"],\n"
        "        skills=[\"Python\", \"FastAPI\", \"RAG\", \"Docker\"],\n"
        "        locations=[\"India\", \"Bengaluru\", \"Remote\"],\n"
        "        llm_provider=\"gemini\",  # or openai / openrouter / mock\n"
        "        db_path=\"jobradar.db\",\n"
        "    ))\n"
        "    res = await engine.search(\"remote AI engineer jobs in India posted today\")\n"
        "    print(\"Buckets:\", res[\"buckets\"])\n"
        "    brief = await engine.daily_brief()\n"
        "    print(brief[\"headline\"])\n\n"
        "asyncio.run(main())"
    )
    cli_commands = [
        "cd backend && uv run python -m app.jobradar.sdk_cli setup",
        "uv run python -m app.jobradar.sdk_cli search \"remote AI engineer jobs in India\"",
        "uv run python -m app.jobradar.sdk_cli scan https://boards.greenhouse.io/razorpay",
        "uv run python -m app.jobradar.sdk_cli brief",
        "uv run python -m app.jobradar.sdk_cli export jobs.csv",
    ]
    return {
        "sdkModule": "app.jobradar.sdk.JobSearchEngine",
        "cliModule": "python -m app.jobradar.sdk_cli",
        "envVars": [
            {"name": "GEMINI_API_KEY / OPENAI_API_KEY / OPENROUTER_API_KEY", "configured": has_llm,
             "purpose": "Unlocks AI search parsing, AI role expansion, AI JD audit, AI website extraction, AI pitches & daily brief."},
            {"name": "JSEARCH_API_KEY", "configured": has_jsearch,
             "purpose": "Unlocks live LinkedIn, Naukri, Indeed, Foundit & Glassdoor results via Google for Jobs."},
            {"name": "ADZUNA_APP_ID + ADZUNA_APP_KEY", "configured": has_adzuna,
             "purpose": "Adds Adzuna India/global listings with salary metadata."},
            {"name": "JOOBLE_API_KEY", "configured": has_jooble,
             "purpose": "Adds Jooble aggregator listings."},
        ],
        "freeSourcesAlwaysOn": ["Remotive", "Himalayas", "Arbeitnow", "Remote OK", "Greenhouse / Lever / Ashby / Watchlist"],
        "watchlistCount": len(store.list_career_sites()),
        "pythonSnippet": snippet,
        "cliCommands": cli_commands,
    }
