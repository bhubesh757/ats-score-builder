"""LinkedIn and Naukri job alert emails, read from Gmail with a read-only token.

This never logs in to LinkedIn or Naukri and never opens their pages: the job title, company, location (and for
Naukri the experience band) come from the alert email itself. Email bodies are never logged.

Token: GMAIL_ACCESS_TOKEN, an OAuth access token with only the https://www.googleapis.com/auth/gmail.readonly scope.
"""
from __future__ import annotations

import base64
import email
import email.policy
import re
from collections.abc import Callable
from datetime import datetime
from email.message import Message
from email.utils import parseaddr

from ..models import RawJob
from ..pipeline.normalise import MAX_HTML, _lines, _Text
from .base import SourceContext, SourceError
from .util import parse_time

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

LI_LINK = re.compile(
    r"https?://(?:[a-z]+\.)?linkedin\.com/(?:comm/)?jobs/(?:view/|collections/[^\"']*\bcurrentJobId=)(\d+)"
    r"|jobs%2Fview%2F(\d+)", re.I)
NK_LINK = re.compile(r"https?://(?:www\.)?naukri\.com/job-listings-([a-z0-9-]+?)-(\d{6,})", re.I)
# Support both indeed.com and indeed.co.in, plus vjk= and URL-encoded jk%3D tracking links.
IN_LINK = re.compile(
    r"https?://(?:[a-z]{2}\.)?indeed\.co(?:m|\.in)/(?:rc/clk|viewjob|pagead/clk|jobs)\?[^\"']*\b(?:v?jk)=([0-9a-f]+)"
    r"|(?:v?jk)%3D([0-9a-f]+)", re.I)
FI_LINK = re.compile(r"https?://(?:www\.)?(?:foundit|monsterindia)\.(?:in|com)/job/[a-z0-9-]+-(\d{6,})", re.I)
LINE_TAGS = {"p", "div", "tr", "td", "li", "span", "h0", "h1", "h2", "h3", "h4", "h5", "h6", "h7", "h8", "h9"}
EXP = re.compile(r"(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*Yrs?|(\d{1,2})\+?\s*Yrs?", re.I)


class _Alert(_Text):
    """The page's text in one pass, remembering where each link's own text starts and ends."""

    def __init__(self):
        super().__init__(LINE_TAGS, bullet=" ")
        self.links: list[list] = []  # [href, first part, end part or None while open]
        self._open: list | None = None

    def _close(self):
        if self._open:
            self._open[2], self._open = len(self.parts), None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._close()
            if href := dict(attrs).get("href"):
                self._open = [href, len(self.parts), None]
                self.links.append(self._open)
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "a":
            self._close()


def _links(body_html: str) -> list[tuple[str, str, list[str]]]:
    """(href, link text, lines up to the next link) for every closed link."""
    page = _Alert()
    try:
        page.feed(body_html[:MAX_HTML])
        page.close()
    except (AssertionError, ValueError):  # badly broken markup: keep what was read
        pass

    def lines(start: int, end: int) -> list[str]:
        return _lines("".join(page.parts[start:end])).splitlines()

    closed = [x for x in page.links if x[2] is not None]
    ends = [x[1] for x in closed[1:]] + [len(page.parts)]
    return [(href, " ".join(lines(start, end)), lines(end, nxt))
            for (href, start, end), nxt in zip(closed, ends[:len(closed)], strict=True)]


def _split_company_location(lines: list[str]) -> tuple[str, str]:
    if not lines:
        return "", ""
    first = lines[0]
    for sep in (" · ", " • ", " | ", " - "):
        if sep in first:
            a, b = first.split(sep, 1)
            return a.strip(), b.strip()
    return first.strip(), (lines[1].strip() if len(lines) > 1 else "")


def parse_linkedin_alert(body_html: str, received: datetime | None = None) -> list[RawJob]:
    seen: dict[str, RawJob] = {}
    for href, title, following in _links(body_html):
        lm = LI_LINK.search(href)
        if not lm:
            continue
        job_id = lm.group(1) or lm.group(2)
        if not job_id or not title or title.lower() in ("view job", "apply", "see all jobs") or job_id in seen:
            continue
        after = [ln for ln in following if ln.lower() not in ("easy apply", "actively recruiting")]
        company, location = _split_company_location(after)
        seen[job_id] = RawJob(source="linkedin_alert", url=f"https://www.linkedin.com/jobs/view/{job_id}/", title=title,
                              company=company, location=location, posted_at=received, external_id=job_id)
    return list(seen.values())


