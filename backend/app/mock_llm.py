"""Offline, deterministic stand-in for an LLM (LLM_PROVIDER=mock).

It answers each task from the structured `inputs` the service passes, never from the prompt text, and never calls the
network. The heuristics are deliberately simple: good enough for tests, local demos and the sample role pack, not a
replacement for a real model. Every rewrite it makes only reorders content and repeats terms the resume already has,
so it always passes the fabrication guard.
"""
import re
from typing import Any, TypeVar

from pydantic import BaseModel

from .outreach import template_outreach
from .schemas import (
    JD, Change, Education, Experience, Fit, FitItem, FixerOutput, KeywordSyn, Link, Outreach, Project, Resume, SkillGroup,
)
from .text import match_keyword, resume_to_text, stem, tokenize

T = TypeVar("T", bound=BaseModel)

# term -> synonyms. Ambiguous short words (Go, C, R) are left out on purpose: they match ordinary English.
VOCAB: dict[str, list[str]] = {
    "Python": [], "Java": [], "Golang": [], "JavaScript": ["JS"], "TypeScript": ["TS"], "SQL": [], "Bash": ["shell scripting"],
    "PowerShell": [], "Linux": ["Unix"], "AWS": ["Amazon Web Services"], "Azure": [], "GCP": ["Google Cloud"],
    "Docker": ["containers"], "Kubernetes": ["K8s"], "Helm": [], "Terraform": ["infrastructure as code", "IaC"],
    "Ansible": [], "Jenkins": [], "GitHub Actions": [], "CI/CD": ["continuous integration", "continuous delivery"],
    "Prometheus": [], "Grafana": [], "Datadog": [], "Splunk": [], "ELK": ["Elasticsearch", "Kibana"],
    "observability": [], "monitoring": [], "alerting": ["alerts"], "incident management": ["incident response", "incidents"],
    "on-call": ["on call"], "SLO": ["service level objectives"], "SRE": ["site reliability engineering", "site reliability"],
    "root cause analysis": ["RCA"], "automation": ["automated", "automate"], "scripting": ["scripts"],
    "REST APIs": ["REST", "API", "APIs"], "FastAPI": [], "Flask": [], "Django": [], "Node.js": ["Node"], "React": [],
    "microservices": [], "PostgreSQL": ["Postgres"], "MySQL": [], "MongoDB": [], "Redis": [], "Kafka": [],
    "Spark": ["PySpark"], "Databricks": [], "Airflow": [], "machine learning": ["ML"], "deep learning": [],
    "LLM": ["large language models", "LLMs"], "generative AI": ["GenAI"], "RAG": ["retrieval-augmented generation"],
    "LangChain": [], "LangGraph": [], "vector database": ["vector store", "Qdrant", "Pinecone"],
    "prompt engineering": ["prompts"], "AI agents": ["agentic", "agents"], "MCP": ["Model Context Protocol"],
    "PyTorch": [], "TensorFlow": [], "scikit-learn": ["sklearn"], "NLP": ["natural language processing"],
    "Hugging Face": [], "ServiceNow": [], "ITIL": [], "Git": [], "Agile": ["Scrum"], "unit testing": ["pytest", "tests"],
    "system design": [], "data structures": [], "algorithms": [], "distributed systems": [], "networking": ["TCP/IP", "DNS"],
    "security": [], "Figma": [], "prototyping": ["prototypes"], "user research": ["usability"], "design systems": [],
    "accessibility": ["WCAG"], "usability testing": [], "analytics": [], "B2B SaaS": ["SaaS"],
    "stakeholder management": ["stakeholders"], "communication": [],
}

# A JD term the resume supports in meaning without naming it: term -> words that count as evidence for it.
# Kept conservative on purpose; the mock only ever names a term when one of these words is already in the resume.
SUPPORTED_BY: dict[str, list[str]] = {
    "monitoring": ["Grafana", "Prometheus", "Datadog", "Splunk", "dashboards", "alerts"],
    "observability": ["Grafana", "Prometheus", "Datadog", "OpenTelemetry", "dashboards"],
    "alerting": ["alerts", "PagerDuty"],
    "CI/CD": ["GitHub Actions", "Jenkins", "GitLab CI", "Azure DevOps"],
    "REST APIs": ["FastAPI", "Flask", "Django", "Express"],
}

