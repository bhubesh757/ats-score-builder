"""User-written regular expressions: length limits plus a timeout enforced by killing the child process."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

from ..base import PluginError
from ..schema import Matcher, TooSlow

WORKER = str(Path(__file__).with_name("regex_worker.py"))
MAX_PATTERN, MAX_INPUT, TIMEOUT = 200, 5000, 2.0


def search_all(pattern: str, texts: list[str], timeout: float = TIMEOUT) -> list[bool]:
    """Whether the pattern is found in each text. Raises PluginError."""
    if len(pattern) > MAX_PATTERN:
        raise PluginError("config", f"a pattern is longer than {MAX_PATTERN} characters")
    try:
        re.compile(pattern)
    except re.error:
        raise PluginError("config", "a pattern is not a valid regular expression") from None
    payload = json.dumps({"pattern": pattern, "texts": [t[:MAX_INPUT] for t in texts]})
    try:
        out = subprocess.run([sys.executable, "-I", WORKER], input=payload, capture_output=True, text=True,
                             timeout=timeout, check=True)
        return json.loads(out.stdout)
    except subprocess.TimeoutExpired:
        raise PluginError("timeout", "pattern too slow") from None
    except (subprocess.CalledProcessError, ValueError, OSError):
        raise PluginError("error", "the pattern could not be run") from None


def budgeted_match(budget: float = TIMEOUT) -> Matcher:
    """A matcher for one validation: all of its patterns together get `budget` seconds, then TooSlow."""
    end = time.monotonic() + budget

    def match(pattern: str, value: str) -> bool:
        left = end - time.monotonic()
        if left <= 0:
            raise TooSlow("pattern too slow")
        try:
            return search_all(pattern, [value], left)[0]
        except PluginError as e:
            if e.code == "timeout":
                raise TooSlow("pattern too slow") from None
            return False

    return match
