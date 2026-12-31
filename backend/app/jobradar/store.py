"""SQLite storage (Python's built-in sqlite3, no ORM).

Kindred can move these tables to SQLAlchemy/Postgres later; every query lives in this file. One connection, guarded
by a lock, is enough for a single-user service with one scheduler.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from .models import Candidate, JobRadarSettings, Requirements

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL, status TEXT NOT NULL,
  started_at TEXT NOT NULL, finished_at TEXT, fetched INTEGER DEFAULT 0, new_jobs INTEGER DEFAULT 0,
  matched INTEGER DEFAULT 0, error TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_run_started ON runs(started_at);
CREATE TABLE IF NOT EXISTS run_sources (
  run_id INTEGER NOT NULL REFERENCES runs(id), source TEXT NOT NULL, status TEXT NOT NULL,
  fetched INTEGER DEFAULT 0, duration_ms INTEGER DEFAULT 0, error_code TEXT DEFAULT '', error_text TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_rs_run ON run_sources(run_id);
CREATE TABLE IF NOT EXISTS agent_steps (
  run_id INTEGER NOT NULL, seq INTEGER NOT NULL, agent TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
  items_in INTEGER DEFAULT 0, items_out INTEGER DEFAULT 0, llm_calls INTEGER DEFAULT 0, duration_ms INTEGER DEFAULT 0,
  note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_as_run ON agent_steps(run_id);
CREATE TABLE IF NOT EXISTS logs (
  run_id INTEGER, at TEXT NOT NULL, level TEXT NOT NULL, stage TEXT NOT NULL, source TEXT DEFAULT '', message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_log_run ON logs(run_id, level);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, company TEXT, title TEXT, location TEXT, posted_at TEXT, jd_text TEXT,
  score INTEGER DEFAULT 0, decision TEXT DEFAULT 'review', reject_reason TEXT DEFAULT '', reason TEXT DEFAULT '',
  status TEXT DEFAULT 'new', requirements TEXT, breakdown TEXT, matched TEXT, missing TEXT,
  min_experience REAL, salary TEXT DEFAULT '', closed INTEGER DEFAULT 0, applyforge_job_id TEXT,
  first_run_id INTEGER, first_seen_at TEXT, last_seen_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_job_status_score ON jobs(status, score);
CREATE TABLE IF NOT EXISTS job_links (job_id TEXT NOT NULL, source TEXT NOT NULL, url TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS ix_link_job ON job_links(job_id);
CREATE TABLE IF NOT EXISTS job_events (job_id TEXT NOT NULL, from_status TEXT, to_status TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_lock (id INTEGER PRIMARY KEY CHECK (id = 1), run_id INTEGER, at TEXT NOT NULL);
"""

FINISHED = ("success", "partial", "failed", "interrupted", "skipped")


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat() if dt else None


def parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def utcnow() -> datetime:
    return datetime.now(UTC)


class LockBusy(Exception):
    pass


