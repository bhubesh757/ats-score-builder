"""Provider selection (app/llm.py), the OpenAI-compatible client against a mocked transport, and the offline mock provider."""
import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.gemini import GeminiClient
from app.guard import check_fabrication
from app.llm import LLMError, OpenAICompatClient, make_client, provider_configured
from app.mock_llm import MockLLM, analyze_jd, requirements_fit, rewrite, structure
from app.schemas import JD, Fit, Outreach, Resume
from tests.conftest import make_client as make_api

DEMO = Path(__file__).resolve().parents[2] / "demo"


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


async def _no_sleep(_):
    return None


# ---------- factory ----------

def test_factory_picks_the_provider():
    assert isinstance(make_client(settings(), None), GeminiClient)
    assert isinstance(make_client(settings(LLM_PROVIDER="mock"), None), MockLLM)
    c = make_client(settings(LLM_PROVIDER="openai", OPENAI_MODEL="llama3.1", OPENAI_BASE_URL="http://localhost:11434/v1"), "ignored")
    assert isinstance(c, OpenAICompatClient) and c.model == "llama3.1" and c.base_url == "http://localhost:11434/v1"


def test_provider_configured():
    assert provider_configured(settings(LLM_PROVIDER="mock"))
    assert not provider_configured(settings(LLM_PROVIDER="gemini", GEMINI_API_KEY=""))
    assert not provider_configured(settings(LLM_PROVIDER="openai", OPENAI_API_KEY=""))
    assert provider_configured(settings(LLM_PROVIDER="openai", OPENAI_BASE_URL="http://localhost:11434/v1"))


# ---------- OpenAI-compatible client ----------

def chat(content: str, status: int = 200) -> httpx.Response:
    if status != 200:
        return httpx.Response(status, json={"error": {"message": "nope"}})
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


async def test_openai_client_sends_json_mode_and_validates():
    seen: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return chat(json.dumps({"title": "SRE", "seniority": "junior", "mustHave": ["Python"]}))

    c = OpenAICompatClient("sk-test", "gpt-x", transport=httpx.MockTransport(handle), sleep=_no_sleep)
    jd = await c.generate_json(system="sys", prompt="p", json_schema={"type": "object"}, model_cls=JD)
    assert jd.title == "SRE" and jd.mustHave == ["Python"]
    body = json.loads(seen[0].content)
    assert body["model"] == "gpt-x" and body["response_format"] == {"type": "json_object"}
    assert body["messages"][0] == {"role": "system", "content": "sys"} and "JSON Schema" in body["messages"][1]["content"]
    assert seen[0].headers["authorization"] == "Bearer sk-test"
    assert str(seen[0].url).endswith("/chat/completions")


async def test_openai_client_without_key_sends_no_auth_header():
    seen: list[httpx.Request] = []

    def handle(req):
        seen.append(req)
        return chat('{"items": [], "titleDomainRelevance": 0.4}')

    c = OpenAICompatClient("", "llama3.1", base_url="http://localhost:11434/v1/", transport=httpx.MockTransport(handle))
    fit = await c.generate_json(system="s", prompt="p", json_schema={}, model_cls=Fit)
    assert fit.titleDomainRelevance == 0.4 and "authorization" not in seen[0].headers
    assert str(seen[0].url) == "http://localhost:11434/v1/chat/completions"


async def test_openai_client_retries_once_on_invalid_json_then_fails():
    replies = iter([chat("not json"), chat("```json\n{\"items\": []}\n```")])
    c = OpenAICompatClient("k", "m", transport=httpx.MockTransport(lambda r: next(replies)))
    assert (await c.generate_json(system="s", prompt="p", json_schema={}, model_cls=Fit)).items == []

    c2 = OpenAICompatClient("k", "m", transport=httpx.MockTransport(lambda r: chat("still not json")))
    with pytest.raises(LLMError) as e:
        await c2.generate_json(system="s", prompt="p", json_schema={}, model_cls=Fit)
    assert e.value.kind == "invalid_response"


@pytest.mark.parametrize("status,kind", [(401, "auth"), (404, "not_found"), (429, "quota"), (503, "server"), (418, "bad_request")])
async def test_openai_client_maps_http_errors(status, kind):
    calls = []

    def handle(req):
        calls.append(req)
        return chat("", status)

    c = OpenAICompatClient("k", "m", transport=httpx.MockTransport(handle), sleep=_no_sleep)
    with pytest.raises(LLMError) as e:
        await c.generate_json(system="s", prompt="p", json_schema={}, model_cls=Fit)
    assert e.value.kind == kind
    assert len(calls) == (2 if kind in ("quota", "server") else 1)  # one retry for transient errors only


