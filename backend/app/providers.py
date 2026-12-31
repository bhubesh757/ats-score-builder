"""Provider registry: every LLM provider a user can pick in Preferences, with its endpoint and a curated model list.

Model ids and base URLs were checked against each provider's official docs (and the public OpenRouter catalogue) on
2026-12-31. The static lists are a fallback: GET /api/providers/{id}/models asks the provider for its live list.

Keys are only ever put in request headers (Bearer, x-goog-api-key or x-api-key). Nothing here logs keys.
"""
import asyncio
import hashlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from .config import Settings
from .gemini import GeminiClient
from .llm import OPENROUTER_HEADERS, LLMClient, OpenAICompatClient, openrouter_model, provider_configured

log = logging.getLogger("ats.providers")

Kind = Literal["gemini", "openai_compat", "mock"]


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    kind: Kind
    base_url: str
    key_url: str
    key_prefix: str
    default_model: str
    models: tuple[tuple[str, str], ...]  # (id, label)
    needs_key: bool = True
    env_key: str = ""  # Settings attribute holding the server's own key for this provider
    # Request options for the OpenAI-compatible client.
    temperature: float | None = 0.2
    json_mode: bool = True
    extra_body: dict[str, Any] = field(default_factory=dict)
    extra_headers: dict[str, str] = field(default_factory=dict)
    # Tried in order when the chosen model times out, is missing, overloaded or answers badly (FallbackLLM).
    fallback_models: tuple[str, ...] = ()

    def public(self, *, server_key: bool, models: list[dict] | None = None) -> dict:
        return {
            "id": self.id, "label": self.label, "kind": self.kind, "keyUrl": self.key_url, "keyPrefix": self.key_prefix,
            "defaultModel": self.default_model,
            "models": models if models is not None else [{"id": i, "label": lb} for i, lb in self.models],
            "needsKey": self.needs_key, "serverKey": server_key,
        }

    def static_models(self) -> list[dict]:
        return [{"id": i, "label": lb} for i, lb in self.models]


