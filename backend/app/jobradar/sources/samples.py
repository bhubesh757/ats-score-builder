"""Saved sample feeds (made-up companies) parsed by the real parsers. Used for demos, offline runs and tests."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from ..models import RawJob
from .adzuna import parse_adzuna
from .ashby import parse_ashby
from .gmail_alerts import parse_alert_email
from .greenhouse import parse_greenhouse
from .lever import parse_lever

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLE_EPOCH = datetime(2026, 12, 31, tzinfo=UTC)


def load_samples(directory: Path = SAMPLES_DIR) -> list[RawJob]:
    out: list[RawJob] = []
    for p in sorted(directory.iterdir()):
        name = p.name
        if name.startswith("greenhouse_") and name.endswith(".json"):
            out += parse_greenhouse(json.loads(p.read_text()), name[11:-5])
        elif name.startswith("lever_") and name.endswith(".json"):
            jobs = parse_lever(json.loads(p.read_text()), name[6:-5])
            for j in jobs:
                j.company = "Brightpath" if j.company == "brightpath" else j.company
            out += jobs
        elif name.startswith("ashby_") and name.endswith(".json"):
            jobs = parse_ashby(json.loads(p.read_text()), name[6:-5])
            for j in jobs:
                j.company = j.company.title()
            out += jobs
        elif name.startswith("adzuna_") and name.endswith(".json"):
            out += parse_adzuna(json.loads(p.read_text()))
        elif name.endswith(".eml"):
            out += parse_alert_email(p.read_bytes())
    for j in out:
        j.source = f"sample:{j.source}"
    return out


class SampleSource:
    name = "samples"

    def __init__(self, now: datetime | None = None, directory: Path = SAMPLES_DIR):
        self.now, self.directory = now, directory

    async def fetch(self, since: datetime) -> list[RawJob]:
        shift = (self.now or datetime.now(UTC)) - SAMPLE_EPOCH
        jobs = load_samples(self.directory)
        for j in jobs:
            if j.posted_at:
                j.posted_at = j.posted_at + shift
        return jobs
