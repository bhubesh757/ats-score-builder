"""The small path language of custom plugins: "data.jobs[*].title|name" (FLOW-SPEC 4.1). No eval."""
from __future__ import annotations

import re
from typing import Any

SEGMENT = re.compile(r"^([A-Za-z0-9_@:$-]*)((?:\[(?:\*|\d{1,6})\])*)$")
SUFFIX = re.compile(r"\[(\*|\d+)\]")
MAX_LENGTH, MAX_SEGMENTS = 200, 10


class PathError(ValueError):
    pass


def parse(path: str) -> list[list[tuple[str, list[str]]]]:
    """Alternatives, each a list of (name, suffixes). Raises PathError."""
    if not isinstance(path, str) or not path.strip():
        raise PathError("the path is empty")
    if len(path) > MAX_LENGTH:
        raise PathError(f"the path is longer than {MAX_LENGTH} characters")
    out = []
    for alt in path.split("|"):
        alt = alt.strip()
        if alt == ".":
            out.append([])
            continue
        parts = alt.split(".")
        if len(parts) > MAX_SEGMENTS:
            raise PathError(f"the path has more than {MAX_SEGMENTS} segments")
        segments = []
        for i, part in enumerate(parts):
            m = SEGMENT.match(part)
            if not m or not part or (i and not m.group(1)):
                raise PathError(f"not a valid path: {path!r}")
            segments.append((m.group(1), SUFFIX.findall(m.group(2))))
        out.append(segments)
    return out


def _walk(segments: list[tuple[str, list[str]]], data: Any) -> list[Any]:
    nodes = [data]
    for name, suffixes in segments:
        if name:
            nodes = [n[name] for n in nodes if isinstance(n, dict) and name in n]
        for s in suffixes:
            if s == "*":
                nodes = [x for n in nodes if isinstance(n, list) for x in n]
            else:
                nodes = [n[int(s)] for n in nodes if isinstance(n, list) and int(s) < len(n)]
    return nodes


def scalar(path: str, data: Any) -> str:
    """The first alternative with a non-empty value; several values join with ", "."""
    for segments in parse(path):
        found = []
        stack = _walk(segments, data)
        while stack:
            v = stack.pop(0)
            if isinstance(v, list):
                stack[:0] = v
            elif isinstance(v, bool):
                found.append("true" if v else "false")
            elif isinstance(v, (str, int, float)) and str(v).strip():
                found.append(str(v).strip())
        if found:
            return ", ".join(found)
    return ""


def items(path: str, data: Any) -> list[Any] | None:
    """The array of items at `path`, or None when nothing there is an array."""
    for segments in parse(path):
        if segments and segments[-1][1][-1:] == ["*"]:
            name, suffixes = segments[-1]
            segments = [*segments[:-1], (name, suffixes[:-1])]
        arrays = [n for n in _walk(segments, data) if isinstance(n, list)]
        if arrays:
            return [x for a in arrays for x in a]
    return None