async def test_openai_client_network_error_hides_details():
    def handle(req):
        raise httpx.ConnectError("secret-host:1234 refused")

    c = OpenAICompatClient("k", "m", transport=httpx.MockTransport(handle))
    with pytest.raises(LLMError) as e:
        await c.generate_json(system="s", prompt="p", json_schema={}, model_cls=Fit)
    assert e.value.kind == "network" and "secret-host" not in e.value.message


# ---------- mock provider ----------

@pytest.fixture
def sample() -> tuple[Resume, JD]:
    return structure((DEMO / "sample_resume.txt").read_text()), analyze_jd((DEMO / "sample_jd.txt").read_text())


def test_mock_structures_the_sample_resume(sample):
    r, _ = sample
    assert r.name == "RIYA SEN" and r.email == "riya.sen@example.com" and r.phone == "+91 90000 12345"
    assert r.headline == "Associate Software Engineer"
    assert [(e.company, e.start, e.end) for e in r.experience] == [
        ("Lumen Grid Systems", "Jan 2026", "Present"), ("Kestrel Retail Tech", "Jun 2024", "Dec 2024")]
    assert len(r.experience[0].bullets) == 4 and r.skills[0].items[0] == "Python"
    assert r.projects[0].name == "Log Lens" and r.projects[0].stack == ["Python", "FastAPI", "Docker"]
    assert r.education[0].cgpa == "CGPA 8.2" and r.certifications == ["Microsoft Certified: Azure Fundamentals"]


def test_mock_analyses_the_sample_jd(sample):
    _, jd = sample
    assert jd.title == "Site Reliability Engineer I" and jd.yearsRequired == 1 and jd.seniority == "junior"
    assert {"Linux", "CI/CD", "incident management"} <= set(jd.mustHave)
    assert {"Terraform", "vector database"} <= set(jd.niceToHave)
    assert any("Prometheus" in x for x in jd.responsibilities)


def test_mock_fit_quotes_evidence(sample):
    r, jd = sample
    fit = requirements_fit(r, jd)
    by = {i.requirement: i for i in fit.items}
    assert by["Linux"].status == "met" and "Linux" in by["Linux"].evidence
    assert by["CI/CD"].status == "not_met" and by["CI/CD"].evidence is None
    assert 0.2 <= fit.titleDomainRelevance <= 1


def test_mock_rewrite_passes_the_fabrication_guard(sample):
    r, jd = sample
    out = rewrite(r, jd, ["Prometheus"])
    g = check_fabrication(r, out.resume, ["Prometheus"], jd.keywordsWithSynonyms)
    assert g.ok, g.violations
    assert "Core strengths for this role" in out.resume.summary and out.changes
    assert out.resume.skills[-1].items == ["Prometheus"]


async def test_mock_client_dispatches_and_rejects_unknown_tasks(sample):
    r, jd = sample
    o = await MockLLM().generate_json(system="", prompt="", json_schema={}, model_cls=Outreach,
                                      task="outreach", inputs={"resume": r, "jd": jd, "company": "Northwind Cloud"})
    assert "Northwind Cloud" in o.referralEmail.subject and o.referralEmail.body.rstrip().endswith("Riya")
    with pytest.raises(ValueError):
        await MockLLM().generate_json(system="", prompt="", json_schema={}, model_cls=Fit, task="nope")


def test_api_runs_end_to_end_offline_with_the_mock_provider():
    api = make_api(None, LLM_PROVIDER="mock", GEMINI_API_KEY="")
    h = api.get("/api/health").json()
    assert (h["status"], h["configured"], h["provider"]) == ("ok", True, "mock")
    a = api.post("/api/analyze", json={"resumeText": (DEMO / "sample_resume.txt").read_text(),
                                       "jdText": (DEMO / "sample_jd.txt").read_text(), "model": "anything"})
    assert a.status_code == 200
    resume, jd = a.json()["resume"], a.json()["jd"]
    rw = api.post("/api/fix/rewrite", json={"resume": resume, "jd": jd}).json()
    assert rw["guard"]["ok"] is True and rw["changes"]
    o = api.post("/api/outreach", json={"resume": rw["resume"], "jd": jd, "company": "Northwind Cloud"}).json()
    assert o["source"] == "ai" and o["guard"]["ok"] is True  # the mock's drafts pass the same guard


def test_mock_rewrite_names_supported_terms_only_with_evidence(sample):
    r, jd = sample
    out = rewrite(r, jd, [], ["monitoring", "observability", "Kubernetes", "CI/CD"])
    s = out.resume.summary
    assert "monitoring and observability work with Grafana" in s
    assert "Kubernetes" not in s and "CI/CD" not in s  # no evidence in the resume, so never named
    assert check_fabrication(r, out.resume, [], jd.keywordsWithSynonyms).ok
