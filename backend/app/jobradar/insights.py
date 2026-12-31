"""Extra features: filter preview, skill-gap trend, source health, missed-run alert, closed-job check, email digest."""
from __future__ import annotations

import html
from collections import Counter
from datetime import datetime, timedelta

import httpx

from .models import Candidate, Filters, Requirements
from .pipeline.filters import apply_filters
from .pipeline.score import score_candidate
from .plugins.netguard import SafeHttp
from .sources.base import USER_AGENT, SourceError
from .store import Store, iso, parse_dt

NO_FETCH_HOSTS = ("linkedin.com", "naukri.com")  # never opened: alerts only
MISSED_RUN_AFTER = timedelta(hours=13)


def candidate_from_row(j: dict) -> Candidate:
    return Candidate(
        id=j["id"], title=j["title"], company=j["company"], location=j["location"], jd_text=j["jd_text"] or "",
        posted_at=parse_dt(j["posted_at"]), salary=j["salary"] or "",
        links=[(link["source"], link["url"]) for link in j["links"]], min_experience=j["min_experience"],
        requirements=Requirements.from_dict(j["requirements"]),
    )


def preview(store: Store, filters: Filters, now: datetime) -> dict:
    """How a filter change would re-sort the stored jobs (rules only; no model calls)."""
    counts = Counter()
    changed = []
    jobs = store.all_jobs()
    for j in jobs:
        c = score_candidate(apply_filters(candidate_from_row(j), filters, now), filters)
        counts[c.decision] += 1
        if c.decision != j["decision"]:
            changed.append({"id": j["id"], "title": j["title"], "company": j["company"], "from": j["decision"],
                            "to": c.decision})
    changed.sort(key=lambda x: (x["to"] != "match", x["title"]))
    return {"total": len(jobs), "match": counts["match"], "review": counts["review"], "rejected": counts["rejected"],
            "changed": changed[:50]}


def rescore_all(store: Store, filters: Filters, now: datetime) -> int:
    """After saving new filters, re-score stored jobs so the list reflects them. Statuses are untouched."""
    rows = []
    for j in store.all_jobs():
        if j["flow_id"] != "default":  # other flows score their own jobs
            continue
        c = score_candidate(apply_filters(candidate_from_row(j), filters, now), filters)
        rows.append((c.id, c.score, c.decision, c.reject_reason, c.reason, c.breakdown, c.matched, c.missing))
    store.update_scores(rows)
    return len(rows)


def skill_gaps(store: Store, limit: int = 10) -> dict:
    """Skills most often missing across good matches (match or review)."""
    cnt: Counter[str] = Counter()
    based = 0
    for j in store.all_jobs():
        if j["decision"] in ("match", "review") and j["missing"]:
            based += 1
            cnt.update(dict.fromkeys(j["missing"], 1))
    return {"items": [{"skill": s, "count": n} for s, n in cnt.most_common(limit)], "basedOn": based}


def source_health(store: Store, streak: int = 3) -> list[dict]:
    out = []
    for source, results in sorted(store.recent_source_results(streak).items()):
        fails = 0
        for r in results:
            if r["status"] != "failed":
                break
            fails += 1
        zeros = 0
        for r in results:
            if r["status"] != "ok" or r["fetched"] != 0:
                break
            zeros += 1
        healthy = fails < streak and zeros < streak
        if fails >= streak:
            msg = f"failed {fails} runs in a row ({results[0]['error_code']})"
        elif zeros >= streak:
            msg = f"returned 0 jobs {zeros} runs in a row"
        elif results and results[0]["status"] == "failed":
            msg = f"last run failed: {results[0]['error_text']}"
        else:
            msg = "ok"
        out.append({"source": source, "lastStatus": results[0]["status"] if results else "unknown",
                    "consecutiveFailures": fails, "consecutiveZero": zeros, "healthy": healthy, "message": msg})
    return out


def alerts(store: Store, now: datetime, scheduler_on: bool) -> list[dict]:
    out = []
    last_ok = store.last_success_at()
    first_run = store.list_runs(1, 1)[1] > 0
    if scheduler_on and not store.paused() and first_run and (last_ok is None or now - last_ok > MISSED_RUN_AFTER):
        when = f"since {last_ok.isoformat(timespec='minutes')}" if last_ok else "yet"
        out.append({"kind": "missed_run", "message": f"No run has succeeded {when}. Check the Runs tab."})
    for h in source_health(store):
        if not h["healthy"]:
            out.append({"kind": "source_unhealthy", "source": h["source"], "message": f"{h['source']}: {h['message']}"})
    last = store.list_runs(1, 1)[0]
    if last:
        for r in store.run_sources(last[0]["id"]):
            if r["error_code"] in ("auth", "config"):
                out.append({"kind": "auth_needed", "source": r["source"],
                            "message": f"{r['source']}: {r['error_text']}"})
    return out


async def check_links(store: Store, transport: httpx.AsyncBaseTransport | None = None, limit: int = 50,
                      timeout: float = 10.0, http: SafeHttp | None = None) -> dict:
    """Marks a job closed when every checkable link answers 404 or 410. LinkedIn/Naukri links are never opened."""
    checked = closed = 0
    jobs = [j for j in store.all_jobs() if not j["closed"] and j["status"] not in ("dismissed", "rejected", "offer")]
    http = http or SafeHttp(transport)
    for j in jobs[:limit]:
        urls = [link["url"] for link in j["links"]
                if not any(h in link["url"].lower() for h in NO_FETCH_HOSTS)
                and not link["source"].startswith("sample")]
        if not urls:
            continue
        checked += 1
        gone = 0
        for u in urls:
            try:
                # Only the status matters, so stop after the first chunk of the page.
                res = await http.request("GET", u, allowed_hosts=None, deny_hosts=NO_FETCH_HOSTS, timeout=timeout,
                                         headers={"User-Agent": USER_AGENT}, until=lambda _body: True)
                gone += res.status_code in (404, 410)
            except (httpx.HTTPError, SourceError):
                pass
        if gone == len(urls):
            store.set_job_fields(j["id"], closed=1)
            closed += 1
    return {"checked": checked, "closed": closed}


def digest(store: Store) -> dict:
    since = store.get_kv("digest_sent_at")
    jobs = [j for j in store.all_jobs() if j["decision"] == "match" and (not since or j["first_seen_at"] > since)
            and not j["closed"]]
    jobs.sort(key=lambda j: -j["score"])
    subject = f"Job Radar: {len(jobs)} new match{'es' if len(jobs) != 1 else ''}"
    lines = [subject, ""]
    rows = []
    for j in jobs:
        url = j["links"][0]["url"] if j["links"] else ""
        lines.append(f"{j['score']:>3}  {j['title']} - {j['company']} ({j['location']})\n     {j['reason']}\n     {url}")
        rows.append(f"<li><b>{j['score']}</b> {html.escape(j['title'])} - {html.escape(j['company'])} "
                    f"({html.escape(j['location'])})<br><small>{html.escape(j['reason'])}</small><br>"
                    f"<a href=\"{html.escape(url, quote=True)}\">{html.escape(url)}</a></li>")
    if not jobs:
        lines.append("No new matches since the last digest.")
    return {"since": since, "count": len(jobs), "subject": subject, "text": "\n".join(lines),
            "html": f"<h3>{html.escape(subject)}</h3><ol>{''.join(rows)}</ol>" if rows else f"<p>{html.escape(lines[-1])}</p>"}


def mark_digest_sent(store: Store, now: datetime) -> str:
    at = iso(now)
    store.set_kv("digest_sent_at", at)
    return at
