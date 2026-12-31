"""{{ns.name}} substitution: one pass, no expressions (FLOW-SPEC 4.1). JSON is built from values, never by joining."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z]+(?:\.[A-Za-z0-9_@$:\[\]*-]+)*)\s*\}\}")
EXACT_SECRET = re.compile(r"^\{\{\s*secrets\.([A-Za-z][A-Za-z0-9_]*)\s*\}\}$")


class TemplateError(ValueError):
    pass


def names(node: Any) -> list[str]:
    """Every placeholder in a string or JSON value. Raises on a "{{" that is not a plain placeholder."""
    if isinstance(node, str):
        if "{{" in PLACEHOLDER.sub("", node):
            raise TemplateError("unknown placeholder: only {{name}} or {{ns.name}} is allowed")
        return PLACEHOLDER.findall(node)
    if isinstance(node, dict):
        return [n for v in node.values() for n in names(v)]
    if isinstance(node, list):
        return [n for v in node for n in names(v)]
    return []


def secret_names(node: Any) -> list[str]:
    return [n.split(".", 1)[1] for n in names(node) if n.startswith("secrets.")]


def _lookup(name: str, values: dict) -> Any:
    if name in values:
        return values[name]
    ns, _, key = name.partition(".")
    group = values.get(ns)
    return group.get(key, "") if isinstance(group, dict) else ""


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return ", ".join(_text(x) for x in v)
    return str(v)


def render(s: str, values: dict) -> str:
    return PLACEHOLDER.sub(lambda m: _text(_lookup(m.group(1), values)), s)


def render_json(node: Any, values: dict) -> Any:
    if isinstance(node, dict):
        return {k: render_json(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [render_json(v, values) for v in node]
    if isinstance(node, str):
        m = PLACEHOLDER.fullmatch(node)
        if m:  # a whole-string placeholder keeps the value's type
            return _lookup(m.group(1), values)
        return render(node, values)
    return node


def split_url(url: str) -> tuple[str, str]:
    """(scheme://host:port, the rest)."""
    m = re.match(r"^([^/?#]*//[^/?#]*)(.*)$", url, re.S)
    return (m.group(1), m.group(2)) if m else (url, "")


def render_url(url: str, values: dict) -> str:
    """Values are percent-encoded; none may reach the scheme, host or port (a URL that is one secret is the exception)."""
    exact = EXACT_SECRET.match(url)
    if exact:
        return _text(_lookup("secrets." + exact.group(1), values))
    head, rest = split_url(url)
    if "{{" in head:
        raise TemplateError("placeholders are not allowed in the scheme, host or port")
    return head + PLACEHOLDER.sub(lambda m: quote(_text(_lookup(m.group(1), values)), safe=""), rest)


def render_headers(headers: dict[str, str], values: dict) -> dict[str, str]:
    out = {}
    for name, value in headers.items():
        text = render(value, values)
        if "\r" in text or "\n" in text:
            raise TemplateError(f"header {name} must be one line")
        out[name] = text
    return out
