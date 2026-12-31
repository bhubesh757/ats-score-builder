"""LinkedIn and Naukri job alert emails, read from Gmail with a read-only token.

This never logs in to LinkedIn or Naukri and never opens their pages: the job title, company, location (and for
Naukri the experience band) come from the alert email itself. Email bodies are never logged.

Token: GMAIL_ACCESS_TOKEN, an OAuth access token with only the https://www.googleapis.com/auth/gmail.readonly scope.
"""
from __future__ import annotations

import base64
import email
import email.policy
import html as htmlmod
import re
from datetime import datetime
from email.message import Message

from ..models import RawJob
from .base import SourceContext, SourceError
from .util import parse_time

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

LI_LINK = re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/(?:comm/)?jobs/view/(\d+)", re.I)
NK_LINK = re.compile(r"https?://(?:www\.)?naukri\.com/job-listings-([a-z0-9-]+?)-(\d{6,})", re.I)
ANCHOR = re.compile(r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
TAGS = re.compile(r"<[^>]+>")
EXP = re.compile(r"(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*Yrs?|(\d{1,2})\+?\s*Yrs?", re.I)


def _text(fragment: str) -> list[str]:
    t = re.sub(r"<br\s*/?>|</(?:p|div|tr|td|li|span|h\d)>", "\n", fragment, flags=re.I)
    t = htmlmod.unescape(TAGS.sub(" ", t))
    return [ln for ln in (" ".join(x.split()) for x in t.splitlines()) if ln]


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
    anchors = list(ANCHOR.finditer(body_html))
    seen: dict[str, RawJob] = {}
    for i, m in enumerate(anchors):
        lm = LI_LINK.search(m.group(1))
        if not lm:
            continue
        job_id = lm.group(1)
        title = " ".join(_text(m.group(2)))
        if not title or title.lower() in ("view job", "apply", "see all jobs") or job_id in seen:
            continue
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(body_html)
        after = [ln for ln in _text(body_html[m.end():end]) if ln.lower() not in ("easy apply", "actively recruiting")]
        company, location = _split_company_location(after)
        seen[job_id] = RawJob(source="linkedin_alert", url=f"https://www.linkedin.com/jobs/view/{job_id}/", title=title,
                              company=company, location=location, posted_at=received, external_id=job_id)
    return list(seen.values())


def parse_naukri_alert(body_html: str, received: datetime | None = None) -> list[RawJob]:
    anchors = list(ANCHOR.finditer(body_html))
    seen: dict[str, RawJob] = {}
    for i, m in enumerate(anchors):
        nm = NK_LINK.search(m.group(1))
        if not nm:
            continue
        job_id = nm.group(2)
        title = " ".join(_text(m.group(2)))
        if not title or title.lower() in ("apply", "view job", "view all jobs") or job_id in seen:
            continue
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(body_html)
        after = _text(body_html[m.end():end])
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


def _html_of(msg: Message) -> str:
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True) or b""
            return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    return ""


def parse_alert_email(raw: bytes) -> list[RawJob]:
    """Parse one alert email (RFC 822 bytes). Unknown senders return []."""
    msg = email.message_from_bytes(raw, policy=email.policy.compat32)
    sender = (msg.get("From") or "").lower()
    received = parse_time(msg.get("Date"))
    body = _html_of(msg)
    if "linkedin.com" in sender:
        return parse_linkedin_alert(body, received)
    if "naukri.com" in sender:
        return parse_naukri_alert(body, received)
    return []


class GmailAlertsSource:
    name = "gmail"

    def __init__(self, query: str, ctx: SourceContext, max_messages: int = 30):
        self.query, self.ctx, self.max_messages = query, ctx, max_messages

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
                out += parse_alert_email(raw)
            except SourceError as e:
                if e.code in ("rate_limited", "auth"):
                    raise
                self.ctx.warn(f"gmail message could not be read ({e.code})")
            except (KeyError, ValueError, TypeError):
                self.ctx.warn("gmail message could not be parsed; skipped")
        return out
