"""Paste-a-link: add one job by URL (and optionally its JD text).

Greenhouse, Lever and Ashby links are read through their public APIs. LinkedIn and Naukri pages are never opened:
for those, paste the JD text. Other career pages are fetched once and reduced to text, unless you paste the text.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .models import RawJob
from .pipeline.normalise import html_to_text
from .sources.ashby import API as ASHBY_API, parse_ashby
from .sources.base import SourceContext, SourceError
from .sources.greenhouse import API as GH_API, parse_greenhouse
from .sources.lever import API as LEVER_API, parse_lever

GH = re.compile(r"^https?://(?:boards|job-boards)\.greenhouse\.io/([\w.-]+)/jobs/(\d+)", re.I)
LEVER = re.compile(r"^https?://jobs\.lever\.co/([\w.-]+)/([\w-]+)", re.I)
ASHBY = re.compile(r"^https?://jobs\.ashbyhq\.com/([\w.-]+)/([\w-]+)", re.I)
NO_FETCH = ("linkedin.com", "naukri.com")


class PasteError(Exception):
    pass


def _from_text(url: str, text: str) -> RawJob:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title = next((ln for ln in lines if len(ln) <= 120), "Pasted job")
    host = (urlparse(url).hostname or "").removeprefix("www.")
    company = host.split(".")[0].title() if host and not any(h in host for h in NO_FETCH) else ""
    loc = next((ln for ln in lines[1:6] if re.search(r"\b(?:remote|india|bengaluru|bangalore|hyderabad|chennai|pune|"
                                                       r"mumbai|delhi|gurugram|noida)\b", ln, re.I)), "")
    return RawJob(source="paste", url=url, title=title, company=company, location=loc[:120], description=text)


async def fetch_pasted(url: str, text: str, ctx: SourceContext) -> RawJob:
    url = url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise PasteError("The link must start with http:// or https://.")
    host = (urlparse(url).hostname or "").lower()
    try:
        if m := GH.match(url):
            data = await ctx.get_json(f"{GH_API}/{m.group(1)}/jobs/{m.group(2)}", params={"content": "true"})
            jobs = parse_greenhouse({"jobs": [data]}, m.group(1))
        elif m := LEVER.match(url):
            data = await ctx.get_json(f"{LEVER_API}/{m.group(1)}/{m.group(2)}", params={"mode": "json"})
            jobs = parse_lever([data], m.group(1))
        elif m := ASHBY.match(url):
            data = await ctx.get_json(f"{ASHBY_API}/{m.group(1)}")
            jobs = [j for j in parse_ashby(data, m.group(1)) if m.group(2) in j.url]
        elif text.strip():
            return _from_text(url, text)
        elif any(h in host for h in NO_FETCH):
            raise PasteError("Job Radar does not open LinkedIn or Naukri pages. Paste the JD text with the link.")
        else:
            res = await ctx.get(url)
            body = res.text[:500_000]
            title_m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
            page_text = html_to_text(re.sub(r"<(script|style)\b.*?</\1>", " ", body, flags=re.I | re.S))
            job = _from_text(url, page_text)
            if title_m:
                job.title = " ".join(html_to_text(title_m.group(1)).split())[:200] or job.title
            return job
    except SourceError as e:
        raise PasteError(f"Could not read that link ({e.code}). Paste the JD text instead.") from None
    if not jobs:
        raise PasteError("That job was not found on the board. Paste the JD text instead.")
    job = jobs[0]
    job.source, job.url = "paste", url
    if text.strip() and len(text) > len(job.description):
        job.description = text
    return job
