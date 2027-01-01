"""A source or step that calls one tool on a streamable HTTP MCP server, protocol 2025-06-18 (FLOW-SPEC 4.7).

No OAuth, sampling, resumption or stdio. Tool output is untrusted data: it is mapped or kept as text, nothing more.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from ...models import Candidate
from .. import pathlang, template
from ..base import PluginContext, PluginError
from .common import CustomPlugin, add_tag, guard_args, job_values, map_jobs, request_values

PROTOCOL = "2025-06-18"
TIMEOUT = 30.0


def sse_messages(body: bytes) -> list[dict]:
    text = body.decode("utf-8", errors="replace").replace("\r\n", "\n")
    out = []
    for event in text.split("\n\n"):
        data = "\n".join(line[5:].removeprefix(" ") for line in event.split("\n") if line.startswith("data:"))
        try:
            message = json.loads(data) if data else None
        except ValueError:
            continue
        if isinstance(message, dict):
            out.append(message)
    return out


class SseWaiter:
    """Watches an event stream for the answer to request `rid`. Each byte is looked at once."""

    def __init__(self, rid: int):
        self.rid = rid
        self.partial = bytearray()  # the line that has not ended yet
        self.event: list[bytes] = []  # the lines of the event that has not ended yet

    def __call__(self, chunk: bytes) -> bool:
        if b"\n" not in chunk:
            self.partial += chunk
            return False
        lines = (bytes(self.partial) + chunk).split(b"\n")
        self.partial = bytearray(lines.pop())
        found = False
        for line in lines:
            line = line.removesuffix(b"\r")
            if line:
                self.event.append(line)
                continue
            found = found or any(m.get("id") == self.rid for m in sse_messages(b"\n".join(self.event)))
            self.event = []
        return found


class McpSession:
    def __init__(self, ctx: PluginContext, url: str, headers: dict[str, str], guard: dict):
        self.ctx, self.url, self.guard = ctx, url, guard
        self.headers = {**headers, "Accept": "application/json, text/event-stream"}
        self.next_id = 0
        ctx.source.timeout = TIMEOUT

    async def _post(self, message: dict, until=None):
        try:
            return await asyncio.wait_for(self.ctx.source.send(
                "POST", self.url, json=message, headers=self.headers, until=until, **self.guard), TIMEOUT)
        except TimeoutError:
            raise PluginError("timeout", "the MCP server did not answer in time") from None

    async def call(self, method: str, params: dict) -> tuple[dict, Any]:
        self.next_id += 1
        rid = self.next_id
        res = await self._post({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, SseWaiter(rid))
        if "text/event-stream" in res.headers.get("content-type", ""):
            reply = next((m for m in sse_messages(res.content) if m.get("id") == rid), None)
        else:
            try:
                reply = res.json()
            except ValueError:
                reply = None
        if not isinstance(reply, dict) or reply.get("id") != rid:
            raise PluginError("parse", f"the MCP server sent no answer to {method}")
        if reply.get("error"):
            error = reply["error"] if isinstance(reply["error"], dict) else {}
            raise PluginError("server", f"MCP error: {str(error.get('message', 'unknown'))[:200]}")
        if not isinstance(reply.get("result"), dict):
            raise PluginError("parse", f"the MCP server sent no result for {method}")
        return reply["result"], res

    async def open(self, tool: str) -> None:
        _, res = await self.call("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "job-radar", "version": "1.0"}})
        self.headers["MCP-Protocol-Version"] = PROTOCOL
        session = res.headers.get("mcp-session-id", "")
        if session and session.isascii() and session.isprintable():
            self.headers["Mcp-Session-Id"] = session
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        cursor = None
        for _ in range(5):
            result, _res = await self.call("tools/list", {"cursor": cursor} if cursor else {})
            if any(isinstance(t, dict) and t.get("name") == tool for t in result.get("tools") or []):
                return
            cursor = result.get("nextCursor")
            if not cursor:
                break
        raise PluginError("config", f"the server has no tool named {tool}")

    async def tool(self, name: str, arguments: Any) -> Any:
        result, _ = await self.call("tools/call", {"name": name, "arguments": arguments})
        text = "".join(str(c.get("text", "")) for c in result.get("content") or []
                       if isinstance(c, dict) and c.get("type") == "text")
        if result.get("isError"):
            raise PluginError("server", f"the tool reported an error: {text[:200]}")
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        try:
            return json.loads(text)
        except ValueError:
            return text

    async def close(self) -> None:
        if "Mcp-Session-Id" not in self.headers:
            return
        try:
            await self.ctx.http.request("DELETE", self.url, allowed_hosts=self.ctx.source.allowed_hosts,
                                        headers=self.headers, timeout=5, max_bytes=10_000)
        except Exception:  # ending the session is a courtesy
            pass


class McpPlugin(CustomPlugin):
    def _session(self, ctx: PluginContext, config: dict) -> McpSession:
        self.require_secrets(ctx)
        spec = self.spec
        values = {"config": config, "secrets": ctx.secrets}
        return McpSession(ctx, template.render_url(spec.url, values), template.render_headers(spec.headers, values),
                          guard_args(spec.headers, spec.url, spec.arguments))

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list:
        spec = self.spec
        session = self._session(ctx, config)
        try:
            await session.open(spec.tool)
            data = await session.tool(spec.tool, template.render_json(spec.arguments,
                                                                      request_values(config, ctx, since)))
        finally:
            await session.close()
        batch = pathlang.items(spec.items, data)
        if batch is None:
            raise PluginError("parse", "items path matched nothing")
        return map_jobs(batch[:1000], dict(spec.fields), self.manifest.id, config)

    async def apply(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> list[Candidate]:
        spec, step = self.spec, self.spec.step
        alive = [c for c in items if c.decision != "rejected"]
        if not alive:
            return items
        session = self._session(ctx, config)
        called = dropped = 0
        try:
            await session.open(spec.tool)
            for c in alive[: step.maxCalls]:
                values = {**request_values(config, ctx, ctx.now), "job": job_values(c)}
                data = await session.tool(spec.tool, template.render_json(spec.arguments, values))
                called += 1
                value = pathlang.scalar(step.resultPath, data)[:200]
                if not value:
                    continue
                add_tag(c, f"{self.manifest.name}: {value}")
                if value in step.rejectWhen:
                    c.decision, c.reject_reason, dropped = "rejected", f"mcp: {value}", dropped + 1
        finally:
            await session.close()
        ctx.note = f"{called} checked, {dropped} rejected"
        if len(alive) > step.maxCalls:
            ctx.note += f", {len(alive) - step.maxCalls} over the call limit"
        return items
