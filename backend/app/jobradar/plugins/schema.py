"""The configSchema subset that the Flow page can draw as a form (FLOW-SPEC 1.3)."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

TYPES = ("string", "integer", "number", "boolean", "array")
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
KEYWORDS = {"type", "title", "description", "default", "enum", "minimum", "maximum", "minLength", "maxLength",
            "pattern", "format", "maxItems", "items"}
MAX_STRING = 5000
MAX_PATTERN = 200

Matcher = Callable[[str, str], bool]


class TooSlow(Exception):
    """A matcher ran out of time. Validation stops at once and names the setting it was checking."""

    field = "config"


def _search(pattern: str, value: str) -> bool:
    return re.search(pattern, value) is not None


def schema_issues(schema: Any, at: str = "configSchema") -> list[tuple[str, str]]:
    """Problems in a user-written configSchema, as (dot path, message)."""
    if not isinstance(schema, dict) or schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
        return [(at, 'must be {"type": "object", "properties": {...}}')]
    out = [(f"{at}.{k}", "is not supported") for k in schema if k not in ("type", "properties", "required")]
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) and r in schema["properties"] for r in required):
        out.append((f"{at}.required", "must list property names"))
    if len(schema["properties"]) > 30:
        out.append((f"{at}.properties", "at most 30 settings"))
    for key, prop in schema["properties"].items():
        out += _prop_issues(f"{at}.properties.{key}", key, prop)
    return out


def _prop_issues(at: str, key: str, p: Any) -> list[tuple[str, str]]:
    if not KEY.match(key):
        return [(at, "the key must start with a letter and use letters, digits or _")]
    if not isinstance(p, dict) or p.get("type") not in TYPES:
        return [(f"{at}.type", f"must be one of {', '.join(TYPES)}")]
    out = [(f"{at}.{k}", "is not supported") for k in p if k not in KEYWORDS]
    for k in ("title", "description"):
        if k in p and not isinstance(p[k], str):
            out.append((f"{at}.{k}", "must be text"))
    for k in ("minimum", "maximum", "minLength", "maxLength", "maxItems"):
        if k in p and (isinstance(p[k], bool) or not isinstance(p[k], (int, float))):
            out.append((f"{at}.{k}", "must be a number"))
    if "enum" in p and (not isinstance(p["enum"], list) or not p["enum"]
                        or not all(isinstance(x, (str, int, float)) for x in p["enum"])):
        out.append((f"{at}.enum", "must be a list of values"))
    if "format" in p and p["format"] not in ("uri", "textarea"):
        out.append((f"{at}.format", "must be uri or textarea"))
    if "pattern" in p:
        pattern = p["pattern"]
        if not isinstance(pattern, str) or len(pattern) > MAX_PATTERN:
            out.append((f"{at}.pattern", f"must be text of at most {MAX_PATTERN} characters"))
        else:
            try:
                re.compile(pattern)
            except re.error:
                out.append((f"{at}.pattern", "is not a valid regular expression"))
    if p["type"] == "array":
        items = p.get("items")
        if not isinstance(items, dict) or items.get("type") not in ("string", "object"):
            out.append((f"{at}.items", "must be a string or object item type"))
        elif "enum" in items and not (isinstance(items["enum"], list) and all(isinstance(x, str) for x in items["enum"])):
            out.append((f"{at}.items.enum", "must be a list of text values"))
        elif items["type"] == "object":
            props = items.get("properties")
            if not isinstance(props, dict) or not all(
                    isinstance(x, dict) and x.get("type") in ("string", "boolean") for x in props.values()):
                out.append((f"{at}.items.properties", "may only hold string and boolean settings"))
    return out


class _Bad(Exception):
    pass


def validate_config(schema: dict, config: Any, match: Matcher = _search) -> tuple[dict, list[tuple[str, str]]]:
    """(known keys that were given, problems as (field, rule)). Unknown keys are dropped."""
    if not isinstance(config, dict):
        return {}, [("config", "must be an object")]
    clean: dict = {}
    errors: list[tuple[str, str]] = []
    for key, prop in schema.get("properties", {}).items():
        if key not in config or config[key] is None:
            if key in schema.get("required", []) and prop.get("default") in (None, "", []):
                errors.append((key, "is required"))
            continue
        try:
            clean[key] = _value(prop, config[key], match)
            if key in schema.get("required", []) and clean[key] in ("", []):
                errors.append((key, "is required"))
        except _Bad as e:
            errors.append((key, str(e)))
        except TooSlow as e:
            e.field = key
            raise
    return clean, errors


def with_defaults(schema: dict, config: dict) -> dict:
    out = {k: (list(p["default"]) if isinstance(p["default"], list) else p["default"])
           for k, p in schema.get("properties", {}).items() if "default" in p}
    out.update(config)
    return out


def _value(p: dict, v: Any, match: Matcher) -> Any:
    kind = p["type"]
    if kind == "boolean":
        if not isinstance(v, bool):
            raise _Bad("must be true or false")
        return v
    if kind in ("integer", "number"):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
            raise _Bad("must be a number")
        if kind == "integer":
            if v != int(v):
                raise _Bad("must be a whole number")
            v = int(v)
        if "minimum" in p and v < p["minimum"]:
            raise _Bad(f"must be at least {p['minimum']:g}")
        if "maximum" in p and v > p["maximum"]:
            raise _Bad(f"must be at most {p['maximum']:g}")
    elif kind == "string":
        if not isinstance(v, str):
            raise _Bad("must be text")
        if len(v) > p.get("maxLength", MAX_STRING):
            raise _Bad(f"must be at most {p.get('maxLength', MAX_STRING)} characters")
        if len(v) < p.get("minLength", 0):
            raise _Bad(f"must be at least {p['minLength']} characters")
        if v and p.get("pattern") and not match(p["pattern"], v[:MAX_STRING]):
            raise _Bad("does not have the expected format")
        if v and p.get("format") == "uri" and not v.startswith(("http://", "https://")):
            raise _Bad("must be an http(s) link")
    else:
        if not isinstance(v, list):
            raise _Bad("must be a list")
        if len(v) > p.get("maxItems", 200):
            raise _Bad(f"may hold at most {p.get('maxItems', 200)} items")
        items = p.get("items", {"type": "string"})
        if items["type"] == "object":
            out = []
            for row in v:
                if not isinstance(row, dict):
                    raise _Bad("must be a list of rows")
                clean, errors = validate_config(
                    {"properties": items.get("properties", {}), "required": items.get("required", [])}, row, match)
                if errors:
                    raise _Bad(f"{errors[0][0]} {errors[0][1]}")
                out.append(clean)
            return out
        if not all(isinstance(x, str) and len(x) <= MAX_STRING for x in v):
            raise _Bad("must be a list of text values")
        v = [x.strip() for x in v if x.strip()]
        if "enum" in items and any(x not in items["enum"] for x in v):
            raise _Bad(f"must be one of {', '.join(items['enum'])}")
        return v
    if v != "" and "enum" in p and v not in p["enum"]:
        raise _Bad(f"must be one of {', '.join(str(x) for x in p['enum'])}")
    return v
