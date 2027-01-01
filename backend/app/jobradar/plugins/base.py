"""What a plugin is: a manifest plus one of fetch / apply / emit (FLOW-SPEC 1.2)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ...config import Settings
from ..models import Candidate, RawJob
from ..pipeline.agents import AgentContext
from ..sources.base import SourceContext, SourceError
from .netguard import SafeHttp
from .schema import Matcher, TooSlow, validate_config, with_defaults

Kind = Literal["source", "step", "output"]
MAX_DESCRIPTION = 50_000


class SecretSpec(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
    label: str
    required: bool = True


class Manifest(BaseModel):
    id: str
    name: str
    kind: Kind
    origin: Literal["builtin", "custom"] = "builtin"
    description: str = ""
    version: int = 1
    configSchema: dict = {"type": "object", "properties": {}}
    secrets: list[SecretSpec] = []
    network: list[str] = []  # exact hosts or "*.example.com"; [] = no network
    attribution: str = ""
    experimental: bool = False


class PluginError(SourceError):
    """Source error codes plus: blocked | too_large | llm."""


@dataclass
class PluginContext:
    source: SourceContext
    http: SafeHttp
    secrets: dict[str, str]  # only this manifest's secrets
    agent: AgentContext | None  # None when testing a source
    log: Callable[[str, str], None]  # (level, message), already redacted
    warn: Callable[[str], None]
    now: datetime
    instance_id: str
    preview: bool = False  # test run: no DB writes, no webhook delivery
    send: bool = False  # test run of a webhook: deliver one message
    llm_calls: int = 0
    flow_id: str = "default"
    note: str = ""
    app: Settings | None = None
    # (agent name, status, items in, items out, model calls, ms, note): the Runs page's agent steps
    records: list[tuple] = field(default_factory=list)


@dataclass
class EmitResult:
    delivered: int = 0
    note: str = ""
    preview: Any = None


class Plugin:
    """Base class. A source defines fetch(), a step apply(), an output emit()."""

    manifest: Manifest
    env: dict[str, str] = {}  # secret name -> environment setting used when nothing is saved
    filter_step = False  # a failing filter caps every job at "review"

    def check(self, config: dict) -> tuple[str, str] | None:
        """Rules the schema cannot say, as (field, rule)."""
        return None

    def matcher(self) -> Matcher | None:
        return None

    def filters(self, config: dict) -> dict:
        """This plugin's part of the shared Filters; most have none."""
        return {}

    def clean(self, config: dict) -> tuple[dict, list[tuple[str, str]]]:
        """(known keys given, problems). Call with_defaults() on the result before running."""
        match = self.matcher()
        try:
            given, errors = validate_config(self.manifest.configSchema, config, *([match] if match else []))
        except TooSlow as e:
            return {}, [(e.field, "its pattern took too long to check")]
        if not errors:
            bad = self.check(with_defaults(self.manifest.configSchema, given))
            if bad:
                errors.append(bad)
        return given, errors

    def configure(self, config: dict) -> dict:
        """The validated config with defaults. Raises PluginError("config")."""
        given, errors = self.clean(config)
        if errors:
            raise PluginError("config", f"{errors[0][0]}: {errors[0][1]}")
        return with_defaults(self.manifest.configSchema, given)

    # one of these, by kind
    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        raise NotImplementedError

    async def apply(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> list[Candidate]:
        raise NotImplementedError

    async def emit(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> EmitResult:
        raise NotImplementedError

