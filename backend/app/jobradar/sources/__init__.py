"""Job sources. Each one is a class with a `name` and an async `fetch(since)` returning RawJob items.

Add a platform by adding one file with one class that implements `fetch`, then list it in `build_sources`.
"""
from .base import Source, SourceContext, SourceError, build_sources

__all__ = ["Source", "SourceContext", "SourceError", "build_sources"]