def parse_naukri_alert(body_html: str, received: datetime | None = None) -> list[RawJob]:
    seen: dict[str, RawJob] = {}
    for href, title, following in _links(body_html):
        nm = NK_LINK.search(href)
        if not nm:
            continue
        job_id = nm.group(2)
        if not title or title.lower() in ("apply", "view job", "view all jobs") or job_id in seen:
            continue
        after = following
        company = after[0] if after else ""
        exp, location = "", ""
        for ln in after[1:4]:
            if EXP.search(ln) and not exp:
                exp = ln
            elif not location:
                location = ln
        desc = f"Experience: {exp}" if exp else ""
        seen[job_id] = RawJob(source="naukri_alert", url=f"https://www.naukri.com/job-listings-{nm.group(1)}-{job_id}",
                              title=title, company=company, location=location, description=desc,
                              posted_at=received, external_id=job_id)
    return list(seen.values())


def _parse_simple_alert(body_html: str, pattern: re.Pattern, source: str, url_of, received: datetime | None) -> list[RawJob]:
    """Indeed / Foundit: the anchor text is the title, the next line the company, then the location."""
    seen: dict[str, RawJob] = {}
    for href, title, following in _links(body_html):
        found = pattern.search(href)
        if not found:
            continue
        job_id = next((g for g in found.groups() if g), "")
        if not job_id or not title or title.lower() in ("apply", "apply now", "view job", "view all jobs", "see all jobs") \
                or job_id in seen:
            continue
        company, location = _split_company_location(following)
        seen[job_id] = RawJob(source=source, url=url_of(found, job_id), title=title, company=company, location=location,
                              posted_at=received, external_id=job_id)
    return list(seen.values())


def parse_indeed_alert(body_html: str, received: datetime | None = None) -> list[RawJob]:
    return _parse_simple_alert(body_html, IN_LINK, "indeed_alert",
                               lambda _m, jid: f"https://in.indeed.com/viewjob?jk={jid}", received)


def parse_foundit_alert(body_html: str, received: datetime | None = None) -> list[RawJob]:
    return _parse_simple_alert(body_html, FI_LINK, "foundit_alert", lambda m, _jid: m.group(0), received)


PROVIDERS = {
    "linkedin": ("linkedin.com", parse_linkedin_alert,
                 "jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com OR job-alerts@linkedin.com"),
    "naukri": ("naukri.com", parse_naukri_alert, "naukrialerts@naukri.com OR info@naukri.com"),
    "indeed": ("indeed.com", parse_indeed_alert, "indeed.com OR indeed.co.in"),
    "foundit": ("foundit.in", parse_foundit_alert, "foundit.in OR monsterindia.com"),
}


def default_query(providers: list[str]) -> str:
    return f"from:({' OR '.join(PROVIDERS[p][2] for p in providers)})"


def _html_of(msg: Message) -> str:
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True) or b""
            return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    return ""


def sender_provider(msg: Message) -> str | None:
    """The provider whose domain (or a subdomain of it) the From address is on."""
    domain = parseaddr(str(msg.get("From") or ""))[1].lower().rpartition("@")[2]
    return next((p for p, (d, *_) in PROVIDERS.items() if domain == d or domain.endswith("." + d)), None)


def parse_alert_email(raw: bytes, providers: list[str] | None = None,
                      warn: Callable[[str], None] | None = None) -> list[RawJob]:
    """Parse one alert email (RFC 822 bytes). Unknown senders return []."""
    msg = email.message_from_bytes(raw, policy=email.policy.compat32)
    provider = sender_provider(msg)
    if provider is None or (providers is not None and provider not in providers):
        return []
    jobs = PROVIDERS[provider][1](_html_of(msg), parse_time(msg.get("Date")))
    if not jobs and warn:
        warn(f"{provider} alert not understood")
    return jobs


class GmailAlertsSource:
    name = "gmail"

    def __init__(self, query: str, ctx: SourceContext, max_messages: int = 30, providers: list[str] | None = None):
        self.query, self.ctx, self.max_messages, self.providers = query, ctx, max_messages, providers

    async def fetch(self, since: datetime) -> list[RawJob]:
        token = self.ctx.secrets.get("GMAIL_ACCESS_TOKEN")
        if not token:
            raise SourceError("auth", "Gmail is on but no read-only token is set (GMAIL_ACCESS_TOKEN); reconnect Gmail")
        headers = {"Authorization": f"Bearer {token}"}
        q = f"({self.query}) after:{int(since.timestamp())}"
        listing = await self.ctx.get_json(GMAIL, params={"q": q, "maxResults": self.max_messages}, headers=headers)
        out: list[RawJob] = []
        for ref in (listing.get("messages") or [])[: self.max_messages]:
            try:
                data = await self.ctx.get_json(f"{GMAIL}/{ref['id']}", params={"format": "raw"}, headers=headers)
                raw = base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4))
                out += parse_alert_email(raw, self.providers, self.ctx.warn)
            except SourceError as e:
                if e.code in ("rate_limited", "auth"):
                    raise
                self.ctx.warn(f"gmail message could not be read ({e.code})")
            except (KeyError, ValueError, TypeError):
                self.ctx.warn("gmail message could not be parsed; skipped")
        return out
