"""In-process scheduler: runs the pipeline at fixed hours (default 0, 6, 12, 18 Asia/Kolkata).

Same behaviour as the APScheduler options in the design (coalesce=True, max_instances=1,
misfire_grace_time=3600) without the extra dependency:
- several missed slots become one run;
- a tick while a run is active is recorded as skipped (the database lock is shared with "Run now");
- after a restart, a slot missed by up to 1 hour still runs.
Start one scheduler process only (JOBRADAR_SCHEDULER=true on exactly one web worker).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .flows import Flow
from .runner import Runner
from .store import LockBusy, Store, utcnow

log = logging.getLogger("ats.jobradar.scheduler")
MISFIRE_GRACE = timedelta(hours=1)


def next_slot(after: datetime, hours: list[int], tz: str) -> datetime:
    """First slot strictly after `after`."""
    z = ZoneInfo(tz)
    local = after.astimezone(z)
    for day in range(0, 3):
        d = (local + timedelta(days=day)).date()
        for h in sorted(hours):
            slot = datetime(d.year, d.month, d.day, h, tzinfo=z)
            if slot > local:
                return slot.astimezone(after.tzinfo)
    raise ValueError("no slot found")  # pragma: no cover


def prev_slot(at: datetime, hours: list[int], tz: str) -> datetime:
    """Latest slot at or before `at`."""
    z = ZoneInfo(tz)
    local = at.astimezone(z)
    for day in range(0, 3):
        d = (local - timedelta(days=day)).date()
        for h in sorted(hours, reverse=True):
            slot = datetime(d.year, d.month, d.day, h, tzinfo=z)
            if slot <= local:
                return slot.astimezone(at.tzinfo)
    raise ValueError("no slot found")  # pragma: no cover


class Scheduler:
    def __init__(self, store: Store, runner: Runner, now: Callable[[], datetime] = utcnow):
        self.store, self.runner, self.now = store, runner, now
        self.task: asyncio.Task | None = None
        self.wake = asyncio.Event()

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def scheduled_flows(self) -> list[Flow]:
        return [f for f in self.store.list_flows() if f.schedule.enabled]

    def next_run_at(self, flow: Flow | None = None) -> datetime | None:
        """The next slot of one flow, or the earliest across all scheduled flows."""
        if self.store.paused():
            return None
        flows = [flow] if flow else self.scheduled_flows()
        return min((next_slot(self.now(), f.schedule.hours, f.schedule.timezone) for f in flows if f.schedule.enabled),
                   default=None)

    def due_slot(self, flow: Flow | None = None) -> datetime | None:
        """The slot that should run now (latest past slot within the grace time that has not run yet)."""
        flow = flow or self.store.get_flow("default")
        if not flow.schedule.enabled:
            return None
        now = self.now()
        slot = prev_slot(now, flow.schedule.hours, flow.schedule.timezone)
        if now - slot > MISFIRE_GRACE:
            return None
        last = self.store.last_scheduled_started_at(flow.id)
        if last and last >= slot:
            return None
        return slot

    async def tick(self) -> int | None:
        """Runs every due flow, one after another. Returns the last run id."""
        if self.store.paused():
            return None
        run_id = None
        for flow in [f for f in self.scheduled_flows() if self.due_slot(f) is not None]:
            try:
                run_id = await self.runner.run_once("schedule", flow.id)
            except LockBusy:
                log.info("scheduled run skipped: another run is active")
        return run_id

    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:  # keep the scheduler alive
                log.error("scheduler tick failed type=%s", type(e).__name__)
            nxt = self.next_run_at()
            wait = 300.0 if nxt is None else max(1.0, min(300.0, (nxt - self.now()).total_seconds() + 1))
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=wait)
            except TimeoutError:
                pass

    def start(self) -> None:
        if not self.running:
            self.task = asyncio.get_running_loop().create_task(self.loop())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
            self.task = None
