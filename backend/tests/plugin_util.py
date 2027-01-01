"""Shared helpers for plugin tests: recorded responses and a plugin context over a mock transport."""
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.jobradar.plugins.base import PluginContext
from app.jobradar.sources.base import SourceContext

FIXTURES = Path(__file__).parent / "fixtures" / "plugins"
NOW = datetime(2026, 12, 31, 6, 30, tzinfo=UTC)


def fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text())


async def no_sleep(_):
    return None


def context(handler, *, secrets=None, warnings=None, network=None, cache=None, agent=None, **kw) -> PluginContext:
    warn = warnings.append if warnings is not None else (lambda _m: None)
    src = SourceContext(transport=httpx.MockTransport(handler), sleep=no_sleep, warn=warn, allowed_hosts=network,
                        cache=cache)
    return PluginContext(source=src, http=src.client(), secrets=secrets or {}, agent=agent, log=lambda *_: None,
                         warn=warn, now=NOW, instance_id="t1", **kw)
