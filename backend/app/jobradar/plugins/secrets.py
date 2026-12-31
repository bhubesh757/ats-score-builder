"""Plugin secrets: encrypted with the app's KeyBox, write-only in the API, removed from anything that is logged."""
from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import quote, quote_plus

from ...store import KeyBox
from ..store import Store

NEEDS_SECRET = "Set SETTINGS_SECRET on the server to save secrets"
URL_QUERY = re.compile(r"(https?://[^\s?#\"']+)\?[^\s\"']*")


def mask(text: str, values: Iterable[str]) -> str:
    """Replaces every secret value (also URL-encoded) with ***."""
    forms = {f for v in values if v and len(v) >= 3 for f in (v, quote(v), quote(v, safe=""), quote_plus(v))}
    for f in sorted(forms, key=len, reverse=True):
        text = text.replace(f, "***")
    return text


def redact(text: str, values: Iterable[str]) -> str:
    """mask(), and no query strings in links: the form for logs and error texts."""
    return URL_QUERY.sub(r"\1", mask(text, values))


class SecretsOff(Exception):
    pass


class SecretStore:
    """Built-in secrets live in plugin_secrets; a custom plugin's secrets live on its own row."""

    def __init__(self, store: Store, keybox: KeyBox):
        self.store, self.keybox = store, keybox

    def names(self, plugin_id: str) -> set[str]:
        return set(self.store.secret_tokens(plugin_id))

    def values(self, plugin_id: str) -> dict[str, str]:
        out = {}
        for name, token in self.store.secret_tokens(plugin_id).items():
            value = self.keybox.open(token)
            if value:
                out[name] = value
        return out

    def seal(self, changes: dict[str, str | None]) -> dict[str, str | None]:
        """Encrypts before anything is written, so a refused save changes nothing."""
        if any(v for v in changes.values()) and not self.keybox.enabled:
            raise SecretsOff(NEEDS_SECRET)
        return {n: self.keybox.seal(v) if v else None for n, v in changes.items()}

    def save(self, plugin_id: str, changes: dict[str, str | None], clear: bool = False) -> None:
        """None or "" deletes; names not mentioned are kept unless `clear`."""
        sealed = self.seal(changes)
        tokens = {} if clear else self.store.secret_tokens(plugin_id)
        for name, token in sealed.items():
            if token:
                tokens[name] = token
            else:
                tokens.pop(name, None)
        self.store.set_secret_tokens(plugin_id, tokens)
