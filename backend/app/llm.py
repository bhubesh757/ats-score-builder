"""LLM provider selection.

Every provider exposes the same coroutine:

    generate_json(*, system, prompt, json_schema, model_cls, task="", inputs=None) -> model_cls instance

- "gemini": the existing GeminiClient (app/gemini.py).
- "openrouter": Gemini models through OpenRouter (OpenAI-compatible), with the server key or the user's own key.
- "openai": any OpenAI-compatible chat-completions API (OpenAI, Groq, Together, vLLM, Ollama's /v1).
- "mock":   app/mock_llm.py, offline and deterministic; uses `task` and `inputs` instead of the prompt text.

Keys come from environment variables (see app/config.py) or, for OpenRouter, from the user's own key passed in for
one request. Keys are only ever put in the Authorization header. Nothing here logs keys, prompts or responses.
"""
import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .config import Settings
from .gemini import GeminiClient, GeminiError, http_timeout, timeout_error

log = logging.getLogger("ats.llm")

T = TypeVar("T", bound=BaseModel)

# One error type for every provider; the name stays for backward compatibility with routes and tests.
LLMError = GeminiError


class LLMClient(Protocol):
    model: str

    async def generate_json(
        self, *, system: str, prompt: str, json_schema: dict, model_cls: type[T],
        task: str = "", inputs: dict | None = None,
    ) -> T: ...


def _strip_fences(t: str) -> str:
    t = re.sub(r"^```(?:json)?\s*", "", t.strip(), flags=re.I)
    return re.sub(r"\s*```$", "", t)


def parse_and_validate(text: str, model_cls: type[T]) -> tuple[T | None, str]:
    """(value, "") on success, (None, reason) otherwise."""
    if not text.strip():
        return None, "The response was empty."
    try:
        parsed = json.loads(_strip_fences(text))
    except ValueError as e:
        return None, f"Invalid JSON: {e}"
    try:
        return model_cls.model_validate(parsed), ""
    except ValidationError as e:
        msg = "; ".join(f"{'.'.join(str(x) for x in i['loc']) or '(root)'}: {i['msg']}" for i in e.errors()[:8])
        return None, f"Schema validation failed: {msg}"


def map_openai_error(status: int) -> LLMError:
    if status in (401, 403):
        return LLMError("auth", "The AI provider rejected the API key (invalid, revoked or not permitted).", status)
    if status == 402:
        return LLMError("quota", "The AI provider account has no credits left. Add credits or use another key.", status)
    if status == 404:
        return LLMError("not_found", "The configured AI model or endpoint was not found.", status)
    if status == 429:
        return LLMError("quota", "AI provider quota or rate limit reached. Wait a minute and try again.", status)
    if status >= 500 or status == 408:
        return LLMError("server", "The AI provider is temporarily unavailable. Please try again shortly.", status)
    return LLMError("bad_request", f"The AI provider returned an error ({status}).", status)


class OpenAICompatClient:
    """Chat completions in JSON mode. The schema is put in the prompt, so it also works where structured outputs are not supported."""

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        temperature: float | None = 0.2,
        extra_headers: dict[str, str] | None = None,
        json_mode: bool = True,
        extra_body: dict[str, Any] | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport
        self.sleep = sleep
        self.temperature = temperature
        self.extra_headers = dict(extra_headers or {})
        self.json_mode = json_mode  # False: no response_format (e.g. Anthropic's compatibility layer refuses json_object)
        self.extra_body = dict(extra_body or {})

    async def _post(self, body: dict) -> Any:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        retried = False
        while True:
            try:
                async with httpx.AsyncClient(transport=self.transport, timeout=http_timeout(self.timeout)) as http:
                    res = await http.post(f"{self.base_url}/chat/completions", headers=headers, json=body)
            except httpx.TimeoutException:
                raise timeout_error(self.timeout) from None  # no retry: the tokens may already be spent
            except httpx.HTTPError:
                raise LLMError("network", "Network error: the server could not reach the AI provider. Try again.") from None
            if res.is_success:
                try:
                    return res.json()
                except ValueError:
                    return {}
            err = map_openai_error(res.status_code)
            if not retried and err.kind in ("quota", "server") and res.status_code != 402:
                retried = True
                await self.sleep(2.0 if err.kind == "quota" else 1.0)
                continue
            log.warning("llm error kind=%s status=%s", err.kind, err.status)
            raise err

    @staticmethod
    def _text(data: Any) -> str:
        try:
            return str(data["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError):
            return ""

    async def generate_json(
        self, *, system: str, prompt: str, json_schema: dict, model_cls: type[T],
        task: str = "", inputs: dict | None = None,
    ) -> T:
        schema_note = f"\n\nReturn one JSON object that matches this JSON Schema:\n{json.dumps(json_schema, separators=(',', ':'))}"

        async def call(p: str) -> str:
            body: dict[str, Any] = {
                **self.extra_body,
                "model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": p + schema_note}],
            }
            if self.temperature is not None:
                body["temperature"] = self.temperature
            if self.json_mode:
                body["response_format"] = {"type": "json_object"}
            return self._text(await self._post(body))

        value, err = parse_and_validate(await call(prompt), model_cls)
        if value is not None:
            return value
        value, _ = parse_and_validate(await call(
            f"{prompt}\n\nYour previous output was invalid ({err[:600]}). Return corrected JSON only, matching the schema exactly."
        ), model_cls)
        if value is not None:
            return value
        raise LLMError("invalid_response", "The AI provider returned a response that could not be understood. Please try again.")


