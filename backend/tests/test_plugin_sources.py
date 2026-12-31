import base64
import json
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx
import pytest

from app.jobradar.plugins.base import PluginError
from app.jobradar.plugins.builtin import more_sources as more
from app.jobradar.plugins.builtin.sources import CLASSIC
from app.jobradar.sources.base import SourceError
from app.jobradar.sources.gmail_alerts import parse_alert_email
from app.jobradar.sources.util import parse_time
from app.jobradar.store import Store
from tests.plugin_util import NOW, context, fixture

SOURCES = {p.manifest.id: p for p in [*CLASSIC, *more.PUBLIC]}


async def fetch(plugin_id, handler, config=None, **kw):
    p = SOURCES[plugin_id]
    ctx = context(handler, network=p.manifest.network, **kw)
    return await p.fetch(p.configure(config or {}), ctx, NOW)


def serve(data, seen=None):
    def h(req):
        if seen is not None:
            seen.append(req)
        return httpx.Response(200, json=data)

    return h


def test_workable():
    j = more.parse_workable(fixture("workable"), "huggingface")[0]
    assert j.company == "Hugging Face" and j.title and j.url.startswith("https://apply.workable.com/")
    assert j.posted_at.tzinfo and "(Remote)" in j.location and j.external_id


async def test_smartrecruiters_pages_and_reads_details_on_its_own_host():
    listing, detail, seen = fixture("smartrecruiters_list"), fixture("smartrecruiters_detail"), []
    listing["totalFound"] = 250
    listing["content"].append({**listing["content"][0], "ref": "https://evil.example/x", "releasedDate": "2027-01-01"})

    def h(req):
        seen.append(str(req.url))
        return httpx.Response(200, json=listing if req.url.path.endswith("/postings") else detail)

    jobs = await fetch("smartrecruiters", h, {"companies": ["Freshworks"], "maxPages": 2, "maxDetails": 3})
    assert [u for u in seen if "offset=100" in u] and not [u for u in seen if "evil" in u]
    assert jobs[0].url.startswith("https://jobs.smartrecruiters.com/") and jobs[0].company == "Freshworks"
    assert jobs[0].description and jobs[0].posted_at and jobs[0].location


def test_recruitee_and_utc_dates():
    j = more.parse_recruitee(fixture("recruitee"), "bunq")[0]
    assert j.company == "bunq" and j.url.startswith("https://careers.bunq.com/") and j.posted_at
    assert j.salary == "" and parse_time("2026-12-31 08:41:59 UTC") == datetime(2026, 12, 31, 8, 41, 59, tzinfo=UTC)


async def test_recruitee_slug_cannot_leave_the_domain():
    with pytest.raises(PluginError):
        SOURCES["recruitee"].configure({"companies": ["evil.com/x"]})
    with pytest.raises(PluginError):
        SOURCES["greenhouse"].configure({"companies": [".."]})


async def test_bad_company_warns_and_all_bad_fails():
    warnings = []

    def h(req):
        return httpx.Response(404) if "/bad" in req.url.path else httpx.Response(200, json=fixture("workable"))

    assert await fetch("workable", h, {"companies": ["bad", "huggingface"]}, warnings=warnings)
    assert "bad" in warnings[0]
    with pytest.raises(SourceError) as e:
        await fetch("workable", h, {"companies": ["bad"]})
    assert e.value.code == "not_found"


def test_aggregator_mappings():
    r = more.parse_remotive(fixture("remotive"))[0]
    assert r.location.startswith("Remote") and r.company and r.posted_at
    a = more.parse_arbeitnow(fixture("arbeitnow"))[0]
    assert a.url.startswith("https://www.arbeitnow.com/") and a.posted_at.year == 2026 and a.external_id
    ok = more.parse_remoteok(fixture("remoteok"))
    assert len(ok) == 2 and ok[0].title and ok[0].salary == ""  # the legal notice is skipped; 0 means none
    assert more.parse_remoteok(fixture("remoteok"), ["no-such-tag"]) == []
    h = more.parse_himalayas(fixture("himalayas"))[0]
    assert h.url.startswith("https://himalayas.app/") and h.location.startswith("Remote") and h.posted_at
    assert more.remote_location("Anywhere") == "Remote" and more.remote_location("India") == "Remote, India"
    assert more.salary_text(90, 155, "USD", "hourly") == "USD 90-155 / hourly"


