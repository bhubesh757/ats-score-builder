"""Built-in sources that wrap the existing classes: company boards, Adzuna, alert emails, pasted links, samples."""
from __future__ import annotations

import re
from datetime import datetime

from ...models import AdzunaSettings, RawJob
from ...paste import PasteError, fetch_pasted
from ...sources.adzuna import AdzunaSource
from ...sources.ashby import AshbySource
from ...sources.gmail_alerts import PROVIDERS, GmailAlertsSource, default_query
from ...sources.greenhouse import GreenhouseSource
from ...sources.lever import LeverSource
from ...sources.samples import SampleSource
from ..base import MAX_DESCRIPTION, Manifest, Plugin, PluginContext, PluginError, SecretSpec

SLUG = re.compile(r"^[A-Za-z0-9_.-]+$")
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


def schema(**properties) -> dict:
    required = [k for k, p in properties.items() if p.pop("required_", False)]
    return {"type": "object", "properties": properties, **({"required": required} if required else {})}


def text(title: str, default: str = "", **kw) -> dict:
    return {"type": "string", "title": title, "default": default, **kw}


def integer(title: str, default: int, lo: int, hi: int, **kw) -> dict:
    return {"type": "integer", "title": title, "default": default, "minimum": lo, "maximum": hi, **kw}


def boolean(title: str, default: bool = False, **kw) -> dict:
    return {"type": "boolean", "title": title, "default": default, **kw}


def strings(title: str, default: list[str] | None = None, max_items: int = 200, **kw) -> dict:
    return {"type": "array", "title": title, "items": {"type": "string"}, "default": default or [],
            "maxItems": max_items, **kw}


def tidy(jobs: list[RawJob]) -> list[RawJob]:
    """Drops items without a link or title and caps very long descriptions."""
    out = []
    for j in jobs:
        if not j.url or not str(j.title).strip():
            continue
        j.description = (j.description or "")[:MAX_DESCRIPTION]
        out.append(j)
    return out


class Source(Plugin):
    def __init__(self, id: str, name: str, description: str, config: dict, network: list[str], *,
                 attribution: str = "", secrets: list[SecretSpec] | None = None, env: dict[str, str] | None = None,
                 experimental: bool = False):
        self.manifest = Manifest(id=id, name=name, kind="source", description=description, configSchema=config,
                                 network=network, attribution=attribution, secrets=secrets or [],
                                 experimental=experimental)
        self.env = env or {}


class BoardSource(Source):
    """A list of company boards, read one by one. Slugs end up in URLs, so they are checked."""

    slug = SLUG

    def check(self, config: dict) -> tuple[str, str] | None:
        for s in config.get("companies", []):
            if not self.slug.match(s) or not s.strip("."):
                return "companies", f"invalid board name {s!r}"
        return None


def companies(title: str = "Companies", hint: str = "The company's name in its job board link") -> dict:
    return strings(title, max_items=50, description=hint)


class ClassicBoard(BoardSource):
    def __init__(self, id: str, name: str, cls, host: str):
        super().__init__(id, name, f"Jobs from company boards on {name}.", schema(companies=companies()), [host])
        self.cls = cls

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        return tidy(await self.cls(config["companies"], ctx.source).fetch(since))


class Adzuna(Source):
    def __init__(self):
        super().__init__(
            "adzuna", "Adzuna", "Jobs from the Adzuna API.",
            schema(country=text("Country code", "in", pattern="^[a-z]{2}$"),
                   what=text("Search", "python developer", maxLength=200), where=text("Where", "India", maxLength=100),
                   maxDaysOld=integer("Newest days", 3, 1, 60), pages=integer("Pages", 1, 1, 5)),
            ["api.adzuna.com"], attribution="Jobs by Adzuna",
            secrets=[SecretSpec(name="appId", label="App ID"), SecretSpec(name="appKey", label="App key")],
            env={"appId": "ADZUNA_APP_ID", "appKey": "ADZUNA_APP_KEY"})

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        ctx.source.secrets = {env: ctx.secrets[n] for n, env in self.env.items() if n in ctx.secrets}
        return tidy(await AdzunaSource(AdzunaSettings(**config), ctx.source).fetch(since))