HEADINGS = {
    "summary": "summary", "profile": "summary", "professional summary": "summary", "about": "summary", "objective": "summary",
    "skills": "skills", "technical skills": "skills", "core skills": "skills",
    "experience": "experience", "work experience": "experience", "professional experience": "experience", "employment": "experience",
    "projects": "projects", "personal projects": "projects",
    "education": "education",
    "certifications": "certifications", "certificates": "certifications", "licenses & certifications": "certifications",
}

BULLET = re.compile(r"^\s*[•\-*–·▪]\s+")
SEP = re.compile(r"\s+[·|—–]\s+|\s{2,}|\s+\|\s+")
YEAR = re.compile(r"\b(19|20)\d{2}\b|present|current", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
URL = re.compile(r"(?:https?://)?(?:www\.)?(?:linkedin\.com|github\.com|[\w-]+\.(?:dev|io|me))/[\w/.-]*", re.I)


def _heading(line: str) -> str | None:
    key = re.sub(r"[:\s]+$", "", line.strip()).lower()
    return HEADINGS.get(key)


def _parts(line: str) -> list[str]:
    return [p.strip() for p in SEP.split(line.strip()) if p.strip()]


DATE_RANGE = re.compile(
    r"((?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2})\s*(?:[–—-]|to)\s*((?:[A-Za-z]{3,9}\.?\s+)?(?:19|20)\d{2}|present|current|now)",
    re.I,
)


def _split_dated(line: str) -> tuple[list[str], str, str]:
    """Header parts without the date range, plus (start, end)."""
    m = DATE_RANGE.search(line)
    if m:
        rest = (line[: m.start()] + "  " + line[m.end():]).strip()
        parts = [p for p in _parts(rest) if p and not re.fullmatch(r"[·|—–-]+", p)]
        return parts, m.group(1).strip(), m.group(2).strip()
    parts = _parts(line)
    date_i = next((i for i, x in enumerate(parts) if YEAR.search(x)), None)
    if date_i is None:
        return parts, "", ""
    start, end = _dates(parts[date_i])
    return [x for i, x in enumerate(parts) if i != date_i], start, end


def _dates(s: str) -> tuple[str, str]:
    bits = [b.strip() for b in re.split(r"\s*[–—-]\s*|\s+to\s+", s) if b.strip()]
    if len(bits) >= 2:
        return bits[0], bits[1]
    return (bits[0], bits[0]) if bits else ("", "")


def structure(text: str) -> Resume:
    lines = [ln.rstrip() for ln in text.splitlines()]
    r = Resume()
    head: list[str] = []
    section = None
    body: dict[str, list[str]] = {}
    for ln in lines:
        if not ln.strip():
            continue
        h = _heading(ln)
        if h:
            section = h
            body.setdefault(h, [])
            continue
        if section is None:
            head.append(ln.strip())
        else:
            body[section].append(ln)

    if head:
        r.name = head[0]
    joined = " ".join(head)
    if m := EMAIL.search(joined):
        r.email = m.group(0)
    if m := PHONE.search(EMAIL.sub("", joined)):
        r.phone = m.group(0).strip()
    for m in URL.finditer(joined):
        u = m.group(0)
        r.links.append(Link(label="LinkedIn" if "linkedin" in u.lower() else "GitHub" if "github" in u.lower() else "Link", url=u))
    for h in head[1:]:
        if not EMAIL.search(h) and not PHONE.search(h) and not URL.search(h):
            r.headline = h
            break

    r.summary = " ".join(x.strip() for x in body.get("summary", []))

    for ln in body.get("skills", []):
        ln = BULLET.sub("", ln).strip()
        group, rest = ("", ln)
        if ":" in ln:
            group, rest = (x.strip() for x in ln.split(":", 1))
        items = [x.strip() for x in re.split(r"\s*[,·•|;]\s*", rest) if x.strip()]
        if items:
            r.skills.append(SkillGroup(group=group, items=items))

    def blocks(name: str) -> list[tuple[str, list[str]]]:
        out: list[tuple[str, list[str]]] = []
        for ln in body.get(name, []):
            if BULLET.match(ln) and out:
                out[-1][1].append(BULLET.sub("", ln).strip())
            elif out and not YEAR.search(ln) and name == "experience":
                out[-1][1].append(ln.strip())  # wrapped line without a bullet marker
            else:
                out.append((ln.strip(), []))
        return out

    for header, bullets in blocks("experience"):
        rest, start, end = _split_dated(header)
        r.experience.append(Experience(
            title=rest[0] if rest else header, company=rest[1] if len(rest) > 1 else "",
            location=rest[2] if len(rest) > 2 else None, start=start, end=end, bullets=bullets,
        ))

    for header, bullets in blocks("projects"):
        url = (m.group(0) if (m := URL.search(header)) else None)
        h = URL.sub("", header).strip()
        stack: list[str] = []
        if m2 := re.search(r"\(([^)]*)\)", h):
            stack = [x.strip() for x in m2.group(1).split(",") if x.strip()]
            h = h[: m2.start()].strip()
        p = _parts(h)
        if len(p) > 1 and not stack:
            stack = [x.strip() for x in re.split(r",\s*", p[1]) if x.strip()]
        r.projects.append(Project(name=p[0] if p else h, stack=stack, url=url, bullets=bullets))

    for ln in body.get("education", []):
        rest, start, end = _split_dated(BULLET.sub("", ln))
        cgpa = next((x for x in rest if re.search(r"cgpa|gpa", x, re.I)), None)
        rest = [x for x in rest if x != cgpa]
        r.education.append(Education(degree=rest[0] if rest else "", school=rest[1] if len(rest) > 1 else "",
                                     start=start, end=end, cgpa=cgpa))

    r.certifications = [BULLET.sub("", x).strip() for x in body.get("certifications", []) if x.strip()]
    return r


MUST = re.compile(r"must|required|requirements|qualifications|looking for|you have|you'll need|you will need|strong|proficien", re.I)
NICE = re.compile(r"bonus|nice to have|plus|preferred|good to have", re.I)


def analyze_jd(text: str) -> JD:
    jd = JD()
    flat = " ".join(text.split())
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    role_noun = re.compile(r"engineer|developer|designer|manager|analyst|scientist|architect|consultant|specialist|lead", re.I)
    if first and len(first.split()) <= 10 and role_noun.search(first):
        jd.title = re.split(r"[,(]", first)[0].strip()
    elif m := re.search(r"looking for an? ([A-Z][\w/&+ -]{2,60}?) to\b", flat):
        jd.title = m.group(1).strip()
    if m := re.search(r"(\d+)\s*\+?\s*(?:-\s*\d+\s*)?\+?\s*years", flat, re.I):
        jd.yearsRequired = float(m.group(1))
    for word, level in [("intern", "intern"), ("junior", "junior"), ("entry", "junior"), ("senior", "senior"),
                        ("lead", "lead"), ("principal", "principal"), ("staff", "staff")]:
        if re.search(rf"\b{word}\b", jd.title or flat[:200], re.I):
            jd.seniority = level
            break
    if not jd.seniority and jd.yearsRequired is not None and jd.yearsRequired <= 2:
        jd.seniority = "junior"

    mode = ""
    must: list[str] = []
    nice: list[str] = []
    other: list[str] = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        is_bullet = bool(BULLET.match(ln))
        if not is_bullet and len(ln.split()) <= 8:  # a short heading switches the mode
            mode = "nice" if NICE.search(ln) else "must" if MUST.search(ln) else "resp" if re.search(r"do|responsib|role", ln, re.I) else mode
        line_mode = "nice" if NICE.search(ln) else "must" if MUST.search(ln) else mode
        if is_bullet and line_mode == "resp":
            jd.responsibilities.append(BULLET.sub("", ln))
        for term, syns in VOCAB.items():
            if match_keyword(ln, term, syns):
                bucket = nice if line_mode == "nice" else must if line_mode == "must" else other
                if term not in must + nice + other:
                    bucket.append(term)
    jd.mustHave, jd.niceToHave = must, nice
    jd.keywordsWithSynonyms = [
        KeywordSyn(term=t, synonyms=VOCAB[t][:4], weight=3 if t in must else 1 if t in nice else 2) for t in must + other + nice
    ]
    return jd


def _lines(r: Resume) -> list[str]:
    return [ln for ln in resume_to_text(r).splitlines() if ln.strip()]


def requirements_fit(resume: Resume, jd: JD) -> Fit:
    syn = {k.term: k.synonyms for k in jd.keywordsWithSynonyms}
    items: list[FitItem] = []
    lines = _lines(resume)
    for req in jd.mustHave:
        hit = next((ln for ln in lines if match_keyword(ln, req, syn.get(req, []))), None)
        items.append(FitItem(requirement=req, status="met" if hit else "not_met", evidence=hit.lstrip("- ") if hit else None))
    stop = {"and", "the", "for", "with", "of", "a", "an", "to", "in"}
    want = {stem(t) for t in tokenize(jd.title) if t not in stop}
    have = {stem(t) for t in tokenize(" ".join([resume.headline, *(e.title for e in resume.experience)])) if t not in stop}
    rel = len(want & have) / len(want) if want else 0.5
    return Fit(items=items, titleDomainRelevance=round(max(0.2, min(1.0, rel)), 2), notes="Offline mock assessment.")


def rewrite(resume: Resume, jd: JD, ticked: list[str], missing: list[str] | None = None) -> FixerOutput:
    missing = missing or []
    out = resume.model_copy(deep=True)
    changes: list[Change] = []
    terms = [*jd.mustHave, *(k.term for k in jd.keywordsWithSynonyms), *jd.niceToHave]
    syn = {k.term: k.synonyms for k in jd.keywordsWithSynonyms}

    def hits(s: str) -> int:
        return sum(1 for t in dict.fromkeys(terms) if match_keyword(s, t, syn.get(t, [])))

    for g in out.skills:
        before = ", ".join(g.items)
        g.items = sorted(g.items, key=lambda s: -hits(s))
        if ", ".join(g.items) != before:
            changes.append(Change(field=f"skills.{g.group or 'skills'}", before=before, after=", ".join(g.items),
                                  reason="Skills the job asks for are listed first."))
    out.skills.sort(key=lambda g: -sum(hits(s) for s in g.items))

    for e in out.experience:
        before = list(e.bullets)
        e.bullets = sorted(e.bullets, key=lambda b: -hits(b))
        if e.bullets != before:
            changes.append(Change(field=f"experience.{e.company}", before=before[0] if before else "",
                                  after=e.bullets[0], reason="The most relevant bullet now comes first."))

    text = resume_to_text(resume)
    covered = [t for t in dict.fromkeys(terms) if match_keyword(text, t, syn.get(t, []))][:6]
    supported: dict[str, str] = {}
    for t in dict.fromkeys([*missing, *terms]):
        if t in covered or t in supported or match_keyword(text, t, syn.get(t, [])):
            continue
        ev = next((w for w in SUPPORTED_BY.get(t, []) if match_keyword(text, w)), None)
        if ev:
            supported[t] = ev
    sentences: list[str] = []
    if covered:
        sentences.append(f"Core strengths for this role: {', '.join(covered)}.")
    by_ev: dict[str, list[str]] = {}
    for t, ev in supported.items():
        by_ev.setdefault(ev, []).append(t)
    for ev, ts in by_ev.items():
        sentences.append(f"Hands-on {' and '.join(ts)} work with {ev}.")
    if sentences:
        before = out.summary
        out.summary = f"{out.summary.rstrip()} {' '.join(sentences)}".strip()
        changes.append(Change(field="summary", before=before, after=out.summary,
                              reason="Names the job's own terms that your resume already shows or supports."))

    if ticked:
        out.skills.append(SkillGroup(group="Also experienced with", items=list(dict.fromkeys(ticked))))
        changes.append(Change(field="skills", before="", after=", ".join(ticked), reason="Skills you confirmed you have."))
    return FixerOutput(resume=out, changes=changes)


class MockLLM:
    model = "mock"

    async def generate_json(
        self, *, system: str, prompt: str, json_schema: dict, model_cls: type[T],
        task: str = "", inputs: dict | None = None,
    ) -> T:
        i: dict[str, Any] = inputs or {}
        if task == "structure":
            result: BaseModel = structure(i["resumeText"])
        elif task == "jd":
            result = analyze_jd(i["jdText"])
        elif task == "fit":
            result = requirements_fit(i["resume"], i["jd"])
        elif task == "rewrite":
            result = rewrite(i["resume"], i["jd"], i.get("ticked", []), i.get("missing", []))
        elif task == "ping":
            return model_cls.model_validate({"ok": True})
        elif task == "outreach":
            result = template_outreach(i["resume"], i["jd"], i.get("company", ""), i.get("referrer", ""),
                                       i.get("jobUrl", ""), i.get("jobId", ""))
        elif task == "jobradar_triage":
            from .jobradar.pipeline.agents import mock_triage

            result = mock_triage(i)
        elif task == "jobradar_custom_ai":
            from .jobradar.plugins.custom.ai import mock_answer

            result = mock_answer(i)
        elif task == "jobradar_people":
            from .jobradar.people import fallback

            result = fallback("Engineer", i.get("company", ""))
        else:
            raise ValueError(f"mock provider: unknown task {task!r}")
        return model_cls.model_validate(result.model_dump())


__all__ = ["MockLLM", "Outreach", "structure", "analyze_jd", "requirements_fit", "rewrite"]