async def test_arbeitnow_follows_only_same_host_next_links():
    data, seen = fixture("arbeitnow"), []
    jobs = await fetch("arbeitnow", serve(data, seen), {"maxPages": 3})
    assert len(seen) == 3 and jobs
    data["links"]["next"] = "https://evil.example/page2"
    seen.clear()
    await fetch("arbeitnow", serve(data, seen), {"maxPages": 3})
    assert len(seen) == 1


async def test_himalayas_stops_on_an_empty_page_and_dedupes():
    seen = []

    def h(req):
        seen.append(req.url.params["page"])
        return httpx.Response(200, json=fixture("himalayas") if int(seen[-1]) < 3 else {"jobs": []})

    jobs = await fetch("himalayas", h, {"maxPages": 10, "query": "python"})
    assert seen == ["1", "2", "3"] and len(jobs) == 3


async def test_aggregator_answers_are_cached():
    store, seen = Store(), []
    h = serve(fixture("remotive"), seen)
    await fetch("remotive", h, cache=store)
    assert await fetch("remotive", h, cache=store) and len(seen) == 1
    await fetch("remotive", h, {"search": "python"}, cache=store)
    assert len(seen) == 2


async def test_themuse_and_a_refusal():
    # Hand-written from the documented shape: the live endpoint refused requests while this was written.
    data = {"page_count": 1, "results": [{"name": "SRE", "refs": {"landing_page": "https://www.themuse.com/jobs/a/b"},
                                          "company": {"name": "Acme"}, "locations": [{"name": "Pune, India"}],
                                          "contents": "<p>x</p>", "publication_date": "2026-12-30T00:00:00Z", "id": 1}]}
    assert (await fetch("themuse", serve(data)))[0].location == "Pune, India"
    with pytest.raises(SourceError) as e:
        await fetch("themuse", lambda r: httpx.Response(403))
    assert e.value.code == "auth"


async def test_jooble_posts_with_the_key_in_the_path():
    seen = []
    data = {"totalCount": 1, "jobs": [{"title": "SRE", "link": "https://jooble.org/desc/1", "company": "Acme",
                                       "location": "Pune", "snippet": "Python", "updated": "2026-12-30T00:00:00Z"}]}
    jobs = await fetch("jooble", serve(data, seen), {"keywords": "sre"}, secrets={"apiKey": "k3y"})
    assert jobs[0].description == "Python" and seen[0].method == "POST" and seen[0].url.path == "/api/k3y"
    assert json.loads(seen[0].content)["page"] == "1"
    with pytest.raises(PluginError):
        await fetch("jooble", serve(data), {"keywords": "sre"})
    with pytest.raises(PluginError):
        SOURCES["jooble"].configure({})


async def test_adapters_reuse_the_existing_sources():
    gh = {"jobs": [{"title": "SRE", "absolute_url": "https://x/1", "content": "a" * 60_000}]}
    jobs = await fetch("greenhouse", serve(gh), {"companies": ["gitlab"]})
    assert jobs[0].source == "greenhouse" and len(jobs[0].description) == 50_000
    seen = []
    await fetch("adzuna", serve({"results": []}, seen), {"what": "sre"}, secrets={"appId": "i", "appKey": "k"})
    assert seen[0].url.params["app_id"] == "i" and seen[0].url.params["what"] == "sre"
    assert await fetch("samples", serve({}))


def mail(sender: str, body: str) -> bytes:
    return f"From: {sender}\nDate: Wed, 30 Dec 2026 10:00:00 +0000\nContent-Type: text/html\n\n{body}".encode()


