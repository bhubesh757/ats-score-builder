"""Storage: per-workspace settings (with per-provider API keys encrypted), role pack history and a usage log.

A workspace is identified by a random secret the browser generates and sends in the X-Workspace header. The server
keeps only its SHA-256, so the database alone cannot be used to act as a workspace.

Two implementations with the same async methods:
- PostgresStore: the real one (DATABASE_URL). Tables are created on startup if missing.
- MemoryStore: in-process, for tests and for running without a database.

The usage log never holds resume text, JD text or keys: only endpoint, model, provider, status, latency, error kind.
"""
import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from cryptography.fernet import Fernet, InvalidToken

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id          TEXT PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS settings (
    workspace_id  TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    model         TEXT,
    target        INTEGER,
    api_key_enc   TEXT,
    key_hint      TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS role_packs (
    id            UUID PRIMARY KEY,
    workspace_id  TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    company       TEXT NOT NULL DEFAULT '',
    role_title    TEXT NOT NULL DEFAULT '',
    score_before  INTEGER,
    score_after   INTEGER,
    data          JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS role_packs_ws_created ON role_packs (workspace_id, created_at DESC);
CREATE TABLE IF NOT EXISTS usage_log (
    id            BIGSERIAL PRIMARY KEY,
    ts            TIMESTAMPTZ NOT NULL DEFAULT now(),
    workspace_id  TEXT,
    endpoint      TEXT NOT NULL,
    provider      TEXT,
    model         TEXT,
    status        INTEGER NOT NULL,
    latency_ms    INTEGER NOT NULL,
    error_kind    TEXT
);
CREATE INDEX IF NOT EXISTS usage_log_ts ON usage_log (ts DESC);
-- v0.3 (additive): the chosen provider and one encrypted key per provider. api_keys_enc is a JSON object
-- {providerId: Fernet token}; key_hints is {providerId: "…abcd"}. The legacy api_key_enc/key_hint columns keep
-- mirroring the OpenRouter key so an older build still finds it.
ALTER TABLE settings ADD COLUMN IF NOT EXISTS provider TEXT;
ALTER TABLE settings ADD COLUMN IF NOT EXISTS api_keys_enc TEXT;
ALTER TABLE settings ADD COLUMN IF NOT EXISTS key_hints TEXT;
"""

LEGACY_KEY_PROVIDER = "openrouter"  # what the single legacy api_key_enc column always held

HISTORY_LIMIT = 200


def workspace_id(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class KeyBox:
    """Encrypts stored API keys with SETTINGS_SECRET (a Fernet key). No secret: keys cannot be saved."""

    def __init__(self, secret: str):
        self.f = Fernet(secret.encode()) if secret else None

    @property
    def enabled(self) -> bool:
        return self.f is not None

    def seal(self, key: str) -> str:
        assert self.f is not None
        return self.f.encrypt(key.encode()).decode()

    def open(self, token: str | None) -> str | None:
        if not token or self.f is None:
            return None
        try:
            return self.f.decrypt(token.encode()).decode()
        except InvalidToken:
            return None


def hint(key: str) -> str:
    return f"…{key[-4:]}" if len(key) >= 8 else "…"


class Store(Protocol):
    kind: str

    async def get_settings(self, ws: str) -> dict[str, Any]:
        """{"provider", "model", "target", "hints": {providerId: hint}} (hints only for saved keys; never keys)."""
        ...
    async def put_settings(self, ws: str, *, provider: str | None, model: str | None, target: int | None,
                           keys: dict[str, tuple[str, str] | None]) -> None:
        """keys: providerId -> (encrypted key, hint) to set, or None to delete. Absent providers are kept."""
        ...
    async def get_key_enc(self, ws: str, provider: str = LEGACY_KEY_PROVIDER) -> str | None: ...
    async def add_pack(self, ws: str, *, company: str, role_title: str, score_before: int | None,
                       score_after: int | None, data: dict) -> dict[str, Any]: ...
    async def update_pack(self, ws: str, pack_id: str, *, company: str, role_title: str, score_before: int | None,
                          score_after: int | None, data: dict) -> bool: ...
    async def list_packs(self, ws: str) -> list[dict[str, Any]]: ...
    async def get_pack(self, ws: str, pack_id: str) -> dict[str, Any] | None: ...
    async def delete_pack(self, ws: str, pack_id: str) -> bool: ...
    async def log_usage(self, *, ws: str | None, endpoint: str, provider: str | None, model: str | None,
                        status: int, latency_ms: int, error_kind: str | None) -> None: ...
    async def usage_summary(self, ws: str) -> dict[str, Any]: ...
    async def close(self) -> None: ...


def _loads(v: Any) -> dict[str, str]:
    if isinstance(v, dict):
        return dict(v)
    try:
        d = json.loads(v) if v else {}
    except ValueError:
        return {}
    return {str(k): str(x) for k, x in d.items() if x} if isinstance(d, dict) else {}


def _key_maps(keys_enc: Any, hints: Any, legacy_enc: str | None, legacy_hint: str | None) -> tuple[dict, dict]:
    """The per-provider maps, with the legacy single key read as the OpenRouter key when the map has none."""
    k, h = _loads(keys_enc), _loads(hints)
    if LEGACY_KEY_PROVIDER not in k and legacy_enc:
        k[LEGACY_KEY_PROVIDER] = legacy_enc
        h[LEGACY_KEY_PROVIDER] = legacy_hint or "…"
    return k, {p: h.get(p) or "…" for p in k}


def _apply(k: dict, h: dict, updates: dict[str, tuple[str, str] | None]) -> tuple[dict, dict]:
    k, h = dict(k), dict(h)
    for pid, val in updates.items():
        if val is None:
            k.pop(pid, None)
            h.pop(pid, None)
        else:
            k[pid], h[pid] = val
    return k, h


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row[k] for k in ("id", "createdAt", "company", "roleTitle", "scoreBefore", "scoreAfter")}


def _valid_uuid(s: str) -> bool:
    try:
        uuid.UUID(s)
        return True
    except ValueError:
        return False


def _pick_key(provider: str | None, model: str | None, keys: dict) -> tuple[str, str | None, str] | None:
    """(provider id, model or None, encrypted key) for Job Radar: the workspace's chosen provider if it has a key,
    else Gemini, else any saved key. The model is kept only when it belongs to the provider picked."""
    for pid in (provider, "gemini", *keys):
        if pid and keys.get(pid):
            return pid, (model if pid == provider else None), keys[pid]
    return None


class MemoryStore:
    kind = "memory"

    def __init__(self):
        self.settings: dict[str, dict[str, Any]] = {}
        self.packs: dict[str, list[dict[str, Any]]] = {}
        self.usage: list[dict[str, Any]] = []

    def _maps(self, ws) -> tuple[dict, dict]:
        s = self.settings.get(ws, {})
        return _key_maps(s.get("api_keys_enc"), s.get("key_hints"), s.get("api_key_enc"), s.get("key_hint"))

    async def get_settings(self, ws):
        s = self.settings.get(ws, {})
        return {"provider": s.get("provider"), "model": s.get("model"), "target": s.get("target"),
                "hints": self._maps(ws)[1]}

    async def latest_keys(self):
        out = []
        for ws in reversed(list(self.settings)):  # insertion order ~ most recently created last
            s = self.settings[ws]
            found = _pick_key(s.get("provider"), s.get("model"), self._maps(ws)[0])
            if found:
                out.append(found)
        return out

    async def put_settings(self, ws, *, provider, model, target, keys):
        k, h = _apply(*self._maps(ws), keys)
        s = self.settings.setdefault(ws, {})
        if provider is not None:
            s["provider"] = provider
        if model is not None:
            s["model"] = model
        if target is not None:
            s["target"] = target
        if keys:
            s["api_keys_enc"], s["key_hints"] = json.dumps(k), json.dumps(h)
            s["api_key_enc"], s["key_hint"] = k.get(LEGACY_KEY_PROVIDER), h.get(LEGACY_KEY_PROVIDER)

    async def get_key_enc(self, ws, provider=LEGACY_KEY_PROVIDER):
        return self._maps(ws)[0].get(provider)

    async def add_pack(self, ws, *, company, role_title, score_before, score_after, data):
        row = {"id": str(uuid.uuid4()), "createdAt": datetime.now(UTC).isoformat(), "company": company,
               "roleTitle": role_title, "scoreBefore": score_before, "scoreAfter": score_after, "data": data}
        self.packs.setdefault(ws, []).insert(0, row)
        return _summary(row)

    async def update_pack(self, ws, pack_id, *, company, role_title, score_before, score_after, data):
        row = next((r for r in self.packs.get(ws, []) if r["id"] == pack_id), None)
        if row is None:
            return False
        row.update(company=company, roleTitle=role_title, scoreBefore=score_before, scoreAfter=score_after, data=data)
        return True

    async def list_packs(self, ws):
        return [_summary(r) for r in self.packs.get(ws, [])[:HISTORY_LIMIT]]

    async def get_pack(self, ws, pack_id):
        return next((r for r in self.packs.get(ws, []) if r["id"] == pack_id), None)

    async def delete_pack(self, ws, pack_id):
        before = len(self.packs.get(ws, []))
        self.packs[ws] = [r for r in self.packs.get(ws, []) if r["id"] != pack_id]
        return len(self.packs[ws]) < before

    async def log_usage(self, **row):
        self.usage.append(row)

    async def usage_summary(self, ws):
        rows = [r for r in self.usage if r["ws"] == ws]
        return {"requests": len(rows), "errors": sum(1 for r in rows if r["status"] >= 400),
                "avgLatencyMs": int(sum(r["latency_ms"] for r in rows) / len(rows)) if rows else 0}

    async def close(self):
        return None


class PostgresStore:
    kind = "postgres"

    def __init__(self, pool):
        self.pool = pool

    @classmethod
    async def connect(cls, url: str) -> "PostgresStore":
        from psycopg_pool import AsyncConnectionPool

        pool = AsyncConnectionPool(url, min_size=1, max_size=5, open=False, kwargs={"autocommit": True})
        await pool.open(wait=True, timeout=30)
        async with pool.connection() as c:
            await c.execute(SCHEMA)
        return cls(pool)

    async def _ensure_ws(self, c, ws: str) -> None:
        await c.execute("INSERT INTO workspaces (id) VALUES (%s) ON CONFLICT DO NOTHING", (ws,))

    _SELECT = ("SELECT provider, model, target, api_keys_enc, key_hints, api_key_enc, key_hint "
               "FROM settings WHERE workspace_id=%s")

    async def get_settings(self, ws):
        async with self.pool.connection() as c:
            r = await (await c.execute(self._SELECT, (ws,))).fetchone()
        if not r:
            return {"provider": None, "model": None, "target": None, "hints": {}}
        return {"provider": r[0], "model": r[1], "target": r[2], "hints": _key_maps(r[3], r[4], r[5], r[6])[1]}

    async def put_settings(self, ws, *, provider, model, target, keys):
        async with self.pool.connection() as c, c.transaction():
            await self._ensure_ws(c, ws)
            r = await (await c.execute(self._SELECT + " FOR UPDATE", (ws,))).fetchone()
            k, h = _apply(*(_key_maps(r[3], r[4], r[5], r[6]) if r else ({}, {})), keys)
            set_keys = bool(keys)
            await c.execute(
                """INSERT INTO settings (workspace_id, provider, model, target, api_keys_enc, key_hints, api_key_enc, key_hint)
                   VALUES (%(ws)s, %(provider)s, %(model)s, %(target)s, %(keys)s, %(hints)s, %(enc)s, %(hint)s)
                   ON CONFLICT (workspace_id) DO UPDATE SET
                     provider = COALESCE(%(provider)s, settings.provider),
                     model = COALESCE(%(model)s, settings.model),
                     target = COALESCE(%(target)s, settings.target),
                     api_keys_enc = CASE WHEN %(set_keys)s THEN %(keys)s ELSE settings.api_keys_enc END,
                     key_hints = CASE WHEN %(set_keys)s THEN %(hints)s ELSE settings.key_hints END,
                     api_key_enc = CASE WHEN %(set_keys)s THEN %(enc)s ELSE settings.api_key_enc END,
                     key_hint = CASE WHEN %(set_keys)s THEN %(hint)s ELSE settings.key_hint END,
                     updated_at = now()""",
                {"ws": ws, "provider": provider, "model": model, "target": target, "set_keys": set_keys,
                 "keys": json.dumps(k), "hints": json.dumps(h),
                 "enc": k.get(LEGACY_KEY_PROVIDER), "hint": h.get(LEGACY_KEY_PROVIDER)},
            )

    async def latest_keys(self):
        """Saved keys for Job Radar, most recently updated workspace first (see _pick_key)."""
        async with self.pool.connection() as c:
            rows = await (await c.execute(
                "SELECT provider, model, api_keys_enc, key_hints, api_key_enc, key_hint FROM settings "
                "ORDER BY updated_at DESC LIMIT 20")).fetchall()
        out = []
        for r in rows:
            found = _pick_key(r[0], r[1], _key_maps(r[2], r[3], r[4], r[5])[0])
            if found:
                out.append(found)
        return out

    async def get_key_enc(self, ws, provider=LEGACY_KEY_PROVIDER):
        async with self.pool.connection() as c:
            r = await (await c.execute(self._SELECT, (ws,))).fetchone()
        return _key_maps(r[3], r[4], r[5], r[6])[0].get(provider) if r else None

    async def add_pack(self, ws, *, company, role_title, score_before, score_after, data):
        pid = uuid.uuid4()
        async with self.pool.connection() as c:
            await self._ensure_ws(c, ws)
            cur = await c.execute(
                """INSERT INTO role_packs (id, workspace_id, company, role_title, score_before, score_after, data)
                   VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb) RETURNING created_at""",
                (pid, ws, company, role_title, score_before, score_after, json.dumps(data)),
            )
            created = (await cur.fetchone())[0]
        return {"id": str(pid), "createdAt": created.isoformat(), "company": company, "roleTitle": role_title,
                "scoreBefore": score_before, "scoreAfter": score_after}

    async def update_pack(self, ws, pack_id, *, company, role_title, score_before, score_after, data):
        if not _valid_uuid(pack_id):
            return False
        async with self.pool.connection() as c:
            cur = await c.execute(
                """UPDATE role_packs SET company=%s, role_title=%s, score_before=%s, score_after=%s, data=%s::jsonb
                   WHERE workspace_id=%s AND id=%s""",
                (company, role_title, score_before, score_after, json.dumps(data), ws, pack_id))
            return cur.rowcount > 0

    async def list_packs(self, ws):
        async with self.pool.connection() as c:
            cur = await c.execute(
                """SELECT id, created_at, company, role_title, score_before, score_after FROM role_packs
                   WHERE workspace_id=%s ORDER BY created_at DESC LIMIT %s""", (ws, HISTORY_LIMIT))
            rows = await cur.fetchall()
        return [{"id": str(r[0]), "createdAt": r[1].isoformat(), "company": r[2], "roleTitle": r[3],
                 "scoreBefore": r[4], "scoreAfter": r[5]} for r in rows]

    async def get_pack(self, ws, pack_id):
        if not _valid_uuid(pack_id):
            return None
        async with self.pool.connection() as c:
            cur = await c.execute(
                """SELECT id, created_at, company, role_title, score_before, score_after, data FROM role_packs
                   WHERE workspace_id=%s AND id=%s""", (ws, pack_id))
            r = await cur.fetchone()
        if not r:
            return None
        return {"id": str(r[0]), "createdAt": r[1].isoformat(), "company": r[2], "roleTitle": r[3],
                "scoreBefore": r[4], "scoreAfter": r[5], "data": r[6]}

    async def delete_pack(self, ws, pack_id):
        if not _valid_uuid(pack_id):
            return False
        async with self.pool.connection() as c:
            cur = await c.execute("DELETE FROM role_packs WHERE workspace_id=%s AND id=%s", (ws, pack_id))
            return cur.rowcount > 0

    async def log_usage(self, *, ws, endpoint, provider, model, status, latency_ms, error_kind):
        async with self.pool.connection() as c:
            await c.execute(
                """INSERT INTO usage_log (workspace_id, endpoint, provider, model, status, latency_ms, error_kind)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""", (ws, endpoint, provider, model, status, latency_ms, error_kind))

    async def usage_summary(self, ws):
        async with self.pool.connection() as c:
            cur = await c.execute(
                """SELECT count(*), count(*) FILTER (WHERE status >= 400), COALESCE(avg(latency_ms), 0)
                   FROM usage_log WHERE workspace_id=%s""", (ws,))
            r = await cur.fetchone()
        return {"requests": r[0], "errors": r[1], "avgLatencyMs": int(r[2])}

    async def close(self):
        await self.pool.close()
