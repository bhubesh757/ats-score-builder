"""Flow plugins: job sources, steps and outputs."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..store import Store
    from .base import Plugin


def builtins() -> dict[str, Plugin]:
    from .builtin.more_sources import PUBLIC
    from .builtin.outputs import OUTPUTS
    from .builtin.sources import CLASSIC
    from .builtin.steps import STEPS

    return {p.manifest.id: p for p in [*CLASSIC, *PUBLIC, *STEPS, *OUTPUTS]}


def registry(store: Store | None = None) -> dict[str, Plugin]:
    """Built-in plugins first, then the user's own."""
    out = builtins()
    if store is not None:
        from .custom import build

        for row in store.list_custom_plugins():
            plugin = build(row)
            if plugin is not None:
                out[plugin.manifest.id] = plugin
    return out