OPENROUTER_HEADERS = {"X-Title": "Kindred ATS match"}


def openrouter_model(name: str) -> str:
    """ALLOWED_MODELS holds bare Gemini names; OpenRouter wants "google/<name>". Other ids pass through."""
    return f"google/{name}" if "/" not in name and name.startswith("gemini") else name


def make_client(
    s: Settings,
    model: str | None,
    *,
    api_key: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> LLMClient:
    """Builds the provider for one request.

    `model` (already checked against ALLOWED_MODELS by the route) is honoured for Gemini and OpenRouter.
    `api_key` is the user's own OpenRouter key: when given, the request goes to OpenRouter whatever LLM_PROVIDER says.
    """
    if api_key:
        return OpenAICompatClient(
            api_key, openrouter_model(model or s.GEMINI_MODEL), base_url=s.OPENROUTER_BASE_URL,
            timeout=s.REQUEST_TIMEOUT, transport=transport, sleep=sleep, extra_headers=OPENROUTER_HEADERS,
        )
    if s.LLM_PROVIDER == "mock":
        from .mock_llm import MockLLM

        return MockLLM()
    if s.LLM_PROVIDER == "openrouter":
        return OpenAICompatClient(
            s.OPENROUTER_API_KEY, openrouter_model(model or s.GEMINI_MODEL), base_url=s.OPENROUTER_BASE_URL,
            timeout=s.REQUEST_TIMEOUT, transport=transport, sleep=sleep, extra_headers=OPENROUTER_HEADERS,
        )
    if s.LLM_PROVIDER == "openai":
        return OpenAICompatClient(
            s.OPENAI_API_KEY, s.OPENAI_MODEL, base_url=s.OPENAI_BASE_URL, timeout=s.REQUEST_TIMEOUT,
            transport=transport, sleep=sleep,
        )
    return GeminiClient(
        s.GEMINI_API_KEY, model or s.GEMINI_MODEL, base_url=s.GEMINI_BASE_URL, timeout=s.REQUEST_TIMEOUT,
        transport=transport, sleep=sleep,
    )


def provider_configured(s: Settings) -> bool:
    if s.LLM_PROVIDER == "mock":
        return True
    if s.LLM_PROVIDER == "openrouter":
        return bool(s.OPENROUTER_API_KEY)
    if s.LLM_PROVIDER == "openai":
        return bool(s.OPENAI_API_KEY) or not s.OPENAI_BASE_URL.startswith("https://api.openai.com")
    return bool(s.GEMINI_API_KEY)


# Errors where another model may well succeed. Not auth/no_key (every model would fail the same way).
FALLBACK_KINDS = {"timeout", "not_found", "server", "quota", "invalid_response", "schema_unsupported", "bad_request", "network"}


class FallbackLLM:
    """Tries the chosen model, then each fallback model in order, when a call fails in a way another model can fix.

    Once a fallback answers, later calls in the same request start with it (analyze makes three calls), so a broken
    or overloaded model is only paid for once. `on_switch(model)` lets the route record which model really answered.
    """

    def __init__(self, clients: list[LLMClient], on_switch: Callable[[str], None] | None = None):
        assert clients
        self.clients = list(clients)
        self.on_switch = on_switch
        self.tried: list[tuple[str, str]] = []  # (model, error kind), for logs and tests

    @property
    def model(self) -> str:
        return self.clients[0].model

    async def generate_json(self, **kw):
        last: LLMError | None = None
        for i, c in enumerate(list(self.clients)):
            try:
                out = await c.generate_json(**kw)
            except LLMError as e:
                if e.kind not in FALLBACK_KINDS:
                    raise
                self.tried.append((c.model, e.kind))
                log.warning("model failed kind=%s model=%s; trying next", e.kind, c.model)
                last = e
                continue
            if i:
                self.clients = [c] + [x for x in self.clients if x is not c]
                if self.on_switch:
                    self.on_switch(c.model)
            return out
        assert last is not None
        raise last
