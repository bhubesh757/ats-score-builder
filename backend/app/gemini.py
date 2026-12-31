"""Async Gemini client: JSON mode, schema fallback, validated output, bounded retries.

The API key is only ever put in the `x-goog-api-key` header. Nothing here logs request or response bodies.
"""
import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any, Literal, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger("ats.gemini")

ErrorKind = Literal[
    "no_key", "auth", "quota", "server", "network", "not_found",
    "schema_unsupported", "invalid_response", "bad_request",
]

T = TypeVar("T", bound=BaseModel)


class GeminiError(Exception):
    def __init__(self, kind: ErrorKind, message: str, status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status = status


def _detail(body_text: str) -> str:
    try:
        return str(json.loads(body_text).get("error", {}).get("message", ""))
    except Exception:
        return ""


def map_http_error(status: int, body_text: str, model: str) -> GeminiError:
    detail = _detail(body_text)
    if status == 400 and re.search("schema", detail, re.I) and not re.search("api key", detail, re.I):
        return GeminiError("schema_unsupported", "Gemini rejected the response schema.", status)
    if status in (400, 401, 403):
        return GeminiError("auth", "The server's Gemini API key is invalid or not permitted.", status)
    if status == 404:
        return GeminiError("not_found", f'Model "{model}" was not found for the server\'s key. Pick another model.', status)
    if status == 429:
        return GeminiError("quota", "Gemini quota or rate limit reached. Wait a minute and try again.", status)
    if status >= 500 or status == 408:
        return GeminiError("server", "Gemini is temporarily unavailable. Please try again shortly.", status)
    return GeminiError("bad_request", f"Gemini returned an error ({status}).", status)


def extract_text(data: Any) -> str:
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return ""
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict))


def _strip_fences(t: str) -> str:
    t = re.sub(r"^```(?:json)?\s*", "", t.strip(), flags=re.I)
    return re.sub(r"\s*```$", "", t)


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta/models",
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        temperature: float = 0.2,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport
        self.sleep = sleep
        self.temperature = temperature

    async def _post(self, body: dict) -> Any:
        url = f"{self.base_url}/{quote(self.model, safe='')}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}
        retried = False
        while True:
            try:
                async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout) as http:
                    res = await http.post(url, headers=headers, json=body)
            except httpx.HTTPError:
                # Deliberately do not include the exception text: it can echo URLs/headers.
                raise GeminiError("network", "Network error: the server could not reach Google Gemini. Try again.") from None
            if res.is_success:
                try:
                    return res.json()
                except ValueError:
                    return {}
            err = map_http_error(res.status_code, res.text, self.model)
            if not retried and err.kind in ("quota", "server"):
                retried = True
                await self.sleep(2.0 if err.kind == "quota" else 1.0)
                continue
            log.warning("gemini error kind=%s status=%s", err.kind, err.status)
            raise err

    def _body(self, system: str, prompt: str, schema_key: str, schema: Any) -> dict:
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "responseMimeType": "application/json",
                schema_key: schema,
            },
        }

    async def generate_json(
        self, *, system: str, prompt: str, json_schema: dict, model_cls: type[T],
        task: str = "", inputs: dict | None = None,
    ) -> T:
        """Call Gemini in JSON mode and validate with pydantic; retries once with the validation error appended.

        `task` and `inputs` are only used by the offline mock provider (app/mock_llm.py); real providers ignore them.
        """
        if not self.api_key:
            raise GeminiError("no_key", "Server is not configured: GEMINI_API_KEY is missing.")
        schema_key = "responseJsonSchema"

        async def call(p: str) -> str:
            nonlocal schema_key
            try:
                return extract_text(await self._post(self._body(system, p, schema_key, json_schema)))
            except GeminiError as e:
                if e.kind == "schema_unsupported" and schema_key == "responseJsonSchema":
                    schema_key = "responseSchema"
                    return extract_text(await self._post(self._body(system, p, schema_key, json_schema)))
                raise

        def attempt(text: str) -> tuple[T | None, str]:
            if not text.strip():
                return None, "The response was empty."
            try:
                parsed = json.loads(_strip_fences(text))
            except ValueError as e:
                return None, f"Invalid JSON: {e}"
            try:
                return model_cls.model_validate(parsed), ""
            except ValidationError as e:
                msg = "; ".join(
                    f"{'.'.join(str(x) for x in i['loc']) or '(root)'}: {i['msg']}" for i in e.errors()[:8]
                )
                return None, f"Schema validation failed: {msg}"

        value, err = attempt(await call(prompt))
        if value is not None:
            return value
        value, _ = attempt(await call(
            f"{prompt}\n\nYour previous output was invalid ({err[:600]}). Return corrected JSON only, matching the schema exactly."
        ))
        if value is not None:
            return value
        raise GeminiError("invalid_response", "Gemini returned a response that could not be understood. Please try again.")
