"""Built-in sources over public job APIs (FLOW-SPEC 2.1-2.3): Workable, SmartRecruiters, Recruitee, Remotive,
Arbeitnow, Remote OK, Himalayas, The Muse and Jooble. Each mapping is a plain function so it can be tested."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlsplit

from ...models import RawJob
from ...sources.base import SourceError
from ...sources.util import parse_time
from ..base import PluginContext, PluginError, SecretSpec
from .sources import BoardSource, Source, boolean, companies, integer, schema, strings, text, tidy

HOUR = 3600


def _parse_error(name: str) -> SourceError:
    return SourceError("parse", f"{name}: unexpected response shape")


def rows(data: Any, key: str, name: str) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise _parse_error(name)
    return [r for r in data[key] if isinstance(r, dict)]


def remote_location(value: str) -> str:
    """Remote-only feeds: keep the country so the location filter can accept India or anywhere."""
    v = (value or "").strip()
    return "Remote" if not v or v.lower() in ("worldwide", "anywhere", "remote") else f"Remote, {v}"


def with_remote(location: str, remote: Any) -> str:
    if remote and "remote" not in location.lower():
        return f"{location} (Remote)".strip()
    return location


def salary_text(lo: Any, hi: Any, currency: str = "", period: str = "") -> str:
    values = [f"{float(v):,.0f}" for v in (lo, hi) if v and str(v).replace(".", "", 1).isdigit()]
    if not values:
        return ""
    out = f"{currency or ''} {'-'.join(dict.fromkeys(values))}".strip()
    return f"{out} / {period}" if period else out


async def each_company(name: str, slugs: list[str], ctx: PluginContext,
                       one: Callable[[str], Awaitable[list[RawJob]]]) -> list[RawJob]:
    """One bad slug warns and the others continue; a rate limit or refusal stops the source."""
    out: list[RawJob] = []
    errors: list[SourceError] = []
    for slug in slugs:
        try:
            out += await one(slug)
        except SourceError as e:
            if e.code in ("rate_limited", "auth"):
                raise
            errors.append(e)
            ctx.warn(f"{name} company {slug}: {e.text}")
    if errors and len(errors) == len(slugs):
        raise errors[0]
    return tidy(out)


# ---------- company boards ----------

def parse_workable(data: Any, slug: str) -> list[RawJob]:
    out = []
    company = (data.get("name") if isinstance(data, dict) else "") or slug
    for j in rows(data, "jobs", "workable"):
        place = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        out.append(RawJob(
            source="workable", url=j.get("url") or "", title=j.get("title") or "", company=company,
            location=with_remote(place, j.get("telecommuting")), description=j.get("description") or "",
            posted_at=parse_time(j.get("published_on")), external_id=str(j.get("shortcode") or "")))
    return out


class Workable(BoardSource):
    def __init__(self):
        super().__init__("workable", "Workable", "Jobs from company boards on Workable.",
                         schema(companies=companies()), ["apply.workable.com"])

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        async def one(slug: str) -> list[RawJob]:
            data = await ctx.source.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}",
                                             params={"details": "true"})
            return parse_workable(data, slug)

        return await each_company("workable", config["companies"], ctx, one)


def smartrecruiters_job(posting: dict, detail: dict) -> RawJob:
    loc = posting.get("location") or {}
    sections = (detail.get("jobAd") or {}).get("sections") or {}
    body = "\n".join((sections.get(k) or {}).get("text") or ""
                     for k in ("jobDescription", "qualifications", "additionalInformation"))
    return RawJob(
        source="smartrecruiters", url=detail.get("postingUrl") or "", title=posting.get("name") or "",
        company=(posting.get("company") or {}).get("name") or "",
        location=with_remote(loc.get("fullLocation") or ", ".join(
            x for x in (loc.get("city"), loc.get("country")) if x), loc.get("remote")),
        description=body.strip(), posted_at=parse_time(posting.get("releasedDate")),
        external_id=str(posting.get("id") or ""))


class SmartRecruiters(BoardSource):
    host = "api.smartrecruiters.com"

    def __init__(self):
        super().__init__(
            "smartrecruiters", "SmartRecruiters", "Jobs from company boards on SmartRecruiters.",
            schema(companies=companies(), country=text("Country code", "", pattern="^[a-zA-Z]{2}$"),
                   query=text("Search", "", maxLength=100), maxPages=integer("Pages of 100", 2, 1, 5),
                   maxDetails=integer("Most job descriptions", 50, 1, 100)), [self.host])

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        async def one(slug: str) -> list[RawJob]:
            postings: list[dict] = []
            for page in range(config["maxPages"]):
                params = {"limit": 100, "offset": page * 100}
                if config["country"]:
                    params["country"] = config["country"].lower()
                if config["query"]:
                    params["q"] = config["query"]
                data = await ctx.source.get_json(f"https://{self.host}/v1/companies/{slug}/postings", params=params)
                batch = rows(data, "content", "smartrecruiters")
                postings += batch
                if not batch or len(postings) >= (data.get("totalFound") or 0):
                    break
            postings.sort(key=lambda p: str(p.get("releasedDate") or ""), reverse=True)
            out = []
            for p in postings[: config["maxDetails"]]:
                ref = str(p.get("ref") or "")
                if urlsplit(ref).hostname != self.host:
                    continue
                try:
                    detail = await ctx.source.get_json(ref, ttl=7 * 24 * HOUR)
                    if isinstance(detail, dict):
                        out.append(smartrecruiters_job(p, detail))
                except SourceError as e:
                    if e.code in ("rate_limited", "auth"):
                        raise
                    ctx.warn(f"smartrecruiters posting {p.get('id')}: {e.text}")
            return out

        return await each_company("smartrecruiters", config["companies"], ctx, one)


def parse_recruitee(data: Any, slug: str) -> list[RawJob]:
    out = []
    for o in rows(data, "offers", "recruitee"):
        pay = o.get("salary") or {}
        out.append(RawJob(
            source="recruitee", url=o.get("careers_url") or "", title=o.get("title") or "",
            company=o.get("company_name") or slug, location=with_remote(o.get("location") or "", o.get("remote")),
            description="\n".join(x for x in (o.get("description"), o.get("requirements")) if x),
            posted_at=parse_time(o.get("published_at")),
            salary=salary_text(pay.get("min"), pay.get("max"), pay.get("currency") or "", pay.get("period") or ""),
            external_id=str(o.get("id") or "")))
    return out


class Recruitee(BoardSource):
    slug = re.compile(r"^[a-z0-9-]+$")  # it becomes a subdomain

    def __init__(self):
        super().__init__("recruitee", "Recruitee", "Jobs from company boards on Recruitee.",
                         schema(companies=companies()), ["*.recruitee.com"])

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        async def one(slug: str) -> list[RawJob]:
            return parse_recruitee(await ctx.source.get_json(f"https://{slug}.recruitee.com/api/offers/"), slug)

        return await each_company("recruitee", config["companies"], ctx, one)


# ---------- aggregators ----------

def parse_remotive(data: Any) -> list[RawJob]:
    return [RawJob(
        source="remotive", url=j.get("url") or "", title=j.get("title") or "", company=j.get("company_name") or "",
        location=remote_location(j.get("candidate_required_location") or ""), description=j.get("description") or "",
        posted_at=parse_time(j.get("publication_date")), salary=j.get("salary") or "",
        external_id=str(j.get("id") or "")) for j in rows(data, "jobs", "remotive")]


class Remotive(Source):
    def __init__(self):
        super().__init__("remotive", "Remotive", "Remote jobs from Remotive (delayed 24 hours).",
                         schema(search=text("Search", "", maxLength=100), category=text("Category", "", maxLength=60),
                                limit=integer("Max jobs", 100, 1, 500)),
                         ["remotive.com"], attribution="Jobs from Remotive")

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        params = {k: config[k] for k in ("search", "category", "limit") if config[k]}
        data = await ctx.source.get_json("https://remotive.com/api/remote-jobs", params=params, ttl=6 * HOUR)
        return tidy(parse_remotive(data))[: config["limit"]]


def parse_arbeitnow(data: Any) -> list[RawJob]:
    return [RawJob(
        source="arbeitnow", url=j.get("url") or "", title=j.get("title") or "", company=j.get("company_name") or "",
        location=with_remote(j.get("location") or "", j.get("remote")), description=j.get("description") or "",
        posted_at=parse_time(j.get("created_at")), external_id=str(j.get("slug") or ""))
        for j in rows(data, "data", "arbeitnow")]


class Arbeitnow(Source):
    host = "www.arbeitnow.com"

    def __init__(self):
        super().__init__("arbeitnow", "Arbeitnow", "Jobs from Arbeitnow, mostly in Europe.",
                         schema(maxPages=integer("Pages", 1, 1, 5), remoteOnly=boolean("Remote only")),
                         [self.host], attribution="Jobs from Arbeitnow")

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        url, out = f"https://{self.host}/api/job-board-api?page=1", []
        for _ in range(config["maxPages"]):
            data = await ctx.source.get_json(url, ttl=HOUR)
            out += parse_arbeitnow(data)
            url = str((data.get("links") or {}).get("next") or "")
            if urlsplit(url).hostname != self.host:
                break
        if config["remoteOnly"]:
            out = [j for j in out if "remote" in j.location.lower()]
        return tidy(out)


def parse_remoteok(data: Any, tags: list[str] | None = None) -> list[RawJob]:
    if not isinstance(data, list):
        raise _parse_error("remoteok")
    wanted = {t.lower() for t in tags or []}
    out = []
    for j in data[1:]:  # element 0 is the terms-of-use notice
        if not isinstance(j, dict) or (wanted and not wanted & {str(t).lower() for t in j.get("tags") or []}):
            continue
        lo, hi = j.get("salary_min"), j.get("salary_max")
        out.append(RawJob(
            source="remoteok", url=j.get("url") or "", title=j.get("position") or "", company=j.get("company") or "",
            location=remote_location(j.get("location") or ""), description=j.get("description") or "",
            posted_at=parse_time(j.get("date")), salary=salary_text(lo, hi, "USD", "year"),
            external_id=str(j.get("id") or "")))
    return out


class RemoteOk(Source):
    def __init__(self):
        super().__init__("remoteok", "Remote OK", "Remote jobs from Remote OK.",
                         schema(tags=strings("Tags (any)", max_items=20), limit=integer("Max jobs", 100, 1, 500)),
                         ["remoteok.com"], attribution="Jobs from Remote OK")

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        data = await ctx.source.get_json("https://remoteok.com/api", ttl=HOUR)
        return tidy(parse_remoteok(data, config["tags"]))[: config["limit"]]


def parse_himalayas(data: Any) -> list[RawJob]:
    out = []
    for j in rows(data, "jobs", "himalayas"):
        places = j.get("locationRestrictions") or []
        out.append(RawJob(
            source="himalayas", url=j.get("applicationLink") or "", title=j.get("title") or "",
            company=j.get("companyName") or "",
            location=remote_location(", ".join(str(p) for p in places) if isinstance(places, list) else str(places)),
            description=j.get("description") or "", posted_at=parse_time(j.get("pubDate")),
            salary=salary_text(j.get("minSalary"), j.get("maxSalary"), j.get("currency") or "",
                               j.get("salaryPeriod") or ""),
            external_id=str(j.get("guid") or "")))
    return out


class Himalayas(Source):
    def __init__(self):
        super().__init__("himalayas", "Himalayas", "Remote jobs from Himalayas.",
                         schema(query=text("Search", "", maxLength=100),
                                country=text("Country code", "IN", maxLength=40),
                                maxPages=integer("Pages of 20", 3, 1, 10)),
                         ["himalayas.app"], attribution="Jobs from Himalayas")

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        out: dict[str, RawJob] = {}
        for page in range(1, config["maxPages"] + 1):
            params = {"page": page, **({"q": config["query"]} if config["query"] else {}),
                      **({"country": config["country"]} if config["country"] else {})}
            data = await ctx.source.get_json("https://himalayas.app/jobs/api/search", params=params, ttl=HOUR)
            batch = parse_himalayas(data)
            if not batch:
                break
            for j in batch:
                out.setdefault(j.external_id or j.url, j)
        return tidy(list(out.values()))


def parse_themuse(data: Any) -> list[RawJob]:
    return [RawJob(
        source="themuse", url=(j.get("refs") or {}).get("landing_page") or "", title=j.get("name") or "",
        company=(j.get("company") or {}).get("name") or "",
        location=", ".join(x.get("name", "") for x in j.get("locations") or []), description=j.get("contents") or "",
        posted_at=parse_time(j.get("publication_date")), external_id=str(j.get("id") or ""))
        for j in rows(data, "results", "themuse")]


class TheMuse(Source):
    def __init__(self):
        super().__init__("themuse", "The Muse", "Jobs from The Muse. Experimental: it may refuse automated requests.",
                         schema(category=text("Category", "", maxLength=100), location=text("Location", "", maxLength=100),
                                level=text("Level", "", maxLength=60), maxPages=integer("Pages", 1, 1, 5)),
                         ["www.themuse.com"], attribution="Jobs from The Muse", experimental=True,
                         secrets=[SecretSpec(name="apiKey", label="API key", required=False)])

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        out = []
        for page in range(1, config["maxPages"] + 1):
            params = {"page": page, **{k: config[k] for k in ("category", "location", "level") if config[k]}}
            if ctx.secrets.get("apiKey"):
                params["api_key"] = ctx.secrets["apiKey"]
            data = await ctx.source.get_json("https://www.themuse.com/api/public/jobs", params=params,
                                             secret_payload=True)
            batch = parse_themuse(data)
            out += batch
            if not batch or page >= (data.get("page_count") or 1000):
                break
        return tidy(out)


def parse_jooble(data: Any) -> list[RawJob]:
    return [RawJob(
        source="jooble", url=j.get("link") or "", title=j.get("title") or "", company=j.get("company") or "",
        location=j.get("location") or "", description=j.get("snippet") or "", posted_at=parse_time(j.get("updated")),
        salary=j.get("salary") or "", external_id=str(j.get("id") or "")) for j in rows(data, "jobs", "jooble")]


class Jooble(Source):
    def __init__(self):
        super().__init__("jooble", "Jooble", "Jobs from the Jooble API (needs a free key).",
                         schema(keywords=text("Keywords", "", maxLength=200, required_=True),
                                location=text("Location", "India", maxLength=100),
                                maxPages=integer("Pages", 1, 1, 3), perPage=integer("Jobs per page", 20, 1, 50)),
                         ["jooble.org"], attribution="Jobs from Jooble",
                         secrets=[SecretSpec(name="apiKey", label="API key")], env={"apiKey": "JOOBLE_API_KEY"})

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        key = ctx.secrets.get("apiKey")
        if not key:
            raise PluginError("auth", "Jooble needs an API key")
        out = []
        for page in range(1, config["maxPages"] + 1):
            data = await ctx.source.send("POST", f"https://jooble.org/api/{quote(key, safe='')}", json={
                "keywords": config["keywords"], "location": config["location"], "page": str(page),
                "ResultOnPage": config["perPage"]}, ttl=6 * HOUR, secret_payload=True)
            try:
                batch = parse_jooble(data.json())
            except ValueError:
                raise PluginError("parse", "response was not valid JSON") from None
            out += batch
            if len(batch) < config["perPage"]:
                break
        return tidy(out)


PUBLIC = [Workable(), SmartRecruiters(), Recruitee(), Remotive(), Arbeitnow(), RemoteOk(), Himalayas(), TheMuse(), Jooble()]
