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

from .flows import Flow, default_flow, patch_flow, settings_from_flow
from .models import Candidate, JobRadarSettings, Requirements
from .pipeline.normalise import job_id as dedupe_id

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
CREATE TABLE IF NOT EXISTS http_cache (key TEXT PRIMARY KEY, at TEXT NOT NULL, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS flows (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, definition TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS custom_plugins (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, template TEXT NOT NULL, definition TEXT NOT NULL,
  secrets_enc TEXT NOT NULL DEFAULT '{}', version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plugin_secrets (plugin_id TEXT NOT NULL, name TEXT NOT NULL, enc TEXT NOT NULL,
  PRIMARY KEY (plugin_id, name));
CREATE TABLE IF NOT EXISTS run_steps (
  run_id INTEGER NOT NULL, seq INTEGER NOT NULL, instance_id TEXT NOT NULL, plugin_id TEXT NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL, items_in INTEGER DEFAULT 0, items_out INTEGER DEFAULT 0, llm_calls INTEGER DEFAULT 0,
  duration_ms INTEGER DEFAULT 0, error_code TEXT DEFAULT '', error_text TEXT DEFAULT '', note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_step_run ON run_steps(run_id);
CREATE TABLE IF NOT EXISTS ai_cache (key TEXT PRIMARY KEY, at TEXT NOT NULL, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries (flow_id TEXT NOT NULL, instance_id TEXT NOT NULL, job_id TEXT NOT NULL,
  at TEXT NOT NULL, PRIMARY KEY (flow_id, instance_id, job_id));
CREATE TABLE IF NOT EXISTS career_sites (
  id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE, label TEXT NOT NULL DEFAULT '',
  detected_ats TEXT NOT NULL DEFAULT '[]', last_scanned_at TEXT, last_job_count INTEGER DEFAULT 0,
  last_status TEXT NOT NULL DEFAULT 'pending', enabled INTEGER DEFAULT 1, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_views (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, query_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_lock (id INTEGER PRIMARY KEY CHECK (id = 1), run_id INTEGER, at TEXT NOT NULL);
"""

# Added to older databases at startup; the defaults keep old rows (and a rollback) working.
NEW_COLUMNS = (("runs", "flow_id", "TEXT DEFAULT 'default'"), ("jobs", "flow_id", "TEXT DEFAULT 'default'"))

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
            for table, column, spec in NEW_COLUMNS:
                if column not in {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {spec}")
            if not self.conn.execute("SELECT 1 FROM flows LIMIT 1").fetchone():
                legacy = JobRadarSettings.model_validate(self.get_kv("settings", {}))
                self.save_flow(default_flow(legacy))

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

    # ---------- response cache ----------
    def cache_get(self, key: str, ttl: int) -> bytes | None:
        rows = self._q("SELECT at, body FROM http_cache WHERE key=?", (key,))
        if not rows or (utcnow() - parse_dt(rows[0]["at"])).total_seconds() > ttl:
            return None
        return rows[0]["body"]

    def cache_put(self, key: str, body: bytes) -> None:
        self._x("DELETE FROM http_cache WHERE at < ?", (iso(utcnow() - timedelta(days=7)),))
        self._x("INSERT OR REPLACE INTO http_cache VALUES(?,?,?)", (key, iso(utcnow()), body))

    # ---------- settings: a view of the default flow ----------
    def get_settings(self) -> JobRadarSettings:
        return settings_from_flow(self.get_flow("default"))

    def save_settings(self, s: JobRadarSettings) -> JobRadarSettings:
        with self.lock:
            self.save_flow(patch_flow(self.get_flow("default"), s))
        return s

    # ---------- flows ----------
    def _flow(self, r: sqlite3.Row) -> Flow:
        return Flow.model_validate({**json.loads(r["definition"]), "id": r["id"], "name": r["name"],
                                    "isDefault": r["id"] == "default", "createdAt": r["created_at"],
                                    "updatedAt": r["updated_at"]})

    def list_flows(self) -> list[Flow]:
        return [self._flow(r) for r in self._q("SELECT * FROM flows ORDER BY rowid")]

    def get_flow(self, flow_id: str) -> Flow | None:
        rows = self._q("SELECT * FROM flows WHERE id=?", (flow_id,))
        return self._flow(rows[0]) if rows else None

    def save_flow(self, flow: Flow) -> Flow:
        now = iso(utcnow())
        body = flow.model_dump(include={"instances", "schedule", "llm"})
        self._x("INSERT INTO flows VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
                "definition=excluded.definition, updated_at=excluded.updated_at",
                (flow.id, flow.name, json.dumps(body), now, now))
        return self.get_flow(flow.id)

    def delete_flow(self, flow_id: str) -> None:
        self._x("DELETE FROM flows WHERE id=?", (flow_id,))
        self._x("DELETE FROM deliveries WHERE flow_id=?", (flow_id,))

    # ---------- custom plugins and secrets ----------
    def _custom(self, r: sqlite3.Row) -> dict:
        d = dict(r)
        d["definition"] = json.loads(d["definition"])
        d["secrets_enc"] = json.loads(d["secrets_enc"] or "{}")
        return d

    def list_custom_plugins(self) -> list[dict]:
        return [self._custom(r) for r in self._q("SELECT * FROM custom_plugins ORDER BY rowid")]

    def get_custom_plugin(self, plugin_id: str) -> dict | None:
        rows = self._q("SELECT * FROM custom_plugins WHERE id=?", (plugin_id,))
        return self._custom(rows[0]) if rows else None

    def save_custom_plugin(self, plugin_id: str, name: str, kind: str, template: str, definition: dict) -> dict:
        """Inserts, or updates with version + 1. Secrets are kept (see set_secret_tokens)."""
        now = iso(utcnow())
        self._x("INSERT INTO custom_plugins VALUES(?,?,?,?,?,'{}',1,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name, kind=excluded.kind, definition=excluded.definition, "
                "version=custom_plugins.version+1, updated_at=excluded.updated_at",
                (plugin_id, name, kind, template, json.dumps(definition), now, now))
        return self.get_custom_plugin(plugin_id)

    def delete_custom_plugin(self, plugin_id: str) -> None:
        self._x("DELETE FROM custom_plugins WHERE id=?", (plugin_id,))

    def secret_tokens(self, plugin_id: str) -> dict[str, str]:
        """Encrypted values by name."""
        if plugin_id.startswith("custom."):
            row = self.get_custom_plugin(plugin_id)
            return row["secrets_enc"] if row else {}
        rows = self._q("SELECT name, enc FROM plugin_secrets WHERE plugin_id=?", (plugin_id,))
        return {r["name"]: r["enc"] for r in rows}

    def set_secret_tokens(self, plugin_id: str, tokens: dict[str, str]) -> None:
        with self.lock:
            if plugin_id.startswith("custom."):
                self._x("UPDATE custom_plugins SET secrets_enc=? WHERE id=?", (json.dumps(tokens), plugin_id))
                return
            self._x("DELETE FROM plugin_secrets WHERE plugin_id=?", (plugin_id,))
            for name, enc in tokens.items():
                self._x("INSERT INTO plugin_secrets VALUES(?,?,?)", (plugin_id, name, enc))

    # ---------- AI answers and webhook deliveries ----------
    def ai_get(self, key: str) -> Any:
        rows = self._q("SELECT value FROM ai_cache WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else None

    def ai_put(self, key: str, value: Any) -> None:
        self._x("INSERT OR REPLACE INTO ai_cache VALUES(?,?,?)", (key, iso(utcnow()), json.dumps(value)))

    def delivered(self, flow_id: str, instance_id: str, job_id: str) -> bool:
        return bool(self._q("SELECT 1 FROM deliveries WHERE flow_id=? AND instance_id=? AND job_id=?",
                            (flow_id, instance_id, job_id)))

    def add_delivery(self, flow_id: str, instance_id: str, job_id: str) -> None:
        self._x("INSERT OR IGNORE INTO deliveries VALUES(?,?,?,?)", (flow_id, instance_id, job_id, iso(utcnow())))

    def add_run_step(self, run_id: int, seq: int, step: dict) -> None:
        self._x("INSERT INTO run_steps VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, seq, step["instanceId"], step["pluginId"], step["kind"], step["status"], step["itemsIn"],
                 step["itemsOut"], step["llmCalls"], step["durationMs"], step["errorCode"],
                 step["errorText"][:500], step["note"][:300]))

    def run_steps(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM run_steps WHERE run_id=? ORDER BY seq", (run_id,))]

    def paused(self) -> bool:
        return bool(self.get_kv("paused", False))

    def set_paused(self, value: bool) -> None:
        self.set_kv("paused", bool(value))

    # ---------- runs and the run lock ----------
    def create_run(self, trigger: str, status: str = "queued", now: datetime | None = None,
                   flow_id: str = "default") -> int:
        cur = self._x("INSERT INTO runs(trigger,status,started_at,flow_id) VALUES(?,?,?,?)",
                      (trigger, status, iso(now or utcnow()), flow_id))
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

    def list_runs(self, page: int = 1, page_size: int = 20, flow_id: str | None = None) -> tuple[list[dict], int]:
        where, args = ("WHERE flow_id=?", (flow_id,)) if flow_id else ("", ())
        total = self._q(f"SELECT COUNT(*) c FROM runs {where}", args)[0]["c"]
        rows = self._q(f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                       (*args, page_size, (page - 1) * page_size))
        return [dict(r) for r in rows], int(total)

    def run_totals(self) -> dict[str, int]:
        rows = self._q("SELECT status, COUNT(*) c FROM runs GROUP BY status")
        by = {r["status"]: int(r["c"]) for r in rows}
        return {"runs": sum(by.values()), **{k: by.get(k, 0) for k in ("success", "partial", "failed", "interrupted", "skipped")}}

    def _latest(self, where: str, flow_id: str | None) -> dict | None:
        args: tuple = ()
        if flow_id:
            where, args = f"{where} AND flow_id=?", (flow_id,)
        rows = self._q(f"SELECT * FROM runs WHERE {where} ORDER BY id DESC LIMIT 1", args)
        return dict(rows[0]) if rows else None

    def last_run(self, flow_id: str | None = None) -> dict | None:
        return self._latest("status != 'skipped'", flow_id)

    def last_success_at(self, flow_id: str | None = None) -> datetime | None:
        row = self._latest("status IN ('success','partial')", flow_id)
        return parse_dt(row["started_at"]) if row else None

    def last_scheduled_started_at(self, flow_id: str | None = None) -> datetime | None:
        row = self._latest("trigger='schedule'", flow_id)
        return parse_dt(row["started_at"]) if row else None

    def add_run_source(self, run_id: int, source: str, status: str, fetched: int, duration_ms: int,
                       error_code: str = "", error_text: str = "") -> None:
        # Exactly seven columns: an older build inserts positionally, so a rollback must find the same table.
        self._x("INSERT INTO run_sources(run_id,source,status,fetched,duration_ms,error_code,error_text) "
                "VALUES(?,?,?,?,?,?,?)", (run_id, source, status, fetched, duration_ms, error_code, error_text[:500]))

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

    def upsert_job(self, c: Candidate, run_id: int | None, now: datetime | None = None,
                   flow_id: str = "default") -> bool:
        """Insert or refresh a job. Returns True when the job is new. Never touches a status you set.

        A job first stored by another flow only gets new links and a new last_seen_at: that flow keeps scoring it."""
        return self.upsert_jobs([c], run_id, now, flow_id) == 1

    def upsert_jobs(self, cands: list[Candidate], run_id: int | None, now: datetime | None = None,
                    flow_id: str = "default") -> int:
        """upsert_job for many, in one transaction. Returns how many are new."""
        now_s = iso(now or utcnow())
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                new = self._upsert(cands, run_id, now_s, flow_id)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        return new

    def _upsert(self, cands: list[Candidate], run_id: int | None, now_s: str, flow_id: str) -> int:
        """Inside upsert_jobs' transaction."""
        ids = [c.id for c in cands]
        owners = {r["id"]: r["flow_id"] for r in self.conn.execute(
            f"SELECT id, flow_id FROM jobs WHERE id IN ({','.join('?' * len(ids))})", ids)}
        inserts, seen, updates, events, links, moved = [], [], [], [], [], []
        columns: list[str] = []
        for c in cands:
            if c.id not in owners:
                self._adopt_remote(c, owners, moved)
            fields = dict(
                company=c.company, title=c.title, location=c.location, posted_at=iso(c.posted_at), jd_text=c.jd_text,
                score=c.score, decision=c.decision, reject_reason=c.reject_reason, reason=c.reason,
                requirements=json.dumps(c.requirements.to_dict()) if c.requirements else None,
                breakdown=json.dumps(c.breakdown), matched=json.dumps(c.matched), missing=json.dumps(c.missing),
                min_experience=c.min_experience, salary=c.salary,
            )
            columns = list(fields)
            if c.id not in owners:
                owners[c.id] = flow_id
                inserts.append((c.id, *fields.values(), "new", run_id, now_s, now_s, flow_id))
                events.append((c.id, None, "new", now_s))
            elif owners[c.id] != flow_id:
                seen.append((now_s, c.id))
            else:
                updates.append((*fields.values(), now_s, c.id))
            links += [(c.id, source, url) for source, url in c.links]
        cols = ["id", *columns, "status", "first_run_id", "first_seen_at", "last_seen_at", "flow_id"]
        self.conn.executemany(f"INSERT INTO jobs({','.join(cols)}) VALUES({','.join('?' * len(cols))})", inserts)
        self.conn.executemany("UPDATE jobs SET last_seen_at=? WHERE id=?", seen)
        sets = ", ".join(f"{k}=?" for k in columns)
        self.conn.executemany(f"UPDATE jobs SET {sets}, last_seen_at=? WHERE id=?", updates)
        self.conn.executemany("INSERT INTO job_events VALUES(?,?,?,?)", events)
        self.conn.executemany("UPDATE job_links SET job_id=? WHERE job_id=? AND url=?", moved)
        self.conn.executemany("INSERT OR IGNORE INTO job_links VALUES(?,?,?)", links)
        return len(inserts)

    def _adopt_remote(self, c: Candidate, owners: dict[str, str], moved: list[tuple[str, str, str]]) -> None:
        """Remote jobs used to share one id whatever their country. The job already stored under that id keeps it
        (and so its status); a job for another country takes its own links with it."""
        old, row = self._merged_remote(c)
        if row is None:
            return
        if dedupe_id(row["company"], row["title"], row["location"]) == c.id:
            c.id, owners[old] = old, row["flow_id"]
        else:
            moved += [(c.id, old, url) for _, url in c.links]

    def _merged_remote(self, c: Candidate) -> tuple[str, sqlite3.Row | None]:
        """The row stored under the country-less remote id of this job, if there is one."""
        old = dedupe_id(c.company, c.title, "Remote")
        rows = [] if old == c.id else self._q("SELECT company, title, location, flow_id FROM jobs WHERE id=?", (old,))
        return old, rows[0] if rows else None

    def stored_id(self, c: Candidate) -> str:
        """The id this job is stored under, before upsert_jobs has had the chance to set it."""
        if "remote" not in c.location.lower() or self.job_exists(c.id):
            return c.id
        old, row = self._merged_remote(c)
        return old if row and dedupe_id(row["company"], row["title"], row["location"]) == c.id else c.id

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
                  exclude_source: str | None = None, sort: str = "score", max_age_days: int | None = None,
                  remote_only: bool = False, hide_closed: bool = False, hide_rejected: bool = False,
                  now: datetime | None = None) -> tuple[list[dict], int]:
        where, args = ["1=1"], []
        if status:
            where.append("status=?"); args.append(status)
        if decision:
            where.append("decision=?"); args.append(decision)
        elif hide_rejected:
            where.append("decision!='rejected'")
        if min_score is not None:
            where.append("score>=?"); args.append(min_score)
        if hide_closed:
            where.append("closed=0")
        if remote_only:
            where.append("(LOWER(location) LIKE '%remote%' OR LOWER(location) LIKE '%work from home%' "
                         "OR LOWER(location) LIKE '%wfh%')")
        if max_age_days is not None and max_age_days > 0:
            cutoff = iso((now or utcnow()) - timedelta(days=max_age_days))
            where.append("(posted_at>=? OR (posted_at IS NULL AND first_seen_at>=?))")
            args += [cutoff, cutoff]
        if source:
            where.append("id IN (SELECT job_id FROM job_links WHERE source=?)"); args.append(source)
        if exclude_source:  # drop a job only when every one of its links is from that source
            theirs = "(source=? OR substr(source,1,?)=?)"  # "sample" also covers "sample:greenhouse"
            match = [exclude_source, len(exclude_source) + 1, f"{exclude_source}:"]
            where.append(f"NOT (id IN (SELECT job_id FROM job_links WHERE {theirs}) "
                         f"AND id NOT IN (SELECT job_id FROM job_links WHERE NOT {theirs}))")
            args += match * 2
        if q:
            like = f"%{q}%"
            where.append("(title LIKE ? OR company LIKE ? OR location LIKE ? OR matched LIKE ? OR jd_text LIKE ?)")
            args += [like] * 5
        order_by = {
            "newest": "COALESCE(posted_at, first_seen_at) DESC, score DESC",
            "seen": "first_seen_at DESC, score DESC",
            "company": "LOWER(COALESCE(company, '')) ASC, score DESC",
        }.get(sort, "score DESC, last_seen_at DESC")
        w = " AND ".join(where)
        total = self._q(f"SELECT COUNT(*) c FROM jobs WHERE {w}", args)[0]["c"]
        rows = self._q(f"SELECT * FROM jobs WHERE {w} ORDER BY {order_by} LIMIT ? OFFSET ?",
                       [*args, page_size, (page - 1) * page_size])
        return [self._job_row(r) for r in rows], int(total)

    def job_facets(self, now: datetime | None = None) -> dict[str, Any]:
        """Counts across ALL stored jobs so UI filter dropdowns and KPI cards stay accurate across pages."""
        ref = now or utcnow()
        cut_24h = iso(ref - timedelta(hours=24))
        cut_7d = iso(ref - timedelta(days=7))
        with self.lock:
            total_all = int(self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
            decisions = {r[0]: int(r[1]) for r in self.conn.execute(
                "SELECT decision, COUNT(*) FROM jobs GROUP BY decision").fetchall()}
            statuses = {r[0]: int(r[1]) for r in self.conn.execute(
                "SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()}
            sources = {r[0]: int(r[1]) for r in self.conn.execute(
                "SELECT source, COUNT(DISTINCT job_id) FROM job_links GROUP BY source ORDER BY COUNT(DISTINCT job_id) DESC"
            ).fetchall()}
            remote = int(self.conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE LOWER(location) LIKE '%remote%' "
                "OR LOWER(location) LIKE '%work from home%' OR LOWER(location) LIKE '%wfh%'").fetchone()[0])
            closed = int(self.conn.execute("SELECT COUNT(*) FROM jobs WHERE closed=1").fetchone()[0])
            fresh_24h = int(self.conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE posted_at>=? OR (posted_at IS NULL AND first_seen_at>=?)",
                (cut_24h, cut_24h)).fetchone()[0])
            fresh_7d = int(self.conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE posted_at>=? OR (posted_at IS NULL AND first_seen_at>=?)",
                (cut_7d, cut_7d)).fetchone()[0])
        return {
            "totalAll": total_all,
            "decisions": {"match": decisions.get("match", 0), "review": decisions.get("review", 0),
                          "rejected": decisions.get("rejected", 0)},
            "statuses": statuses,
            "sources": sources,
            "remote": remote,
            "closed": closed,
            "fresh24h": fresh_24h,
            "fresh7d": fresh_7d,
        }

    def recent_jobs(self, limit: int = 20) -> list[dict]:
        rows = self._q("SELECT * FROM jobs ORDER BY last_seen_at DESC, rowid DESC LIMIT ?", (limit,))
        return [self._job_row(r) for r in rows]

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

    # ---------- career-site watchlist ----------
    def _site_row(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(r["id"]),
            "url": r["url"],
            "label": r["label"] or "",
            "detectedAts": json.loads(r["detected_ats"] or "[]"),
            "lastScannedAt": r["last_scanned_at"],
            "lastJobCount": int(r["last_job_count"] or 0),
            "lastStatus": r["last_status"] or "pending",
            "enabled": bool(r["enabled"]),
            "createdAt": r["created_at"],
        }

    def list_career_sites(self) -> list[dict[str, Any]]:
        return [self._site_row(r) for r in self._q("SELECT * FROM career_sites ORDER BY id DESC")]

    def get_career_site(self, site_id: int) -> dict[str, Any] | None:
        rows = self._q("SELECT * FROM career_sites WHERE id=?", (site_id,))
        return self._site_row(rows[0]) if rows else None

    def upsert_career_site(self, url: str, label: str = "", detected_ats: list | None = None,
                           last_scanned_at: datetime | None = None, last_job_count: int = 0,
                           last_status: str = "pending") -> dict[str, Any]:
        now_s = iso(utcnow())
        scanned_s = iso(last_scanned_at) if last_scanned_at else None
        ats_json = json.dumps(detected_ats or [])
        with self.lock:
            self.conn.execute(
                """INSERT INTO career_sites(url,label,detected_ats,last_scanned_at,last_job_count,last_status,enabled,created_at)
                   VALUES(?,?,?,?,?,?,1,?)
                   ON CONFLICT(url) DO UPDATE SET
                     label=CASE WHEN excluded.label!='' THEN excluded.label ELSE career_sites.label END,
                     detected_ats=CASE WHEN excluded.detected_ats!='[]' THEN excluded.detected_ats ELSE career_sites.detected_ats END,
                     last_scanned_at=COALESCE(excluded.last_scanned_at, career_sites.last_scanned_at),
                     last_job_count=CASE WHEN excluded.last_scanned_at IS NOT NULL THEN excluded.last_job_count ELSE career_sites.last_job_count END,
                     last_status=CASE WHEN excluded.last_scanned_at IS NOT NULL THEN excluded.last_status ELSE career_sites.last_status END""",
                (url.strip(), label.strip(), ats_json, scanned_s, last_job_count, last_status, now_s),
            )
            r = self.conn.execute("SELECT * FROM career_sites WHERE url=?", (url.strip(),)).fetchone()
        return self._site_row(r)

    def delete_career_site(self, site_id: int) -> bool:
        return self._x("DELETE FROM career_sites WHERE id=?", (site_id,)).rowcount > 0

    # ---------- saved smart views ----------
    def _view_row(self, r: sqlite3.Row) -> dict[str, Any]:
        return {"id": int(r["id"]), "name": r["name"], "query": json.loads(r["query_json"] or "{}"),
                "createdAt": r["created_at"]}

    def list_saved_views(self) -> list[dict[str, Any]]:
        return [self._view_row(r) for r in self._q("SELECT * FROM saved_views ORDER BY id DESC")]

    def add_saved_view(self, name: str, query: dict[str, Any]) -> dict[str, Any]:
        now_s = iso(utcnow())
        cur = self._x("INSERT INTO saved_views(name,query_json,created_at) VALUES(?,?,?)",
                      (name.strip()[:80], json.dumps(query), now_s))
        r = self._q("SELECT * FROM saved_views WHERE id=?", (int(cur.lastrowid),))[0]
        return self._view_row(r)

    def delete_saved_view(self, view_id: int) -> bool:
        return self._x("DELETE FROM saved_views WHERE id=?", (view_id,)).rowcount > 0
