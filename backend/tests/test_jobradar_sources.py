import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.jobradar.models import AdzunaSettings
from app.jobradar.sources.adzuna import AdzunaSource, parse_adzuna
from app.jobradar.sources.ashby import parse_ashby
from app.jobradar.sources.base import SourceContext, SourceError
from app.jobradar.sources.gmail_alerts import (
    GmailAlertsSource, parse_alert_email, parse_linkedin_alert, parse_naukri_alert,
)
from app.jobradar.sources.greenhouse import GreenhouseSource, parse_greenhouse
from app.jobradar.sources.lever import parse_lever
from app.jobradar.sources.samples import SAMPLES_DIR, SampleSource, load_samples
from app.jobradar.sources.util import parse_time

SINCE = datetime(2026, 12, 29, tzinfo=UTC)


async def no_sleep(_):
    return None


def ctx(handler, **kw) -> SourceContext:
    return SourceContext(transport=httpx.MockTransport(handler), sleep=no_sleep, **kw)


def test_parse_greenhouse_sample():
    jobs = parse_greenhouse(json.loads((SAMPLES_DIR / "greenhouse_northwind-labs.json").read_text()), "northwind-labs")
    assert len(jobs) == 4
    assert jobs[0].company == "Northwind Labs" and jobs[0].location == "Bengaluru, India"
    assert "<li>" in jobs[0].description  # unescaped HTML, cleaned later by the normaliser
    assert jobs[0].posted_at == datetime(2026, 12, 30, 18, tzinfo=UTC)


def test_parse_greenhouse_bad_shape():
    with pytest.raises(SourceError) as e:
        parse_greenhouse({"nope": 1}, "x")
    assert e.value.code == "parse"


def test_parse_lever_sample_joins_lists():
    jobs = parse_lever(json.loads((SAMPLES_DIR / "lever_brightpath.json").read_text()), "brightpath")
    assert [j.title for j in jobs][:1] == ["GenAI Engineer"]
    assert "2+ years" in jobs[0].description and "LangGraph" in jobs[0].description
    assert jobs[0].posted_at.year == 2026


def test_parse_ashby_skips_unlisted_and_keeps_salary():
    jobs = parse_ashby(json.loads((SAMPLES_DIR / "ashby_tidewater.json").read_text()), "tidewater")
    assert len(jobs) == 2
    assert jobs[0].salary == "INR 12L - 18L"


def test_parse_adzuna_salary_and_fields():
    jobs = parse_adzuna(json.loads((SAMPLES_DIR / "adzuna_in.json").read_text()))
    assert jobs[0].salary == "900,000-1,400,000"
    assert jobs[1].company == "Accenture"


def test_linkedin_alert_email():
    jobs = parse_alert_email((SAMPLES_DIR / "linkedin_alert.eml").read_bytes())
    assert [j.title for j in jobs] == ["GenAI Engineer", "Site Reliability Engineer I", "Python Developer & Automation"]
    assert jobs[0].company == "Brightpath" and jobs[0].location.startswith("Hyderabad")
    assert jobs[0].url == "https://www.linkedin.com/jobs/view/4100000001/"  # tracking removed
    assert all(j.source == "linkedin_alert" for j in jobs)


def test_naukri_alert_email_experience():
    jobs = parse_alert_email((SAMPLES_DIR / "naukri_alert.eml").read_bytes())
    assert [(j.title, j.company, j.location) for j in jobs] == [
        ("DevOps Engineer", "Saffron Tech", "Chennai"), ("AI Engineer", "Orbit AI", "Bengaluru")]
    assert jobs[1].description == "Experience: 4-8 Yrs"


def test_unknown_sender_returns_nothing():
    raw = b"From: someone@example.com\nContent-Type: text/html\n\n<a href='https://www.linkedin.com/jobs/view/1'>X</a>"
    assert parse_alert_email(raw) == []


def test_linkedin_parser_ignores_view_job_and_duplicates():
    html = ('<a href="https://www.linkedin.com/comm/jobs/view/9/">SRE</a><p>Acme · Pune</p>'
            '<a href="https://www.linkedin.com/comm/jobs/view/9/">View job</a>')
    jobs = parse_linkedin_alert(html)
    assert len(jobs) == 1 and jobs[0].company == "Acme" and jobs[0].location == "Pune"


def test_naukri_parser_needs_listing_links():
    assert parse_naukri_alert('<a href="https://www.naukri.com/mnjuser/x">View all jobs</a>') == []


