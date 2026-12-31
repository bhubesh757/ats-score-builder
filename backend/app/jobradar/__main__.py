"""Command line: run the pipeline once and print ranked jobs.

    uv run python -m app.jobradar run            # sources from saved settings (samples on by default)
    uv run python -m app.jobradar run --db x.db  # another database file
    uv run python -m app.jobradar jobs --decision match
"""
from __future__ import annotations

import argparse
import asyncio

from ..config import get_settings
from .runner import Runner
from .store import Store


def _print_jobs(store: Store, decision: str | None, limit: int) -> None:
    rows, total = store.list_jobs(decision=decision, page_size=limit)
    print(f"{'score':>5}  {'decision':<8}  {'title':<42}  {'company':<18}  sources / reason")
    for j in rows:
        src = ",".join(dict.fromkeys(link["source"] for link in j["links"]))
        why = j["reject_reason"] if j["decision"] == "rejected" else j["reason"]
        print(f"{j['score']:>5}  {j['decision']:<8}  {j['title'][:42]:<42}  {j['company'][:18]:<18}  {src} | {why[:90]}")
    print(f"({len(rows)} of {total} jobs)")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="jobradar")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the pipeline once and print ranked jobs")
    j = sub.add_parser("jobs", help="print stored jobs")
    for x in (r, j):
        x.add_argument("--db", default=None)
        x.add_argument("--decision", choices=["match", "review", "rejected"], default=None)
        x.add_argument("--limit", type=int, default=30)
    a = p.parse_args(argv)
    s = get_settings()
    store = Store(a.db or s.JOBRADAR_DB_PATH)
    if a.cmd == "run":
        runner = Runner(store, s)
        run_id = asyncio.run(runner.run_once("manual"))
        run = store.get_run(run_id)
        print(f"run #{run_id}: {run['status']}  fetched {run['fetched']}, new {run['new_jobs']}, matched {run['matched']}")
        for src in store.run_sources(run_id):
            print(f"  {src['source']:<10} {src['status']:<7} {src['fetched']:>4} jobs  {src['duration_ms']} ms  {src['error_text']}")
        for st in store.agent_steps(run_id):
            print(f"  agent {st['agent']:<12} model={st['model']:<16} {st['items_in']:>3} -> {st['items_out']:<3} "
                  f"llm={st['llm_calls']}  {st['note']}")
    _print_jobs(store, a.decision, a.limit)


if __name__ == "__main__":
    main()