class EmailAlerts(Source):
    def __init__(self):
        providers = list(PROVIDERS)
        super().__init__(
            "email_alerts", "Email job alerts",
            "Job alert emails (LinkedIn, Naukri, Indeed, Foundit) read from Gmail with a read-only token. "
            "Indeed and Foundit parsing is not yet verified on a real email.",
            schema(providers={"type": "array", "title": "Providers",
                              "items": {"type": "string", "enum": providers}, "default": providers},
                   query=text("Gmail search", "", maxLength=500, description="Empty: built from the providers"),
                   maxMessages=integer("Most emails per run", 30, 1, 100)),
            ["gmail.googleapis.com", "oauth2.googleapis.com"],
            secrets=[SecretSpec(name=n, label=label, required=False) for n, label in (
                ("accessToken", "Access token"), ("clientId", "OAuth client ID"),
                ("clientSecret", "OAuth client secret"), ("refreshToken", "Refresh token"))],
            env={"accessToken": "GMAIL_ACCESS_TOKEN"})

    async def _token(self, ctx: PluginContext) -> str:
        s = ctx.secrets
        refresh = [s.get(n) for n in ("clientId", "clientSecret", "refreshToken")]
        if all(refresh):  # access tokens last about an hour, so scheduled runs need the refresh token
            res = await ctx.source.send("POST", GOOGLE_TOKEN, data={
                "client_id": refresh[0], "client_secret": refresh[1], "refresh_token": refresh[2],
                "grant_type": "refresh_token"}, secret_payload=True)
            try:
                return str(res.json()["access_token"])
            except (ValueError, KeyError, TypeError):
                raise PluginError("auth", "Google did not return an access token") from None
        if s.get("accessToken"):
            return s["accessToken"]
        raise PluginError("auth", "set a Gmail access token, or client ID, client secret and refresh token")

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        providers = config["providers"] or list(PROVIDERS)
        ctx.source.secrets = {"GMAIL_ACCESS_TOKEN": await self._token(ctx)}
        source = GmailAlertsSource(config["query"] or default_query(providers), ctx.source, config["maxMessages"],
                                   providers)
        return tidy(await source.fetch(since))


class PasteLinks(Source):
    def __init__(self):
        super().__init__(
            "paste_links", "Pasted links", "Jobs you add by link. LinkedIn and Naukri pages are never opened: "
            "paste the job description with those links.",
            schema(links={"type": "array", "title": "Links", "maxItems": 50, "default": [], "items": {
                "type": "object", "required": ["url"], "properties": {
                    "url": {"type": "string", "title": "Link"},
                    "text": {"type": "string", "title": "Job description"}}}}),
            ["*"])

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        ctx.source.allowed_hosts = None  # any public host
        out = []
        for i, link in enumerate(config["links"], 1):
            try:
                out.append(await fetch_pasted(link["url"], link.get("text", ""), ctx.source))
            except PasteError as e:
                ctx.warn(f"link {i}: {e}")
        return tidy(out)


class Samples(Source):
    def __init__(self):
        super().__init__("samples", "Sample jobs", "Made-up jobs for trying things out.", schema(), [])

    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]:
        return await SampleSource(now=ctx.now).fetch(since)


CLASSIC = [
    Samples(),
    ClassicBoard("greenhouse", "Greenhouse", GreenhouseSource, "boards-api.greenhouse.io"),
    ClassicBoard("lever", "Lever", LeverSource, "api.lever.co"),
    ClassicBoard("ashby", "Ashby", AshbySource, "api.ashbyhq.com"),
    Adzuna(),
    EmailAlerts(),
    PasteLinks(),
]