def test_parse_time_variants():
    assert parse_time("2026-12-30T10:00:00Z") == datetime(2026, 12, 30, 10, tzinfo=UTC)
    assert parse_time(1798653600000) == datetime(2026, 12, 30, 18, tzinfo=UTC)
    assert parse_time("Wed, 30 Dec 2026 23:00:00 +0000").hour == 23
    assert parse_time("not a date") is None and parse_time(None) is None


async def test_sample_source_shifts_dates():
    now = datetime(2027, 1, 10, tzinfo=UTC)
    jobs = await SampleSource(now=now).fetch(SINCE)
    assert len(jobs) == len(load_samples())
    gh = next(j for j in jobs if j.url.endswith("/1001"))
    assert gh.posted_at == datetime(2026, 12, 30, 18, tzinfo=UTC) + (now - datetime(2026, 12, 31, tzinfo=UTC))
    assert all(j.source.startswith("sample:") for j in jobs)


async def test_retry_on_5xx_then_success():
    calls = []

    def h(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"jobs": []})

    assert await GreenhouseSource(["acme"], ctx(h)).fetch(SINCE) == []
    assert len(calls) == 3


async def test_gives_up_after_three_retries():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(500)

    with pytest.raises(SourceError) as e:
        await GreenhouseSource(["acme"], ctx(h)).fetch(SINCE)
    assert e.value.code == "server" and len(calls) == 4


async def test_timeout_is_retried():
    calls = []

    def h(req):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    with pytest.raises(SourceError) as e:
        await ctx(h).get("https://example.com")
    assert e.value.code == "timeout" and len(calls) == 4


@pytest.mark.parametrize("status,code", [(429, "rate_limited"), (401, "auth"), (403, "auth"), (404, "not_found")])
async def test_no_retry_codes(status, code):
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(status)

    with pytest.raises(SourceError) as e:
        await ctx(h).get("https://example.com")
    assert e.value.code == code and len(calls) == 1


async def test_one_bad_board_does_not_fail_the_source():
    warnings = []

    def h(req):
        if "/bad/" in str(req.url):
            return httpx.Response(404)
        return httpx.Response(200, json={"jobs": [{"title": "SRE", "absolute_url": "https://x/1", "content": ""}]})

    jobs = await GreenhouseSource(["bad", "good"], ctx(h, warn=warnings.append)).fetch(SINCE)
    assert len(jobs) == 1 and warnings and "bad" in warnings[0]


async def test_adzuna_needs_keys():
    with pytest.raises(SourceError) as e:
        await AdzunaSource(AdzunaSettings(enabled=True), ctx(lambda r: httpx.Response(200))).fetch(SINCE)
    assert e.value.code == "config"


async def test_adzuna_sends_params_and_keys_from_secrets():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={"results": []})

    src = AdzunaSource(AdzunaSettings(enabled=True, what="sre"), ctx(h, secrets={"ADZUNA_APP_ID": "i", "ADZUNA_APP_KEY": "k"}))
    assert await src.fetch(SINCE) == []
    q = seen[0].url.params
    assert seen[0].url.path == "/v1/api/jobs/in/search/1" and q["app_id"] == "i" and q["what"] == "sre"


async def test_gmail_needs_token():
    with pytest.raises(SourceError) as e:
        await GmailAlertsSource("q", ctx(lambda r: httpx.Response(200))).fetch(SINCE)
    assert e.value.code == "auth"


async def test_gmail_reads_raw_messages_read_only():
    raw = (SAMPLES_DIR / "linkedin_alert.eml").read_bytes()
    seen = []

    def h(req):
        seen.append(req)
        assert req.method == "GET"
        assert req.headers["authorization"] == "Bearer tok"
        if req.url.path.endswith("/messages"):
            assert "after:" in req.url.params["q"]
            return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}]})
        if req.url.path.endswith("/m2"):
            return httpx.Response(200, json={"raw": "!!!not base64"})
        return httpx.Response(200, json={"raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")})

    warnings = []
    jobs = await GmailAlertsSource("from:x", ctx(h, secrets={"GMAIL_ACCESS_TOKEN": "tok"}, warn=warnings.append)).fetch(SINCE)
    assert len(jobs) == 3 and len(warnings) == 1
    assert "tok" not in warnings[0]


async def test_gmail_auth_error_propagates():
    with pytest.raises(SourceError) as e:
        await GmailAlertsSource("q", ctx(lambda r: httpx.Response(401), secrets={"GMAIL_ACCESS_TOKEN": "t"})).fetch(
            SINCE - timedelta(days=1))
    assert e.value.code == "auth"