def test_alert_senders_match_on_the_domain():
    link = "<a href='https://www.linkedin.com/jobs/view/1'>SRE</a><p>Acme</p>"
    assert parse_alert_email(mail("Jobs <a@e.linkedin.com>", link))
    for sender in ("a@linkedin.com.evil.com", "a@notlinkedin.com", "linkedin.com <a@evil.com>"):
        assert parse_alert_email(mail(sender, link)) == []
    assert parse_alert_email(mail("a@linkedin.com", link), ["naukri"]) == []


def test_indeed_and_foundit_alerts():
    body = "<a href='https://in.indeed.com/rc/clk?x=1&amp;jk=abc123&amp;t=2'>SRE</a><div>Acme</div><div>Pune</div>"
    j = parse_alert_email(mail("alert@indeed.com", body))[0]
    assert (j.source, j.company, j.location) == ("indeed_alert", "Acme", "Pune") and j.url.endswith("jk=abc123")
    body = "<a href='https://www.foundit.in/job/sre-acme-pune-1234567?utm=1'>SRE</a><div>Acme</div><div>Pune</div>"
    j = parse_alert_email(mail("alert@foundit.in", body))[0]
    assert j.source == "foundit_alert" and j.url == "https://www.foundit.in/job/sre-acme-pune-1234567"
    warnings = []
    assert parse_alert_email(mail("alert@foundit.in", "<p>hi</p>"), warn=warnings.append) == []
    assert warnings == ["foundit alert not understood"]


async def test_email_alerts_refresh_token():
    seen = []

    def h(req):
        seen.append(req)
        if req.url.host == "oauth2.googleapis.com":
            assert parse_qs(req.content.decode())["grant_type"] == ["refresh_token"]
            return httpx.Response(200, json={"access_token": "fresh"})
        assert req.headers["authorization"] == "Bearer fresh"
        if req.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "1"}]})
        raw = mail("a@linkedin.com", "<a href='https://www.linkedin.com/jobs/view/1'>SRE</a>")
        return httpx.Response(200, json={"raw": base64.urlsafe_b64encode(raw).decode()})

    jobs = await fetch("email_alerts", h, secrets={"clientId": "c", "clientSecret": "s", "refreshToken": "r"})
    assert [j.title for j in jobs] == ["SRE"] and "linkedin.com" in seen[1].url.params["q"]
    with pytest.raises(PluginError) as e:
        await fetch("email_alerts", h)
    assert e.value.code == "auth"


async def test_paste_links_warns_per_link_and_blocks_private_hosts():
    warnings, seen = [], []

    def h(req):
        seen.append(req.url.host)
        if req.url.path == "/go":
            return httpx.Response(302, headers={"location": "https://www.naukri.com/x"})
        return httpx.Response(200, text="<title>SRE - Acme</title><p>Pune, India</p>")

    jobs = await fetch("paste_links", h, {"links": [
        {"url": "https://careers.acme.com/1"}, {"url": "https://127.0.0.1/admin"},
        {"url": "https://careers.acme.com/go"}]}, warnings=warnings)
    assert [j.title for j in jobs] == ["SRE - Acme"] and len(warnings) == 2
    assert "127.0.0.1" not in seen and "www.naukri.com" not in seen


