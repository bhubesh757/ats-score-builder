from functools import lru_cache
from typing import Annotated, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

VERSION = "0.7.0"

DEFAULT_MODELS = ["gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash"]


def _split(v):
    """Accept a JSON-ish list, a Python list or a comma-separated string."""
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("["):
            import json

            return json.loads(s)
        return [x.strip() for x in s.split(",") if x.strip()]
    return v


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Which LLM answers the prompts: "gemini" (default), "openrouter" (Gemini through OpenRouter), "openai" (any
    # OpenAI-compatible API, e.g. OpenAI, Groq, Ollama at http://localhost:11434/v1) or "mock" (offline, no key).
    LLM_PROVIDER: Literal["gemini", "openrouter", "openai", "mock"] = "gemini"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.8-flash"
    ALLOWED_MODELS: Annotated[list[str], NoDecode] = DEFAULT_MODELS
    CORS_ORIGINS: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # Seconds to wait for one model call. Thinking models (Gemini 3 preview, GPT-6, Claude) can take well over a minute
    # on a full resume; a shorter limit cuts the call off after the provider has already spent the tokens.
    REQUEST_TIMEOUT: float = 240.0

    # ---- Job Radar (app/jobradar). Off unless JOBRADAR_ENABLED=true. ----
    JOBRADAR_ENABLED: bool = False
    JOBRADAR_TOKEN: str = ""  # when set, Job Radar calls need "Authorization: Bearer <token>"
    JOBRADAR_DB_PATH: str = "jobradar.db"
    JOBRADAR_SCHEDULER: bool = True  # run the 6-hourly scheduler in this process (one process only)
    ADZUNA_APP_ID: str = ""
    ADZUNA_APP_KEY: str = ""
    GMAIL_ACCESS_TOKEN: str = ""  # OAuth access token with the gmail.readonly scope only
    JOOBLE_API_KEY: str = ""
    JSEARCH_API_KEY: str = ""
    # Outbound requests made for plugins and pasted links are https to public addresses only unless these are set.
    JOBRADAR_ALLOW_HTTP: bool = False
    JOBRADAR_ALLOW_PRIVATE_NETWORKS: bool = False
    APPLYFORGE_BASE_URL: str = ""  # e.g. http://localhost:8080 (ApplyForge backend)
    APPLYFORGE_TOKEN: str = ""  # ApplyForge bearer token (from its /v1/auth/token)
    # Automatic model fallback: per-attempt time limit when other models are left to try, and how many to try.
    MODEL_FALLBACK: bool = True
    FALLBACK_TIMEOUT: float = 90.0
    MAX_FALLBACKS: int = 2
    RATE_LIMIT_PER_MINUTE: int = 20
    MAX_BODY_BYTES: int = 1_000_000
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/models"
    OPENAI_API_KEY: str = ""  # may stay empty for a local server such as Ollama
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OPENAI_MODEL: str = "gpt-4o-mini"
    # OpenRouter: model ids are "google/" + a name from ALLOWED_MODELS. The key may come from this env var or,
    # when ALLOW_CLIENT_KEYS is on, from the user's own key sent per request in the X-LLM-Key header (never stored).
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    ALLOW_CLIENT_KEYS: bool = True
    # Optional server keys for the other providers users can pick in Preferences (X-LLM-Provider). A user's own key
    # (header or saved) always wins; with only a server key, models are limited to the provider's curated list.
    ANTHROPIC_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    MISTRAL_API_KEY: str = ""
    DEEPSEEK_API_KEY: str = ""
    XAI_API_KEY: str = ""
    TOGETHER_API_KEY: str = ""
    # Local Ollama (OpenAI-compatible, no key), e.g. http://localhost:11434/v1. Empty: Ollama is not offered.
    OLLAMA_BASE_URL: str = ""
    OLLAMA_MODEL: str = "llama3.2"
    # Folder with the built frontend (index.html). Empty: API only.
    STATIC_DIR: str = ""
    # PostgreSQL for settings, role pack history and the usage log. Empty: storage endpoints answer 503.
    DATABASE_URL: str = ""
    # Fernet key (base64, 32 bytes) that encrypts saved API keys. Empty: keys cannot be saved on the server.
    SETTINGS_SECRET: str = ""

    @field_validator("ALLOWED_MODELS", "CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_lists(cls, v):
        return _split(v)


@lru_cache
def get_settings() -> Settings:
    return Settings()