GEMINI_MODELS = (
    # Ordered by what answered fastest on a real AI Studio key, 2026-12-31 (one tiny JSON call each):
    # working: 3.5-flash-lite 1.0s, 3.1-flash-lite 1.1s, 3-flash-preview 2.4s, 3.5-flash 10s, 3.6-flash 20s;
    # no answer within 90s: 3.8-flash, 3.7-flash, 4-hydrogen; paid tier only (429 on that key): pro, 4-carbon, 4-neon.
    ("gemini-3-flash-preview", "Gemini 3 Flash (preview) · fast, recommended"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite · fastest"),
    ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite · fast"),
    ("gemini-3.5-flash", "Gemini 3.5 Flash"),
    ("gemini-3.6-flash", "Gemini 3.6 Flash · slow"),
    ("gemini-3.8-flash", "Gemini 3.8 Flash · may time out"),
    ("gemini-3.7-flash", "Gemini 3.7 Flash · may time out"),
    ("gemini-4-hydrogen", "Gemini Hydrogen · may time out"),
    ("gemini-helium", "Gemini Helium"),
    ("gemini-4-carbon", "Gemini Carbon · paid tier"),
    ("gemini-4-neon", "Gemini Neon · paid tier"),
    ("gemini-3.1-pro-preview", "Gemini 3.1 Pro (preview) · paid tier"),
)

OPENROUTER_MODELS = (
    # https://openrouter.ai/api/v1/models (public catalogue, 2026-12-31)
    ("google/gemini-3.8-flash", "Google: Gemini 3.8 Flash"),
    ("google/gemini-4-hydrogen", "Google: Gemini 4 Hydrogen"),
    ("google/gemini-4-carbon", "Google: Gemini 4 Carbon"),
    ("google/gemini-4-neon", "Google: Gemini 4 Neon"),
    ("google/gemini-helium", "Google: Gemini Helium"),
    ("google/gemini-3.7-flash", "Google: Gemini 3.7 Flash"),
    ("google/gemini-3.6-flash", "Google: Gemini 3.6 Flash"),
    ("google/gemini-3.5-flash-lite", "Google: Gemini 3.5 Flash Lite"),
    ("google/gemini-3.1-pro-preview", "Google: Gemini 3.1 Pro Preview"),
    ("anthropic/claude-opus-5.6", "Anthropic: Claude Opus 5.6"),
    ("anthropic/claude-sonnet-5.6", "Anthropic: Claude Sonnet 5.6"),
    ("anthropic/claude-haiku-5.5", "Anthropic: Claude Haiku 5.5"),
    ("openai/gpt-6.3-astra", "OpenAI: GPT-6.3 Astra"),
    ("openai/gpt-6.2-sol", "OpenAI: GPT-6.2 Sol"),
    ("openai/gpt-6.1-terra", "OpenAI: GPT-6.1 Terra"),
    ("openai/gpt-6-luna", "OpenAI: GPT-6 Luna"),
    ("openai/gpt-oss-120b", "OpenAI: gpt-oss-120b"),
    ("x-ai/grok-4.7", "xAI: Grok 4.7"),
    ("deepseek/deepseek-v4.1-flash", "DeepSeek: DeepSeek V4.1 Flash"),
    ("deepseek/deepseek-v4-pro", "DeepSeek: DeepSeek V4 Pro"),
    ("mistralai/mistral-large-4-0", "Mistral: Mistral Large 4"),
    ("mistralai/mistral-medium-3-5", "Mistral: Mistral Medium 3.5"),
    ("meta-llama/llama-4-maverick", "Meta: Llama 4 Maverick"),
    ("meta-llama/llama-3.3-70b-instruct", "Meta: Llama 3.3 70B Instruct"),
    ("qwen/qwen4-max", "Qwen: Qwen4 Max"),
    ("moonshotai/kimi-k3.1-pro", "MoonshotAI: Kimi K3.1 Pro"),
    ("z-ai/glm-5.4", "Z.ai: GLM 5.4"),
)

PROVIDERS: tuple[Provider, ...] = (
    Provider(
        "openrouter", "OpenRouter", "openai_compat", "https://openrouter.ai/api/v1",
        "https://openrouter.ai/settings/keys", "sk-or-", "google/gemini-3.8-flash", OPENROUTER_MODELS,
        env_key="OPENROUTER_API_KEY", extra_headers=OPENROUTER_HEADERS,
        fallback_models=("google/gemini-3.6-flash", "google/gemini-3.5-flash-lite"),
    ),
    Provider(
        "gemini", "Google Gemini (AI Studio)", "gemini", "https://generativelanguage.googleapis.com/v1beta/models",
        "https://aistudio.google.com/apikey", "AIza", "gemini-3-flash-preview", GEMINI_MODELS, env_key="GEMINI_API_KEY",
        fallback_models=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    ),
    Provider(
        # https://developers.openai.com/api/docs/models ; GPT-6 family rejects a custom temperature, so none is sent.
        "openai", "OpenAI", "openai_compat", "https://api.openai.com/v1", "https://platform.openai.com/api-keys", "sk-",
        "gpt-6.1-terra",
        (("gpt-6.3-astra", "GPT-6.3 Astra"), ("gpt-6.2-sol", "GPT-6.2 Sol"), ("gpt-6.1-terra", "GPT-6.1 Terra"),
         ("gpt-6-luna", "GPT-6 Luna")),
        env_key="OPENAI_API_KEY", temperature=None,
    ),
    Provider(
        # https://platform.claude.com/docs/en/api/openai-sdk : the compatibility layer refuses response_format
        # json_object and a temperature below 1 on current models, so neither is sent (the schema is in the prompt).
        "anthropic", "Anthropic (Claude)", "openai_compat", "https://api.anthropic.com/v1",
        "https://platform.claude.com/settings/keys", "sk-ant-", "claude-sonnet-5-6",
        (("claude-opus-5-6", "Claude Opus 5.6"), ("claude-sonnet-5-6", "Claude Sonnet 5.6"),
         ("claude-haiku-5-5", "Claude Haiku 5.5"), ("claude-fable-5-2", "Claude Fable 5.2"),
         ("claude-opus-5-5", "Claude Opus 5.5"), ("claude-sonnet-5-5", "Claude Sonnet 5.5")),
        env_key="ANTHROPIC_API_KEY", temperature=None, json_mode=False, extra_body={"max_tokens": 16000},
    ),
    Provider(
        # https://console.groq.com/docs/models
        "groq", "Groq", "openai_compat", "https://api.groq.com/openai/v1", "https://console.groq.com/keys", "gsk_",
        "openai/gpt-oss-120b",
        (("openai/gpt-oss-120b", "GPT-OSS 120B"), ("openai/gpt-oss-20b", "GPT-OSS 20B"),
         ("llama-3.3-70b-versatile", "Llama 3.3 70B Versatile"), ("llama-3.1-8b-instant", "Llama 3.1 8B Instant"),
         ("qwen/qwen3.8-27b", "Qwen 3.8 27B (preview)"), ("minimaxai/minimax-m2.7", "MiniMax M2.7 (preview)")),
        env_key="GROQ_API_KEY",
    ),
    Provider(
        # https://docs.mistral.ai (chat completions at api.mistral.ai/v1; -latest aliases from the usage docs)
        "mistral", "Mistral AI", "openai_compat", "https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys", "",
        "mistral-medium-latest",
        (("mistral-large-latest", "Mistral Large (latest)"), ("mistral-medium-latest", "Mistral Medium (latest)"),
         ("mistral-small-latest", "Mistral Small (latest)")),
        env_key="MISTRAL_API_KEY",
    ),
    Provider(
        # https://api-docs.deepseek.com/
        "deepseek", "DeepSeek", "openai_compat", "https://api.deepseek.com", "https://platform.deepseek.com/api_keys",
        "sk-", "deepseek-flash",
        (("deepseek-flash", "DeepSeek Flash (V4.1)"), ("deepseek-v4-pro", "DeepSeek V4 Pro")),
        env_key="DEEPSEEK_API_KEY",
    ),
    Provider(
        # https://docs.grok.com/docs/models ; base URL https://api.x.ai/v1
        "xai", "xAI (Grok)", "openai_compat", "https://api.x.ai/v1", "https://console.x.ai", "xai-", "grok-4.7",
        (("grok-4.7", "Grok 4.7"), ("grok-4.6", "Grok 4.6"), ("grok-4.5", "Grok 4.5"), ("grok-4.3", "Grok 4.3"),
         ("grok-4.20-0309-non-reasoning", "Grok 4.20 (non-reasoning)")),
        env_key="XAI_API_KEY",
    ),
    Provider(
        # https://docs.together.ai/docs/openai-api-compatibility and /docs/serverless-models
        "together", "Together AI", "openai_compat", "https://api.together.ai/v1",
        "https://api.together.ai/settings/api-keys", "", "deepseek-ai/DeepSeek-V4.1-Flash",
        (("deepseek-ai/DeepSeek-V4.1-Flash", "DeepSeek V4.1 Flash"), ("moonshotai/Kimi-K3.1-Pro", "Kimi K3.1 Pro"),
         ("moonshotai/Kimi-K3", "Kimi K3"), ("zai-org/GLM-5.3", "GLM 5.3"), ("zai-org/GLM-5.3-Flash", "GLM 5.3 Flash"),
         ("MiniMaxAI/MiniMax-M3.1-Flash", "MiniMax M3.1 Flash"), ("Qwen/Qwen3.5-9B", "Qwen 3.5 9B")),
        env_key="TOGETHER_API_KEY",
    ),
)

_BY_ID = {p.id: p for p in PROVIDERS}


def active_providers(s: Settings) -> list[Provider]:
    """The registry plus Ollama (only with OLLAMA_BASE_URL) and the offline mock (only with LLM_PROVIDER=mock)."""
    out = list(PROVIDERS)
    if s.OLLAMA_BASE_URL.strip():
        out.append(Provider(
            "ollama", "Ollama (local)", "openai_compat", s.OLLAMA_BASE_URL.strip().rstrip("/"), "https://ollama.com/library",
            "", s.OLLAMA_MODEL, ((s.OLLAMA_MODEL, s.OLLAMA_MODEL),), needs_key=False,
        ))
    if s.LLM_PROVIDER == "mock":
        out.append(Provider("mock", "Offline mock", "mock", "", "", "", "mock", (("mock", "Offline mock"),), needs_key=False))
    return out


def get_provider(s: Settings, pid: str) -> Provider | None:
    return next((p for p in active_providers(s) if p.id == pid), None)


def server_key(s: Settings, p: Provider) -> str:
    """The server's own key for this provider ("" when none). Never sent to the browser."""
    return str(getattr(s, p.env_key, "") or "") if p.env_key else ""


def server_usable(s: Settings, p: Provider) -> bool:
    """True when requests for this provider can run without a user key."""
    if not p.needs_key:
        return True
    if p.id == "openai" and s.LLM_PROVIDER == "openai":
        return provider_configured(s)  # may be a keyless OpenAI-compatible server set by OPENAI_BASE_URL
    return bool(server_key(s, p))


def server_base_url(s: Settings, p: Provider) -> str:
    """Base URL used with the server's own key (operators may point the configured provider elsewhere)."""
    if p.id == "openai" and s.LLM_PROVIDER == "openai":
        return s.OPENAI_BASE_URL
    if p.id == "openrouter":
        return s.OPENROUTER_BASE_URL
    if p.id == "gemini":
        return s.GEMINI_BASE_URL
    return p.base_url


def server_default_model(s: Settings, p: Provider) -> str:
    if p.id == "gemini":
        return s.GEMINI_MODEL
    if p.id == "openrouter":
        return openrouter_model(s.GEMINI_MODEL)
    if p.id == "openai" and s.LLM_PROVIDER == "openai":
        return s.OPENAI_MODEL
    return p.default_model


def make_provider_client(
    s: Settings, p: Provider, model: str, api_key: str, *, base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> LLMClient:
    if p.kind == "mock":
        from .mock_llm import MockLLM

        return MockLLM()
    if p.kind == "gemini":
        return GeminiClient(api_key, model, base_url=base_url or s.GEMINI_BASE_URL, timeout=s.REQUEST_TIMEOUT,
                            transport=transport, sleep=sleep)
    return OpenAICompatClient(
        api_key, model, base_url=base_url or p.base_url, timeout=s.REQUEST_TIMEOUT, transport=transport, sleep=sleep,
        temperature=p.temperature, json_mode=p.json_mode, extra_body=_extra_body(p, model), extra_headers=p.extra_headers,
    )


def _extra_body(p: Provider, model: str) -> dict:
    """OpenRouter: keep reasoning short on thinking models so a full resume answers in seconds, not minutes.
    OpenRouter ignores `reasoning` for models that do not reason."""
    body = dict(p.extra_body or {})
    if p.id == "openrouter":
        body.setdefault("reasoning", {"effort": "low", "exclude": True})
    return body


# ---------- live model listing ----------

CACHE_TTL = 600.0
_CACHE_MAX = 512
_NOT_CHAT = re.compile(
    r"embed|tts|whisper|dall-e|image|audio|realtime|moderation|transcri|speech|guard|rerank|ocr|sora|veo|imagen|"
    r"lyria|babbage|davinci", re.I)


class ModelCache:
    def __init__(self, ttl: float = CACHE_TTL):
        self.ttl = ttl
        self.items: dict[tuple[str, str], tuple[float, list[dict]]] = {}

    @staticmethod
    def key(pid: str, api_key: str) -> tuple[str, str]:
        return pid, hashlib.sha256(api_key.encode()).hexdigest() if api_key else ""

    def get(self, pid: str, api_key: str, now: float | None = None) -> list[dict] | None:
        now = time.monotonic() if now is None else now
        hit = self.items.get(self.key(pid, api_key))
        return hit[1] if hit and hit[0] > now else None

    def put(self, pid: str, api_key: str, models: list[dict], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if len(self.items) >= _CACHE_MAX:
            for k in [k for k, (exp, _) in self.items.items() if exp <= now] or list(self.items)[: _CACHE_MAX // 4]:
                self.items.pop(k, None)
        self.items[self.key(pid, api_key)] = (now + self.ttl, models)


def _dedupe(rows: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in rows:
        if r["id"] and r["id"] not in seen:
            seen.add(r["id"])
            out.append(r)
    return out[:1000]


def _parse_openrouter(data: Any) -> list[dict]:
    rows = []
    for m in data.get("data", []) if isinstance(data, dict) else []:
        mid = str(m.get("id", ""))
        out_mods = (m.get("architecture") or {}).get("output_modalities") or ["text"]
        if mid.endswith(":batch") or list(out_mods) != ["text"]:
            continue
        rows.append({"id": mid, "label": str(m.get("name") or mid)})
    return rows


def _parse_gemini(data: Any) -> list[dict]:
    rows = []
    for m in data.get("models", []) if isinstance(data, dict) else []:
        if "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        mid = str(m.get("name", "")).removeprefix("models/")
        if _NOT_CHAT.search(mid):
            continue
        rows.append({"id": mid, "label": str(m.get("displayName") or mid)})
    return rows


def _parse_openai(data: Any) -> list[dict]:
    items = data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []
    rows = []
    for m in items:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id", ""))
        if _NOT_CHAT.search(mid):
            continue
        if m.get("type") and m["type"] not in ("chat", "language", "model"):  # Together marks each model's type
            continue
        caps = m.get("capabilities")
        if isinstance(caps, dict) and caps.get("completion_chat") is False:  # Mistral
            continue
        rows.append({"id": mid, "label": str(m.get("display_name") or m.get("name") or mid)})
    return rows


async def fetch_live_models(
    s: Settings, p: Provider, api_key: str, *, base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict] | None:
    """The provider's own model list, or None on any failure. Errors are logged by kind only (never the key)."""
    base = (base_url or (s.GEMINI_BASE_URL if p.kind == "gemini" else p.base_url)).rstrip("/")
    headers: dict[str, str] = {}
    params: dict[str, Any] = {}
    if p.id == "openrouter":
        url, parse = f"{base}/models", _parse_openrouter  # public catalogue: no key needed
    elif p.kind == "gemini":
        if not api_key:
            return None
        url, parse, params = base, _parse_gemini, {"pageSize": 1000}
        headers["x-goog-api-key"] = api_key
    elif p.id == "anthropic":
        if not api_key:
            return None
        url, parse, params = f"{base}/models", _parse_openai, {"limit": 1000}
        headers.update({"x-api-key": api_key, "anthropic-version": "2023-06-01"})
    elif p.kind == "openai_compat":
        if p.needs_key and not api_key:
            return None
        url, parse = f"{base}/models", _parse_openai
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    else:
        return None
    try:
        async with httpx.AsyncClient(transport=transport, timeout=min(s.REQUEST_TIMEOUT, 10.0)) as http:
            res = await http.get(url, headers=headers, params=params)
        if not res.is_success:
            log.info("model list failed provider=%s status=%s", p.id, res.status_code)
            return None
        rows = _dedupe(parse(res.json()))
    except (httpx.HTTPError, ValueError, AttributeError, TypeError) as e:
        log.info("model list failed provider=%s type=%s", p.id, type(e).__name__)
        return None
    return rows or None
