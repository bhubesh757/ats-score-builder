"""AI job-title expansion: turns one target title into related titles, skills and search queries.

Falls back to curated role synonyms when no LLM key is set or the model fails, so it always answers fast.
"""
from __future__ import annotations

import re
from urllib.parse import quote_plus

from pydantic import BaseModel, Field

from ..llm import LLMClient, LLMError
from .pipeline.filters import ROLE_SYNONYMS

SYSTEM = (
    "You expand a job seeker's target job title into the real job titles, core technical keywords, and "
    "job-board search queries recruiters use across LinkedIn, Naukri, Indeed, Greenhouse, Lever, and Ashby. "
    "Keep titles concise (1-4 words), realistic, and deduplicated. Reply in JSON only."
)


class ExpandOut(BaseModel):
    roles: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)


SCHEMA = {
    "type": "object",
    "properties": {
        "roles": {"type": "array", "maxItems": 12, "items": {"type": "string"}},
        "keywords": {"type": "array", "maxItems": 15, "items": {"type": "string"}},
        "queries": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
    },
    "required": ["roles", "keywords", "queries"],
}

FALLBACK_KEYWORDS: dict[str, list[str]] = {
    "ai engineer": ["Python", "LLM", "RAG", "LangChain", "LangGraph", "PyTorch", "REST API", "MCP"],
    "genai engineer": ["Python", "LLM", "RAG", "LangChain", "LangGraph", "OpenAI", "Prompt Engineering", "FastAPI"],
    "ml engineer": ["Python", "PyTorch", "TensorFlow", "Scikit-learn", "MLOps", "SQL", "Docker"],
    "sre": ["Linux", "Kubernetes", "Docker", "Terraform", "CI/CD", "Prometheus", "AWS", "Python"],
    "devops engineer": ["AWS", "Kubernetes", "Docker", "Terraform", "CI/CD", "Linux", "GitHub Actions"],
    "cloud engineer": ["AWS", "Azure", "GCP", "Terraform", "Kubernetes", "Linux", "Networking"],
    "sde": ["Python", "TypeScript", "Java", "REST API", "SQL", "Git", "System Design", "Docker"],
    "software engineer": ["Python", "TypeScript", "REST API", "SQL", "Git", "Docker", "System Design"],
    "backend engineer": ["Python", "FastAPI", "Node.js", "PostgreSQL", "Redis", "REST API", "Docker"],
    "frontend engineer": ["React", "TypeScript", "JavaScript", "CSS", "HTML", "Next.js", "Testing"],
    "full stack engineer": ["React", "TypeScript", "Node.js", "Python", "PostgreSQL", "REST API", "Docker"],
    "data engineer": ["Python", "SQL", "Spark", "Airflow", "dbt", "Snowflake", "Kafka", "AWS"],
    "python developer": ["Python", "FastAPI", "Django", "REST API", "PostgreSQL", "Docker", "Pytest"],
    "qa engineer": ["Playwright", "Selenium", "Pytest", "API Testing", "CI/CD", "Python", "TypeScript"],
}


def _dedupe(items: list[str], limit: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()[:80]
        k = s.lower()
        if s and k not in seen:
            seen.add(k)
            out.append(s)
        if len(out) >= limit:
            break
    return out


def fallback_expand(title: str, skills: list[str] | None = None, location: str = "") -> dict:
    clean = re.sub(r"\s+", " ", title).strip()
    key = re.sub(r"[^a-z0-9/+ ]", " ", clean.lower()).strip()
    roles = [clean] if clean else []
    keywords: list[str] = list(skills or [])
    for syn_key, syns in ROLE_SYNONYMS.items():
        if syn_key == key or syn_key in key or key in syn_key or any(s in key for s in syns):
            roles.extend(s.title() if s.islower() and len(s) > 3 else s.upper() if len(s) <= 3 else s for s in syns)
            keywords.extend(FALLBACK_KEYWORDS.get(syn_key, []))
    if not roles and clean:
        roles = [clean]
    if clean and len(roles) < 4:
        base = re.sub(r"\b(senior|sr\.?|junior|jr\.?|lead|principal|staff|i+|1|2|3)\b", "", clean, flags=re.I).strip()
        if base:
            roles.extend([base, f"Senior {base}", f"{base} Developer", f"Applied {base}"])
    deduped_roles = _dedupe(roles, 10)
    deduped_kw = _dedupe(keywords, 12)
    loc_suffix = f" in {location.strip()}" if location.strip() else ""
    queries = _dedupe([f"{r}{loc_suffix}" for r in deduped_roles[:6]], 6)
    return {"roles": deduped_roles, "keywords": deduped_kw, "queries": queries, "fromAi": False}


async def expand_roles(llm: LLMClient | None, title: str, skills: list[str] | None = None,
                       location: str = "") -> dict:
    clean = re.sub(r"\s+", " ", title).strip()[:120]
    if not clean:
        return {"roles": [], "keywords": [], "queries": [], "fromAi": False}
    if llm is not None:
        prompt = (
            f"Target job title: {clean}\n"
            f"Known skills: {', '.join(skills or []) or 'not given'}\n"
            f"Preferred location: {location or 'India / Remote'}\n\n"
            "Return:\n"
            "- roles: 6 to 10 closely related job titles recruiters post for this role.\n"
            "- keywords: 6 to 12 core technical skills/tools commonly expected.\n"
            "- queries: 4 to 6 effective search queries for Google Jobs / JSearch / LinkedIn / Naukri / Indeed."
        )
        try:
            out = await llm.generate_json(system=SYSTEM, prompt=prompt, json_schema=SCHEMA, model_cls=ExpandOut,
                                          task="jobradar_expand", inputs={"title": clean})
            roles = _dedupe([clean, *out.roles], 12)
            keywords = _dedupe(out.keywords, 15)
            queries = _dedupe(out.queries, 8)
            if roles:
                return {"roles": roles, "keywords": keywords, "queries": queries, "fromAi": True}
        except (LLMError, ValueError):
            pass
    return fallback_expand(clean, skills, location)


def quick_search_urls(title: str, location: str = "India") -> list[dict]:
    """Direct search links for extra platforms beyond standard portals."""
    q = quote_plus(title.strip())
    loc = quote_plus(location.strip())
    return [
        {"portal": "LinkedIn", "url": f"https://www.linkedin.com/jobs/search/?keywords={q}&location={loc}&f_TPR=r604800"},
        {"portal": "Naukri", "url": f"https://www.naukri.com/jobs?k={q}&l={loc}&jobAge=7"},
        {"portal": "Indeed", "url": f"https://in.indeed.com/jobs?q={q}&l={loc}&fromage=7"},
        {"portal": "Google Jobs", "url": f"https://www.google.com/search?q={q}+jobs+in+{loc}&ibp=htl;jobs"},
    ]
