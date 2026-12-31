"""Storage: per-workspace settings (with the OpenRouter key encrypted), role pack history and a usage log.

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
"""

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

    async def get_settings(self, ws: str) -> dict[str, Any]: ...
    async def put_settings(self, ws: str, *, model: str | None, target: int | None,
                           api_key_enc: str | None, key_hint: str | None, set_key: bool) -> None: ...
    async def get_key_enc(self, ws: str) -> str | None: ...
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


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row[k] for k in ("id", "createdAt", "company", "roleTitle", "scoreBefore", "scoreAfter")}


def _valid_uuid(s: str) -> bool:
    try:
        uuid.UUID(s)
        return True
    except ValueError:
        return False


class MemoryStore:
    kind = "memory"

    def __init__(self):
        self.settings: dict[str, dict[str, Any]] = {}
        self.packs: dict[str, list[dict[str, Any]]] = {}
        self.usage: list[dict[str, Any]] = []

    async def get_settings(self, ws):
        s = self.settings.get(ws, {})
        return {"model": s.get("model"), "target": s.get("target"), "hasKey": bool(s.get("api_key_enc")),
                "keyHint": s.get("key_hint") if s.get("api_key_enc") else None}

    async def put_settings(self, ws, *, model, target, api_key_enc, key_hint, set_key):
        s = self.settings.setdefault(ws, {})
        if model is not None:
            s["model"] = model
        if target is not None:
            s["target"] = target
        if set_key:
            s["api_key_enc"], s["key_hint"] = api_key_enc, key_hint

    async def get_key_enc(self, ws):
        return self.settings.get(ws, {}).get("api_key_enc")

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

    async def get_settings(self, ws):
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT model, target, api_key_enc, key_hint FROM settings WHERE workspace_id=%s", (ws,))
            r = await cur.fetchone()
        if not r:
            return {"model": None, "target": None, "hasKey": False, "keyHint": None}
        return {"model": r[0], "target": r[1], "hasKey": bool(r[2]), "keyHint": r[3] if r[2] else None}

    async def put_settings(self, ws, *, model, target, api_key_enc, key_hint, set_key):
        async with self.pool.connection() as c:
            await self._ensure_ws(c, ws)
            await c.execute(
                """INSERT INTO settings (workspace_id, model, target, api_key_enc, key_hint)
                   VALUES (%(ws)s, %(model)s, %(target)s, %(enc)s, %(hint)s)
                   ON CONFLICT (workspace_id) DO UPDATE SET
                     model = COALESCE(%(model)s, settings.model),
                     target = COALESCE(%(target)s, settings.target),
                     api_key_enc = CASE WHEN %(set_key)s THEN %(enc)s ELSE settings.api_key_enc END,
                     key_hint = CASE WHEN %(set_key)s THEN %(hint)s ELSE settings.key_hint END,
                     updated_at = now()""",
                {"ws": ws, "model": model, "target": target, "enc": api_key_enc, "hint": key_hint, "set_key": set_key},
            )

    async def get_key_enc(self, ws):
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT api_key_enc FROM settings WHERE workspace_id=%s", (ws,))
            r = await cur.fetchone()
        return r[0] if r else None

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
