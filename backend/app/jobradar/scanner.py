"""Scan Entire Website / Career Page Engine.

Discovery order (respects netguard SafeHttp — public HTTPS only, DNS pinned, size capped):
1. Detect embedded/linked public ATS boards (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee)
   and pull their live JSON feeds.
2. Parse schema.org/JobPosting JSON-LD directly from the given URL (handles @graph arrays).
3. Inspect robots.txt / sitemap.xml for job posting links (bounded sample) and parse their JobPosting JSON-LD.
4. Keep non-job / stub pages as flagged candidates so the UI shows what was skipped and why.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..jobradar.models import RawJob
from .pipeline.normalise import html_to_text
from .plugins.netguard import SafeHttp
from .sources.ashby import AshbySource
from .sources.base import USER_AGENT, SourceContext, SourceError
from .sources.greenhouse import GreenhouseSource
from .sources.lever import LeverSource
from .sources.util import parse_time

MAX_SITEMAP_PAGES = 8
MAX_HTML_BYTES = 1_500_000

ATS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("greenhouse", re.compile(r"https?://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]{2,80})", re.I)),
    ("lever", re.compile(r"https?://jobs(?:\.eu)?\.lever\.co/([A-Za-z0-9_-]{2,80})", re.I)),
    ("ashby", re.compile(r"https?://jobs\.ashbyhq\.com/([A-Za-z0-9_.-]{2,80})", re.I)),
    ("workable", re.compile(r"https?://apply\.workable\.com/([A-Za-z0-9_-]{2,80})", re.I)),
    ("smartrecruiters", re.compile(r"https?://(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]{2,80})", re.I)),
    ("recruitee", re.compile(r"https?://([a-z0-9-]{2,60})\.recruitee\.com(?:/|$)", re.I)),
)

JSONLD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)
SITEMAP_LOC_RE = re.compile(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", re.I)
JOB_URL_HINT = re.compile(r"/(?:jobs?|careers?|openings?|positions?|roles?|vacancies|opportunities)/", re.I)
HREF_RE = re.compile(r'href=["\']([^"\'#]+)["\']', re.I)
DENY_HOSTS = ("linkedin.com", "naukri.com")


def detect_ats_links(html: str, url: str = "") -> list[tuple[str, str]]:
    """Returns deduplicated (provider, slug) pairs found inside a URL or page HTML."""
    hay = f"{url}\n{html}"
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for provider, pat in ATS_PATTERNS:
        for m in pat.finditer(hay):
            slug = m.group(1).strip().strip("/").lower()
            if slug in ("api", "v1", "embed", "static", "assets", "jobs", "careers", "www"):
                continue
            pair = (provider, slug)
            if pair not in seen:
                seen.add(pair)
                out.append(pair)
    return out[:6]


def _iter_jobpostings(obj: Any):
    if isinstance(obj, list):
        for item in obj:
            yield from _iter_jobpostings(item)
    elif isinstance(obj, dict):
        t = obj.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(str(x).lower() == "jobposting" for x in types):
            yield obj
        if "@graph" in obj:
            yield from _iter_jobpostings(obj["@graph"])


def _loc_from_posting(jp: dict[str, Any]) -> str:
    parts: list[str] = []
    remote = str(jp.get("jobLocationType") or "").upper() == "TELECOMMUTE"
    loc = jp.get("jobLocation")
    locs = loc if isinstance(loc, list) else ([loc] if isinstance(loc, dict) else [])
    for item in locs:
        addr = item.get("address") if isinstance(item, dict) else None
        if isinstance(addr, dict):
            s = ", ".join(str(addr.get(k) or "").strip() for k in ("addressLocality", "addressRegion", "addressCountry") if addr.get(k))
            if s:
                parts.append(s)
    req = jp.get("applicantLocationRequirements")
    reqs = req if isinstance(req, list) else ([req] if isinstance(req, dict) else [])
    for r in reqs:
        name = str(r.get("name") or "").strip() if isinstance(r, dict) else ""
        if name and name not in parts:
            parts.append(name)
    out = "; ".join(dict.fromkeys(parts))
    if remote:
        return f"Remote, {out}" if out and "remote" not in out.lower() else (out or "Remote")
    return out


def _salary_from_posting(jp: dict[str, Any]) -> str:
    bs = jp.get("baseSalary")
    if not isinstance(bs, dict):
        return ""
    cur = str(bs.get("currency") or "").strip()
    val = bs.get("value")
    if isinstance(val, dict):
        lo, hi = val.get("minValue"), val.get("maxValue")
        unit = str(val.get("unitText") or "").lower()
        single = val.get("value")
        if lo is not None and hi is not None:
            return f"{cur} {lo}-{hi} {unit}".strip()
        if single is not None:
            return f"{cur} {single} {unit}".strip()
    elif val is not None:
        return f"{cur} {val}".strip()
    return ""


def parse_jsonld_jobs(html: str, page_url: str) -> tuple[list[RawJob], list[str]]:
    """Extracts schema.org/JobPosting entries and any expired validThrough notes."""
    jobs: list[RawJob] = []
    expired_notes: list[str] = []
    for raw_block in JSONLD_RE.findall(html):
        try:
            data = json.loads(raw_block.strip())
        except ValueError:
            continue
        for jp in _iter_jobpostings(data):
            title = str(jp.get("title") or "").strip()
            if not title:
                continue
            org = jp.get("hiringOrganization")
            company = str(org.get("name") or "").strip() if isinstance(org, dict) else ""
            desc = str(jp.get("description") or "")
            url = str(jp.get("url") or page_url).strip()
            if not url.startswith(("http://", "https://")):
                url = page_url
            vt = str(jp.get("validThrough") or "").strip()
            if vt:
                expired_notes.append(vt)
            jobs.append(RawJob(
                source="website_scan",
                url=url,
                title=title,
                company=company,
                location=_loc_from_posting(jp),
                description=desc,
                posted_at=parse_time(jp.get("datePosted")),
                salary=_salary_from_posting(jp),
                external_id=str(jp.get("identifier") or ""),
            ))
    return jobs, expired_notes


def discover_job_links(html: str, base_url: str, *, limit: int = MAX_SITEMAP_PAGES) -> list[str]:
    """Extracts same-origin links that look like individual job postings."""
    base_host = urlsplit(base_url).hostname or ""
    seen: set[str] = set()
    out: list[str] = []
    for href in HREF_RE.findall(html):
        full = urljoin(base_url, href.strip())
        sp = urlsplit(full)
        if sp.scheme not in ("http", "https") or sp.hostname != base_host:
            continue
        if any(h in (sp.hostname or "").lower() for h in DENY_HOSTS):
            continue
        if not JOB_URL_HINT.search(sp.path):
            continue
        if full == base_url or full in seen:
            continue
        seen.add(full)
        out.append(full)
        if len(out) >= limit:
            break
    return out


async def _fetch_text(http: SafeHttp, url: str, timeout: float = 12.0) -> str:
    res = await http.request(
        "GET", url, allowed_hosts=None, deny_hosts=DENY_HOSTS, timeout=timeout,
        headers={"User-Agent": USER_AGENT}, max_bytes=MAX_HTML_BYTES,
    )
    if res.status_code >= 400:
        raise SourceError("http", f"HTTP {res.status_code}")
    return res.text


async def scan_website(
    url: str,
    http: SafeHttp,
    src_ctx: SourceContext,
    since: datetime,
    *,
    max_pages: int = MAX_SITEMAP_PAGES,
    llm: Any = None,
) -> dict[str, Any]:
    """Scans a company website/careers URL and returns {jobs, steps, detectedAts, warnings}."""
    target = url.strip()
    sp = urlsplit(target)
    if sp.scheme not in ("http", "https") or not sp.hostname:
        raise SourceError("bad_request", "Enter a full website URL starting with https://")
    if any(h in sp.hostname.lower() for h in DENY_HOSTS):
        raise SourceError("blocked", "LinkedIn and Naukri cannot be crawled directly. Use JSearch or Gmail alerts.")

    steps: list[str] = []
    warnings: list[str] = []
    jobs: list[RawJob] = []
    detected_ats: list[dict[str, str]] = []
    origin = f"{sp.scheme}://{sp.netloc}"

    # 1. Fetch main page HTML
    html = ""
    try:
        html = await _fetch_text(http, target)
        steps.append(f"Fetched {target} ({len(html):,} chars)")
    except SourceError as e:
        warnings.append(f"Could not read {target}: {e.text}")
        steps.append(f"Main page fetch failed: {e.text}")

    # 2. Detect ATS boards (in URL or HTML) and fetch their structured JSON feeds
    ats_pairs = detect_ats_links(html, target)
    if ats_pairs:
        steps.append("Detected ATS boards: " + ", ".join(f"{p}:{s}" for p, s in ats_pairs))
        for provider, slug in ats_pairs:
            detected_ats.append({"provider": provider, "slug": slug})
            try:
                if provider == "greenhouse":
                    jobs += await GreenhouseSource([slug], src_ctx).fetch(since)
                elif provider == "lever":
                    jobs += await LeverSource([slug], src_ctx).fetch(since)
                elif provider == "ashby":
                    jobs += await AshbySource([slug], src_ctx).fetch(since)
                else:
                    from .plugins.builtin.more_sources import Recruitee, SmartRecruiters, Workable
                    from .plugins.base import PluginContext
                    plug_map = {"workable": Workable(), "smartrecruiters": SmartRecruiters(), "recruitee": Recruitee()}
                    plug = plug_map[provider]
                    pctx = PluginContext(
                        source=src_ctx, http=http, secrets={}, agent=None,
                        log=lambda *a: None, warn=warnings.append, now=since, instance_id=f"scan-{provider}",
                    )
                    jobs += await plug.fetch(plug.configure({"companies": [slug]}), pctx, since)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"{provider}/{slug}: {getattr(e, 'text', type(e).__name__)}")

    # 3. Parse JSON-LD JobPosting on main page
    if html:
        direct_jobs, _ = parse_jsonld_jobs(html, target)
        if direct_jobs:
            steps.append(f"Parsed {len(direct_jobs)} schema.org/JobPosting listing(s) from page")
            jobs += direct_jobs

    # 4. If no structured ATS jobs yet, check sitemap.xml and job-like links on the page
    if not jobs:
        candidates: list[str] = []
        try:
            sm = await _fetch_text(http, f"{origin}/sitemap.xml", timeout=8.0)
            sm_urls = [u for u in SITEMAP_LOC_RE.findall(sm) if JOB_URL_HINT.search(urlsplit(u).path)]
            if sm_urls:
                steps.append(f"Found {len(sm_urls)} job URL(s) in sitemap.xml (checking up to {max_pages})")
                candidates.extend(sm_urls[:max_pages])
        except SourceError:
            pass
        if html and len(candidates) < max_pages:
            extra = discover_job_links(html, target, limit=max_pages - len(candidates))
            if extra:
                steps.append(f"Discovered {len(extra)} job-like link(s) on careers page")
                candidates.extend(extra)

        for link in list(dict.fromkeys(candidates))[:max_pages]:
            try:
                page = await _fetch_text(http, link, timeout=8.0)
                found, _ = parse_jsonld_jobs(page, link)
                if found:
                    jobs += found
                elif llm is not None:
                    ai_jobs = await _ai_extract(llm, page, link, sp.hostname.split(".")[0].title())
                    if ai_jobs:
                        steps.append(f"AI extracted {len(ai_jobs)} job(s) from {link}")
                        jobs += ai_jobs
                if not found and llm is None:
                    text = html_to_text(page)[:4000]
                    title = sp.hostname
                    tm = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
                    if tm:
                        title = re.sub(r"\s+", " ", html_to_text(tm.group(1))).strip()[:160]
                    jobs.append(RawJob(source="website_scan", url=link, title=title, company=sp.hostname.split(".")[0].title(),
                                       description=text, posted_at=None))
            except SourceError as e:
                warnings.append(f"Skipped {link}: {e.text}")

    # 4b. AI extraction fallback on main careers page when ATS/JSON-LD/sitemap yielded nothing
    if not jobs and html and llm is not None:
        ai_jobs = await _ai_extract(llm, html, target, sp.hostname.split(".")[0].title())
        if ai_jobs:
            steps.append(f"AI extracted {len(ai_jobs)} job opening(s) directly from page text")
            jobs += ai_jobs

    # 5. Final fallback: return the scanned page itself so user gets feedback instead of silent empty run
    if not jobs and html:
        steps.append("No ATS feed or JobPosting markup found; added page for validity inspection")
        text = html_to_text(html)[:4000]
        tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = re.sub(r"\s+", " ", html_to_text(tm.group(1))).strip()[:160] if tm else sp.hostname
        jobs.append(RawJob(source="website_scan", url=target, title=title, company=sp.hostname.split(".")[0].title(),
                           description=text, posted_at=None))

    if not steps:
        steps.append("Scan finished with no readable pages")

    return {"url": target, "jobs": jobs, "steps": steps, "detectedAts": detected_ats, "warnings": warnings}


async def _ai_extract(llm: Any, html: str, page_url: str, fallback_company: str) -> list[RawJob]:
    from .ai_copilot import extract_jobs_from_html_ai

    return await extract_jobs_from_html_ai(llm, html, page_url, fallback_company)
