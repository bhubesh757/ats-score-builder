from functools import lru_cache
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]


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

    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.8-flash"
    ALLOWED_MODELS: Annotated[list[str], NoDecode] = DEFAULT_MODELS
    CORS_ORIGINS: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    REQUEST_TIMEOUT: float = 60.0
    RATE_LIMIT_PER_MINUTE: int = 20
    MAX_BODY_BYTES: int = 1_000_000
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/models"

    @field_validator("ALLOWED_MODELS", "CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_lists(cls, v):
        return _split(v)


@lru_cache
def get_settings() -> Settings:
    return Settings()