JSEARCH = {"status": "OK", "data": [{
    "job_id": "abc", "job_title": "Python Developer", "employer_name": "Acme", "job_publisher": "LinkedIn",
    "job_apply_link": "https://www.linkedin.com/jobs/view/1", "job_city": "Bengaluru", "job_state": "Karnataka",
    "job_country": "IN", "job_is_remote": False, "job_posted_at_datetime_utc": "2026-12-30T00:00:00.000Z",
    "job_description": "Build APIs in Python.", "job_min_salary": 1200000, "job_max_salary": 1800000,
    "job_salary_currency": "INR", "job_salary_period": "YEAR",
    "job_required_experience": {"required_experience_in_months": 36},
    "apply_options": [{"publisher": "LinkedIn", "apply_link": "https://www.linkedin.com/jobs/view/1", "is_direct": False},
                      {"publisher": "Naukri.com", "apply_link": "https://www.naukri.com/job-listings-1", "is_direct": False},
                      {"publisher": "Indeed", "apply_link": "https://in.indeed.com/viewjob?jk=1", "is_direct": False}]},
    {"job_id": "def", "job_title": "Backend Engineer", "employer_name": "Beta", "job_publisher": "Glassdoor",
     "job_apply_link": "https://www.glassdoor.co.in/job/2", "job_is_remote": True, "job_country": "IN",
     "apply_options": []}]}


async def test_jsearch_keeps_every_portal_as_an_apply_link_and_sends_filters():
    seen = []
    jobs = await fetch("jsearch", serve(JSEARCH, seen),
                       {"roles": ["Python Developer"], "experience": "under_3_years_experience", "remoteOnly": True},
                       secrets={"apiKey": "k3y"})
    assert [(j.source, j.url) for j in jobs[:3]] == [
        ("linkedin", "https://www.linkedin.com/jobs/view/1"), ("naukri", "https://www.naukri.com/job-listings-1"),
        ("indeed", "https://in.indeed.com/viewjob?jk=1")]
    first = jobs[0]
    assert first.company == "Acme" and first.location == "Bengaluru, Karnataka, IN"
    assert first.salary == "INR 1,200,000-1,800,000 / YEAR" and first.posted_at.year == 2026
    assert first.description.startswith("Minimum 3 years experience.")
    assert jobs[3].source == "glassdoor" and "Remote" in jobs[3].location
    req = seen[0]
    q = parse_qs(req.url.query.decode())
    assert q["query"] == ["Python Developer in India"] and q["country"] == ["in"] and q["date_posted"] == ["week"]
    assert q["job_requirements"] == ["under_3_years_experience"] and q["work_from_home"] == ["true"]
    assert req.headers["X-RapidAPI-Key"] == "k3y" and req.url.host == "jsearch.p.rapidapi.com"


async def test_jsearch_can_keep_only_chosen_portals_and_needs_a_key():
    jobs = await fetch("jsearch", serve(JSEARCH), {"roles": ["sre"], "publishers": ["Naukri", "LinkedIn"]},
                       secrets={"apiKey": "k"})
    assert sorted(j.source for j in jobs) == ["linkedin", "naukri"]
    with pytest.raises(PluginError):
        await fetch("jsearch", serve(JSEARCH), {"roles": ["sre"]})
    with pytest.raises(PluginError):
        SOURCES["jsearch"].configure({"roles": []})


def test_jsearch_rejects_an_odd_response():
    with pytest.raises(SourceError):
        more.parse_jsearch({"status": "ERROR", "message": "quota"})


@pytest.mark.parametrize(("months", "years"), [(3, 0.2), (7, 0.6), (15, 1.2), (21, 1.8), (36, 3.0)])
def test_jsearch_required_months_become_the_right_minimum_years(months, years):
    from app.jobradar.pipeline.normalise import min_experience
    job = {**JSEARCH["data"][0], "job_description": "Build APIs.",
           "job_required_experience": {"required_experience_in_months": months}}
    raw = more.parse_jsearch({"data": [job]})[0]
    assert min_experience(raw.description) == years


def test_jsearch_keeps_the_main_portals_when_there_are_many_apply_options():
    opts = [{"publisher": p, "apply_link": f"https://{p.lower().replace(' ', '')}.example/1"}
            for p in ["A Board", "B Board", "C Board", "D Board", "LinkedIn", "Naukri.com", "Indeed"]]
    raws = more.parse_jsearch({"data": [{**JSEARCH["data"][0], "apply_options": opts}]})
    assert [r.source for r in raws][:3] == ["linkedin", "naukri", "indeed"] and len(raws) == 4
