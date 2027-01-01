"""Send a job to ApplyForge.

ApplyForge's real job API (backend/applyforge/routers/jobs.py): POST {base}/v1/jobs with a bearer token and
{url, title, company, location, description, platform}; it upserts by canonical URL hash, so sending twice gives the
same job_id. Its JobIn model forbids extra fields, so the score and requirements are not sent in the body; they stay
in Job Radar. Nothing is submitted to any employer: ApplyForge only stores the job for you to review and apply.
"""
from __future__ import annotations

import httpx

from ..config import Settings


class ApplyForgeError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


class ApplyForgeClient:
    def __init__(self, base_url: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 15.0):
        self.base_url, self.token, self.transport, self.timeout = base_url.rstrip("/"), token, transport, timeout

    @classmethod
    def from_settings(cls, s: Settings, transport: httpx.AsyncBaseTransport | None = None) -> ApplyForgeClient:
        return cls(s.APPLYFORGE_BASE_URL, s.APPLYFORGE_TOKEN, transport=transport)

    @staticmethod
    def payload(job: dict) -> dict:
        url = next((link["url"] for link in job["links"] if not link["source"].endswith("alert")), job["links"][0]["url"])
        return {"url": url, "title": job["title"][:300], "company": job["company"][:300],
                "location": job["location"][:300], "description": (job.get("jd_text") or "")[:50_000],
                "platform": "generic"}

    async def send(self, job: dict) -> str:
        if not self.base_url:
            raise ApplyForgeError("not_configured", "ApplyForge is not set up (APPLYFORGE_BASE_URL is empty).")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout) as c:
                res = await c.post(f"{self.base_url}/v1/jobs", json=self.payload(job), headers=headers)
        except httpx.HTTPError:
            raise ApplyForgeError("network", "ApplyForge could not be reached. The job stays shortlisted.") from None
        if res.status_code in (401, 403):
            raise ApplyForgeError("auth", "ApplyForge refused the token (APPLYFORGE_TOKEN).")
        if not res.is_success:
            raise ApplyForgeError("server", f"ApplyForge returned HTTP {res.status_code}. The job stays shortlisted.")
        try:
            return str(res.json()["job_id"])
        except (ValueError, KeyError, TypeError):
            raise ApplyForgeError("server", "ApplyForge sent an answer Job Radar could not read.") from None
