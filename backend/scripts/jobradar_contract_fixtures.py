"""Writes real Job Radar API responses (sample sources, mock model) to tests/fixtures/jobradar/*.json.

The frontend test tests/jobradarContract.test.ts parses each file with the page's zod schemas, so a change on either
side that breaks the contract fails CI. Run from backend/:  uv run python scripts/jobradar_contract_fixtures.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from test_jobradar_api import make  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "jobradar"


def main() -> None:
    import httpx

    c, store, runner = make(applyforge=lambda r: httpx.Response(200, json={"job_id": "af-1", "job_url_hash": "h", "cached": False}))
    asyncio.run(runner.run_once("schedule"))
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = c.get("/api/jobradar/jobs").json()
    jid = next(j["id"] for j in jobs["items"] if j["decision"] == "match")
    c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "shortlisted"})
    run_id = c.get("/api/jobradar/runs").json()["items"][0]["id"]
    settings = c.get("/api/jobradar/settings").json()
    resp = {
        "status": c.get("/api/jobradar/status").json(),
        "jobs": jobs,
        "job": c.get(f"/api/jobradar/jobs/{jid}").json(),
        "applyforge": c.post(f"/api/jobradar/jobs/{jid}/applyforge").json(),
        "runs": c.get("/api/jobradar/runs").json(),
        "run": c.get(f"/api/jobradar/runs/{run_id}").json(),
        "settings": settings,
        "preview": c.post("/api/jobradar/settings/preview", json={"filters": settings["filters"]}).json(),
        "skillGaps": c.get("/api/jobradar/insights/skill-gaps").json(),
        "sources": c.get("/api/jobradar/insights/sources").json(),
        "digest": c.get("/api/jobradar/digest").json(),
        "markSent": c.post("/api/jobradar/digest/mark-sent").json(),
        "profile": c.post("/api/jobradar/profile/from-resume", json={"resumeText": "A\nSKILLS\nPython, MCP"}).json(),
        "checkLinks": c.post("/api/jobradar/jobs/check-links").json(),
    }
    for name, body in resp.items():
        (OUT / f"{name}.json").write_text(json.dumps(body, indent=1) + "\n")
    print(f"wrote {len(resp)} fixtures to {OUT}")


if __name__ == "__main__":
    main()
