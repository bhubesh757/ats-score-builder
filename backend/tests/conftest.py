import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas import JD, Resume

KEY = "AIza-test-key-not-real"

STRONG = {
    "name": "Priya Raman", "email": "priya.raman@example.com", "phone": "+1 (415) 555-0142",
    "links": [{"label": "GitHub", "url": "github.com/priyaraman"}],
    "headline": "Backend Software Engineer",
    "summary": "Backend engineer with 8 years building Python and Node.js services on AWS.",
    "skills": [
        {"group": "Languages", "items": ["Python", "TypeScript", "SQL"]},
        {"group": "Cloud", "items": ["AWS", "Docker", "Kubernetes", "Terraform"]},
        {"group": "Databases", "items": ["PostgreSQL"]},
    ],
    "experience": [
        {"title": "Senior Software Engineer", "company": "Northwind Logistics", "location": "Austin, TX",
         "start": "Mar 2021", "end": "Present",
         "bullets": ["Led migration of 14 monolith endpoints to Python microservices on AWS, cutting p95 latency by 35%",
                     "Automated deployment pipelines with Docker, reducing release time from 3 hours to 25 minutes",
                     "Mentored 4 engineers through code reviews and design docs"]},
        {"title": "Software Engineer", "company": "Brightpath Systems", "location": "Remote",
         "start": "Jun 2018", "end": "Feb 2021",
         "bullets": ["Built REST APIs in Node.js serving 2 million requests per day"]},
    ],
    "projects": [{"name": "Streaming log parser", "stack": ["Go"], "bullets": ["Open-source parser with 300 GitHub stars"]}],
    "education": [{"degree": "B.Tech Computer Science", "school": "Anna University", "start": "2014", "end": "2018", "cgpa": "8.4"}],
    "certifications": ["AWS Certified Developer - Associate"],
}

JD_DATA = {
    "title": "Backend Engineer", "seniority": "senior", "yearsRequired": 5,
    "mustHave": ["Python", "AWS", "Docker"], "niceToHave": ["Terraform"], "responsibilities": ["Build APIs"],
    "keywordsWithSynonyms": [{"term": "Kubernetes", "synonyms": ["K8s"], "weight": 2},
                             {"term": "PostgreSQL", "synonyms": ["Postgres"], "weight": 3}],
}

FIT_DATA = {"items": [{"requirement": "Python", "status": "met", "evidence": "Python services"}],
            "titleDomainRelevance": 0.8, "notes": ""}


@pytest.fixture
def strong() -> Resume:
    return Resume.model_validate(copy.deepcopy(STRONG))


@pytest.fixture
def strong_dict() -> dict:
    return copy.deepcopy(STRONG)


@pytest.fixture
def jd_data() -> dict:
    return copy.deepcopy(JD_DATA)


@pytest.fixture
def jd() -> JD:
    return JD.model_validate(copy.deepcopy(JD_DATA))


def envelope(payload) -> httpx.Response:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})


def prompt_of(request: httpx.Request) -> str:
    return json.loads(request.content)["contents"][0]["parts"][0]["text"]


def classify(prompt: str) -> str:
    for marker, kind in [
        ("Convert this resume text into the Resume schema", "P1"),
        ("From this job description extract", "P2"),
        ("For each must-have in JD.mustHave", "P3"),
        ("Rewrite the resume JSON to better match this JD", "P4"),
        ("Write three short outreach drafts", "P5"),
    ]:
        if marker in prompt:
            return kind
    return "other"


class FakeGemini:
    """httpx MockTransport handler that answers each prompt kind and records every call."""

    def __init__(self, resume=None, jd=None, fit=None, rewrites=None, outreach=None):
        self.resume, self.jd, self.fit = resume or STRONG, jd or JD_DATA, fit or FIT_DATA
        self.rewrites = list(rewrites or [])
        self.outreach = list(outreach or [])
        self.calls: list[tuple[str, httpx.Request, str]] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        prompt = prompt_of(request)
        kind = classify(prompt)
        self.calls.append((kind, request, prompt))
        if kind == "P1":
            return envelope(self.resume)
        if kind == "P2":
            return envelope(self.jd)
        if kind == "P3":
            return envelope(self.fit)
        if kind == "P4":
            return envelope(self.rewrites.pop(0))
        if kind == "P5":
            return envelope(self.outreach.pop(0))
        return httpx.Response(400, json={"error": {"message": "unknown"}})

    def count(self, kind: str) -> int:
        return sum(1 for k, *_ in self.calls if k == kind)

    def prompts(self, kind: str) -> list[str]:
        return [p for k, _, p in self.calls if k == kind]


async def _no_sleep(_):
    return None


def make_client(fake: FakeGemini | None = None, **overrides) -> TestClient:
    settings = Settings(_env_file=None, GEMINI_API_KEY=overrides.pop("GEMINI_API_KEY", KEY), **overrides)
    app = create_app(settings)
    if fake is not None:
        app.state.gemini_transport = fake.transport
    app.state.sleep = _no_sleep
    return TestClient(app)


@pytest.fixture
def fake() -> FakeGemini:
    return FakeGemini()


@pytest.fixture
def client(fake) -> TestClient:
    return make_client(fake)
