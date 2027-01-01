"""User-built plugins: a stored definition becomes a plugin object. No user code is ever run."""
from __future__ import annotations

from typing import Any

from .ai import AiStep
from .common import CustomPlugin
from .http_json import HttpJsonSource
from .mcp import McpPlugin
from .models import Definition, validate
from .rss import RssSource
from .rule import RuleStep
from .webhook import WebhookOutput

TYPES: dict[str, type[CustomPlugin]] = {"http_json": HttpJsonSource, "rss": RssSource, "rule": RuleStep, "ai": AiStep,
                                        "webhook": WebhookOutput, "mcp": McpPlugin}


def make(plugin_id: str, template_id: str, version: int, defn: Definition, spec: Any) -> CustomPlugin:
    return TYPES[template_id](plugin_id, template_id, version, defn, spec)


def build(row: dict) -> CustomPlugin | None:
    """From a custom_plugins row. None when the stored definition is no longer valid."""
    if row["template"] not in TYPES:
        return None
    issues, defn, spec = validate(row["template"], row["definition"])
    return None if issues else make(row["id"], row["template"], row["version"], defn, spec)
