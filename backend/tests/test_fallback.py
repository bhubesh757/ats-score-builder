"""Automatic model fallback (FallbackLLM) and context engineering (app/context.py)."""
import json

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.context import clean_text, prune, resume_for_model, restore_contact
from app.gemini import GeminiError
from app.llm import FallbackLLM
from app.main import create_app
from app.providers import PROVIDERS
from app.schemas import JD, Resume
from tests.conftest import STRONG

KEY = "AIza-user-key-not-real-0123456789"


class Stub:
    def __init__(self, model, error=None):
        self.model, self.error, self.calls = model, error, 0

    async def generate_json(self, **kw):
        self.calls += 1
        if self.error:
            raise GeminiError(self.error, f"{self.error} on {self.model}")
        return JD(title=self.model)


async def test_falls_back_and_sticks_with_the_model_that_worked():
    a, b, c = Stub("slow", "timeout"), Stub("ok"), Stub("spare")
    seen = []
    f = FallbackLLM([a, b, c], on_switch=seen.append)
    assert (await f.generate_json()).title == "ok"
    assert (await f.generate_json()).title == "ok"
    assert a.calls == 1 and b.calls == 2 and c.calls == 0      # the failed model is not paid for twice
    assert seen == ["ok"] and f.model == "ok" and f.tried == [("slow", "timeout")]


async def test_auth_errors_do_not_fall_back():
    a, b = Stub("x", "auth"), Stub("y")
    try:
        await FallbackLLM([a, b]).generate_json()
        raise AssertionError("expected auth error")
    except GeminiError as e:
        assert e.kind == "auth" and b.calls == 0


async def test_all_failing_raises_the_last_error():
    try:
        await FallbackLLM([Stub("a", "timeout"), Stub("b", "not_found")]).generate_json()
        raise AssertionError("expected error")
    except GeminiError as e:
        assert e.kind == "not_found"


def test_route_switches_gemini_model_and_logs_the_one_that_answered():
    gem = next(p for p in PROVIDERS if p.id == "gemini")
    assert gem.fallback_models, "gemini needs fallback models"
    asked = []

    def handle(req: httpx.Request):
        model = req.url.path.rsplit("/", 1)[1].split(":")[0]
        asked.append(model)
        if model == "broken-model":
            return httpx.Response(404, json={"error": {"message": "not found"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})

    app = create_app(Settings(_env_file=None, GEMINI_API_KEY=""))
    app.state.gemini_transport = httpx.MockTransport(handle)
    r = TestClient(app).post("/api/llm/test", json={"model": "broken-model"},
                             headers={"X-LLM-Key": KEY, "X-LLM-Provider": "gemini"})
    assert r.status_code == 200, r.text
    assert asked[0] == "broken-model" and r.json()["model"] == asked[-1] == gem.fallback_models[0]


def test_clean_text_and_prune():
    raw = "Senior   Engineer\t\u00a0 \r\n\r\n\r\n\r\nPython\u2003 AWS   \n" + "x" * 50
    out = clean_text(raw, 1000)
    assert out.startswith("Senior Engineer\n\nPython AWS\n") and "\r" not in out
    assert clean_text("line\n" * 1000, 100).endswith("[…truncated]")
    assert prune({"a": "", "b": [], "c": {"d": None}, "e": [1, "", {}], "f": 0}) == {"e": [1], "f": 0}


def test_contact_details_are_not_sent_and_are_restored():
    r = Resume.model_validate(STRONG)
    sent = json.dumps(resume_for_model(r))
    assert r.email not in sent and r.phone not in sent and "github.com" not in sent and r.name in sent
    blanked = r.model_copy(update={"email": "", "phone": "", "links": []})
    back = restore_contact(blanked, r)
    assert (back.email, back.phone, back.links) == (r.email, r.phone, r.links)