class Store:
    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL" if path != ":memory:" else "PRAGMA journal_mode=MEMORY")
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---------- helpers ----------
    def _q(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, tuple(args)).fetchall()

    def _x(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, tuple(args))

    # ---------- key/value ----------
    def get_kv(self, key: str, default: Any = None) -> Any:
        rows = self._q("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_kv(self, key: str, value: Any) -> None:
        self._x("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)))

    def get_settings(self) -> JobRadarSettings:
        return JobRadarSettings.model_validate(self.get_kv("settings", {}))

    def save_settings(self, s: JobRadarSettings) -> JobRadarSettings:
        self.set_kv("settings", s.model_dump())
        return s

    def paused(self) -> bool:
        return bool(self.get_kv("paused", False))

    def set_paused(self, value: bool) -> None:
        self.set_kv("paused", bool(value))

    # ---------- runs and the run lock ----------
    def create_run(self, trigger: str, status: str = "queued", now: datetime | None = None) -> int:
        cur = self._x("INSERT INTO runs(trigger,status,started_at) VALUES(?,?,?)", (trigger, status, iso(now or utcnow())))
        return int(cur.lastrowid)

    def take_lock(self, run_id: int, now: datetime | None = None) -> None:
        try:
            self._x("INSERT INTO run_lock(id,run_id,at) VALUES(1,?,?)", (run_id, iso(now or utcnow())))
        except sqlite3.IntegrityError:
            raise LockBusy() from None

    def release_lock(self, run_id: int) -> None:
        self._x("DELETE FROM run_lock WHERE id=1 AND run_id=?", (run_id,))

    def active_run_id(self) -> int | None:
        rows = self._q("SELECT run_id FROM run_lock WHERE id=1")
        return int(rows[0]["run_id"]) if rows else None

    def update_run(self, run_id: int, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = [iso(v) if isinstance(v, datetime) else v for v in fields.values()]
        self._x(f"UPDATE runs SET {cols} WHERE id=?", (*vals, run_id))

    def recover_interrupted(self, now: datetime | None = None) -> int:
        """On startup: a run left running/queued was cut off by a restart."""
        n = self._x("UPDATE runs SET status='interrupted', finished_at=?, error='service restarted' "
                    "WHERE status IN ('running','queued')", (iso(now or utcnow()),)).rowcount
        self._x("DELETE FROM run_lock")
        return n

    def get_run(self, run_id: int) -> dict | None:
        rows = self._q("SELECT * FROM runs WHERE id=?", (run_id,))
        return dict(rows[0]) if rows else None

    def list_runs(self, page: int = 1, page_size: int = 20) -> tuple[list[dict], int]:
        total = self._q("SELECT COUNT(*) c FROM runs")[0]["c"]
        rows = self._q("SELECT * FROM runs ORDER BY id DESC LIMIT ? OFFSET ?", (page_size, (page - 1) * page_size))
        return [dict(r) for r in rows], int(total)

    def run_totals(self) -> dict[str, int]:
        rows = self._q("SELECT status, COUNT(*) c FROM runs GROUP BY status")
        by = {r["status"]: int(r["c"]) for r in rows}
        return {"runs": sum(by.values()), **{k: by.get(k, 0) for k in ("success", "partial", "failed", "interrupted", "skipped")}}

    def last_run(self) -> dict | None:
        rows = self._q("SELECT * FROM runs WHERE status != 'skipped' ORDER BY id DESC LIMIT 1")
        return dict(rows[0]) if rows else None

    def last_success_at(self) -> datetime | None:
        rows = self._q("SELECT started_at FROM runs WHERE status IN ('success','partial') ORDER BY id DESC LIMIT 1")
        return parse_dt(rows[0]["started_at"]) if rows else None

    def last_scheduled_started_at(self) -> datetime | None:
        rows = self._q("SELECT started_at FROM runs WHERE trigger='schedule' ORDER BY id DESC LIMIT 1")
        return parse_dt(rows[0]["started_at"]) if rows else None

    def add_run_source(self, run_id: int, source: str, status: str, fetched: int, duration_ms: int,
                       error_code: str = "", error_text: str = "") -> None:
        self._x("INSERT INTO run_sources VALUES(?,?,?,?,?,?,?)",
                (run_id, source, status, fetched, duration_ms, error_code, error_text[:500]))

    def run_sources(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM run_sources WHERE run_id=? ORDER BY rowid", (run_id,))]

    def recent_source_results(self, runs: int = 3) -> dict[str, list[dict]]:
        """Per source, its results in the newest `runs` runs that included it (newest first)."""
        rows = self._q("SELECT rs.* FROM run_sources rs JOIN runs r ON r.id=rs.run_id ORDER BY rs.run_id DESC, rs.rowid")
        out: dict[str, list[dict]] = {}
        for r in rows:
            lst = out.setdefault(r["source"], [])
            if len(lst) < runs:
                lst.append(dict(r))
        return out

    def add_agent_step(self, run_id: int, seq: int, agent: str, model: str, status: str, items_in: int,
                       items_out: int, llm_calls: int, duration_ms: int, note: str = "") -> None:
        self._x("INSERT INTO agent_steps VALUES(?,?,?,?,?,?,?,?,?,?)",
                (run_id, seq, agent, model, status, items_in, items_out, llm_calls, duration_ms, note[:300]))

    def agent_steps(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM agent_steps WHERE run_id=? ORDER BY seq", (run_id,))]

    # ---------- logs ----------
    def add_log(self, run_id: int | None, level: str, stage: str, message: str, source: str = "",
                now: datetime | None = None) -> None:
        self._x("INSERT INTO logs VALUES(?,?,?,?,?,?)", (run_id, iso(now or utcnow()), level, stage, source, message[:1000]))

    def logs(self, run_id: int, limit: int = 1000) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM logs WHERE run_id=? ORDER BY rowid LIMIT ?", (run_id, limit))]

    def purge_logs(self, days: int = 30, now: datetime | None = None) -> int:
        cutoff = iso((now or utcnow()) - timedelta(days=days))
        return self._x("DELETE FROM logs WHERE at < ?", (cutoff,)).rowcount

    # ---------- jobs ----------
    def job_exists(self, job_id: str) -> bool:
        return bool(self._q("SELECT 1 FROM jobs WHERE id=?", (job_id,)))

    def job_id_for_url(self, url: str) -> str | None:
        rows = self._q("SELECT job_id FROM job_links WHERE url=?", (url,))
        return rows[0]["job_id"] if rows else None

    def stored_requirements(self, job_id: str) -> Requirements | None:
        rows = self._q("SELECT requirements FROM jobs WHERE id=?", (job_id,))
        return Requirements.from_dict(json.loads(rows[0]["requirements"])) if rows and rows[0]["requirements"] else None

    def upsert_job(self, c: Candidate, run_id: int | None, now: datetime | None = None) -> bool:
        """Insert or refresh a job. Returns True when the job is new. Never touches a status you set."""
        now_s = iso(now or utcnow())
        fields = dict(
            company=c.company, title=c.title, location=c.location, posted_at=iso(c.posted_at), jd_text=c.jd_text,
            score=c.score, decision=c.decision, reject_reason=c.reject_reason, reason=c.reason,
            requirements=json.dumps(c.requirements.to_dict()) if c.requirements else None,
            breakdown=json.dumps(c.breakdown), matched=json.dumps(c.matched), missing=json.dumps(c.missing),
            min_experience=c.min_experience, salary=c.salary,
        )
        with self.lock:
            new = not self.job_exists(c.id)
            if new:
                cols = ["id", *fields, "status", "first_run_id", "first_seen_at", "last_seen_at"]
                vals = [c.id, *fields.values(), "new", run_id, now_s, now_s]
                self.conn.execute(f"INSERT INTO jobs({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
                self.conn.execute("INSERT INTO job_events VALUES(?,?,?,?)", (c.id, None, "new", now_s))
            else:
                sets = ", ".join(f"{k}=?" for k in fields)
                self.conn.execute(f"UPDATE jobs SET {sets}, last_seen_at=? WHERE id=?", (*fields.values(), now_s, c.id))
            for source, url in c.links:
                self.conn.execute("INSERT OR IGNORE INTO job_links VALUES(?,?,?)", (c.id, source, url))
        return new

    def _job_row(self, r: sqlite3.Row) -> dict:
        d = dict(r)
        for k in ("requirements", "breakdown", "matched", "missing"):
            d[k] = json.loads(d[k]) if d.get(k) else None
        d["closed"] = bool(d["closed"])
        d["links"] = [dict(x) for x in self._q("SELECT source, url FROM job_links WHERE job_id=? ORDER BY rowid", (d["id"],))]
        return d

    def get_job(self, job_id: str) -> dict | None:
        rows = self._q("SELECT * FROM jobs WHERE id=?", (job_id,))
        return self._job_row(rows[0]) if rows else None

    def list_jobs(self, *, status: str | None = None, decision: str | None = None, min_score: int | None = None,
                  source: str | None = None, q: str | None = None, page: int = 1, page_size: int = 50,
                  ) -> tuple[list[dict], int]:
        where, args = ["1=1"], []
        if status:
            where.append("status=?"); args.append(status)
        if decision:
            where.append("decision=?"); args.append(decision)
        if min_score is not None:
            where.append("score>=?"); args.append(min_score)
        if source:
            where.append("id IN (SELECT job_id FROM job_links WHERE source=?)"); args.append(source)
        if q:
            where.append("(title LIKE ? OR company LIKE ? OR location LIKE ?)"); args += [f"%{q}%"] * 3
        w = " AND ".join(where)
        total = self._q(f"SELECT COUNT(*) c FROM jobs WHERE {w}", args)[0]["c"]
        rows = self._q(f"SELECT * FROM jobs WHERE {w} ORDER BY score DESC, last_seen_at DESC LIMIT ? OFFSET ?",
                       [*args, page_size, (page - 1) * page_size])
        return [self._job_row(r) for r in rows], int(total)

    def all_jobs(self) -> list[dict]:
        return [self._job_row(r) for r in self._q("SELECT * FROM jobs")]

    def set_status(self, job_id: str, to_status: str, now: datetime | None = None) -> None:
        with self.lock:
            rows = self.conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchall()
            if not rows:
                return
            self.conn.execute("UPDATE jobs SET status=? WHERE id=?", (to_status, job_id))
            self.conn.execute("INSERT INTO job_events VALUES(?,?,?,?)", (job_id, rows[0]["status"], to_status, iso(now or utcnow())))

    def events(self, job_id: str) -> list[dict]:
        return [dict(r) for r in self._q("SELECT from_status, to_status, at FROM job_events WHERE job_id=? ORDER BY rowid", (job_id,))]

    def set_job_fields(self, job_id: str, **fields: Any) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self._x(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))

    def update_scores(self, rows: list[tuple[str, int, str, str, str, dict, list, list]]) -> None:
        """(id, score, decision, reject_reason, reason, breakdown, matched, missing) for a re-score."""
        with self.lock:
            for jid, score, decision, rej, reason, bd, matched, missing in rows:
                self.conn.execute(
                    "UPDATE jobs SET score=?, decision=?, reject_reason=?, reason=?, breakdown=?, matched=?, missing=? WHERE id=?",
                    (score, decision, rej, reason, json.dumps(bd), json.dumps(matched), json.dumps(missing), jid))
