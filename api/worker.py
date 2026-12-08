"""Worker: drafts handoffs for queued jobs and records what changed.

    python -m api.worker                 # keep polling (Ctrl+C to stop)
    python -m api.worker --once          # process what's queued, then exit
    python -m api.worker --drafter rules # no Claude calls, no cost

A case whose evidence is missing a source goes to WAITING_FOR_DATA. When an
update for that source arrives, its job resumes the case. If this process is
killed mid-job, the job's lease expires and the next worker picks it up; the
handoff for that update is still written exactly once.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.env import load_env  # noqa: E402
from cabinet_agent import assess  # noqa: E402
from api import handoff_agent  # noqa: E402
from api.store import SOURCE_KEYS, Store  # noqa: E402

REC_TEXT = {"DO_NOT_PROMISE": "Do not promise", "DECISION_OPEN": "Decision open",
            "NO_BLOCKER_UNDER_RULES": "No blocker under rules"}
STATUS_TEXT = {"AT_RISK": "At risk", "NEEDS_DATA": "Needs data", "NO_FLAG": "No flag"}
SOURCE_TEXT = {"sales_order": "Sales order", "shipment_plan": "Shipment plan",
               "material_allocation": "Material allocation", "work_order_routing": "Work order routing",
               "quality_holds": "Quality holds"}
TOOL_SOURCE = {"get_sales_order": "sales_order", "get_shipment_plan": "shipment_plan",
               "get_allocated_material": "material_allocation",
               "get_work_order_operations": "work_order_routing", "get_quality_holds": "quality_holds"}


def source_state(adapter, order_id) -> dict[str, str]:
    order = adapter.orders[order_id]
    return {sid: ("missing" if order.get(key) is None else "read") for sid, key in SOURCE_KEYS.items()}


def _items(evidence: list[dict]) -> dict[tuple, dict]:
    # Evidence IDs renumber between runs, so compare by what the item says.
    return {(e["code"], e["source"]): e for e in evidence}


def what_changed(prev: dict | None, new: dict, event: dict | None) -> dict:
    """Code-computed comparison of two handoff versions. Claude does not write this."""
    lines: list[str] = []
    if event:
        lines.append(f"{SOURCE_TEXT.get(event['source'], event['source'])} update received "
                     f"(event {event['event_id']}).")
    if prev is None:
        return {"first_version": True, "lines": lines or ["First handoff for this order."]}
    if prev["rules_status"] != new["rules_status"]:
        lines.append(f"Rule result: {STATUS_TEXT[prev['rules_status']]} → {STATUS_TEXT[new['rules_status']]}.")
    pr, nr = prev["handoff"]["recommendation"], new["handoff"]["recommendation"]
    if pr != nr:
        lines.append(f"Recommendation: {REC_TEXT[pr]} → {REC_TEXT[nr]}.")
    po, no = prev["handoff"].get("next_owner"), new["handoff"].get("next_owner")
    if po != no:
        lines.append(f"Next owner: {po} → {no}.")
    for sid, state in new["sources"].items():
        if prev["sources"].get(sid) != state:
            lines.append(f"{SOURCE_TEXT[sid]}: {prev['sources'].get(sid, 'unknown')} → {state}.")
    old_items, new_items = _items(prev["evidence"]), _items(new["evidence"])
    for k in old_items.keys() - new_items.keys():
        lines.append(f"Resolved: {old_items[k]['source']}: {old_items[k]['detail']}")
    for k in new_items.keys() - old_items.keys():
        lines.append(f"New: {new_items[k]['source']}: {new_items[k]['detail']}")
    if len(lines) <= (1 if event else 0):
        lines.append("No change to the decision, owner or evidence.")
    return {"first_version": False, "lines": lines,
            "decision_changed": pr != nr, "owner_changed": po != no}


def daily_limit_from_env() -> int | None:
    raw = os.environ.get("CABINET_CLAUDE_DAILY_LIMIT", "").strip()
    return int(raw) if raw else None


def make_drafter(kind: str, client: Any = None, store: Store | None = None,
                 daily_limit: int | None = None) -> Callable:
    """Returns draft(adapter, order_id) -> (handoff, run_or_None, drafter_name)."""
    def rules(adapter, order_id):
        return handoff_agent.rules_only_handoff(adapter, order_id), None, "rules"

    def claude(adapter, order_id):
        if store is not None and not store.take_claude_run(daily_limit):
            return (handoff_agent.rules_only_handoff(adapter, order_id), None,
                    "rules (daily Claude limit reached)")
        run = handoff_agent.run_handoff(adapter, order_id, client=client)
        if run["outcome"] == "ACCEPTED":
            return run["handoff"], run, f"claude:{run['model']}"
        # Guardrails rejected it or the model was unavailable: fall back, but keep the run for audit.
        return handoff_agent.rules_only_handoff(adapter, order_id), run, "rules (Claude draft not accepted)"

    return claude if kind == "claude" else rules


def resolve_drafter_kind(requested: str) -> str:
    if requested != "auto":
        return requested
    status = load_env()
    return "claude" if status["key_source"] else "rules"


class Worker:
    def __init__(self, store: Store, base_snapshot: dict, drafter: Callable, name: str | None = None,
                 clock: Callable[[], float] = time.time, slow: float = 0):
        self.store, self.base, self.draft = store, base_snapshot, drafter
        self.slow = slow
        self.name = name or f"{socket.gethostname()}:{os.getpid()}"
        self.clock = clock

    def run_job(self, job: dict) -> dict:
        adapter = self.store.adapter(self.base)
        order_id = job["order_id"]
        result = assess(adapter, order_id)
        handoff, run, drafter = self.draft(adapter, order_id)
        if self.slow:  # demo only: widen the window in which you can kill the worker mid-job
            time.sleep(self.slow)
        sources = source_state(adapter, order_id)
        new = {"rules_status": result["status"], "handoff": handoff, "sources": sources,
               "evidence": result["evidence"]}
        prev_row = self.store.latest_handoff(order_id)
        prev = None
        if prev_row:
            prev = {k: prev_row[k] for k in ("rules_status", "handoff", "sources", "evidence")}
        event = None
        if job["trigger"].startswith("update:"):
            event = self.store.event(job["trigger"][len("update:"):])
        changes = what_changed(prev, new, event)
        missing = [s for s, v in sources.items() if v == "missing"]
        state = "WAITING_FOR_DATA" if missing else "OPEN"
        written = self.store.complete_job(job, {"drafter": drafter, "rules_status": result["status"],
                                                "handoff": handoff, "changes": changes,
                                                "run": {"claude": run, "rules_only":
                                                        handoff_agent.rules_only_handoff(adapter, order_id)},
                                                "sources": sources, "evidence": result["evidence"]},
                                          state, missing, now=self.clock())
        return {"job_id": job["job_id"], "order_id": order_id, "trigger": job["trigger"],
                "state": state, "waiting_on": missing, **written, "changes": changes["lines"]}

    def process_one(self) -> dict | None:
        job = self.store.claim_job(self.name, now=self.clock())
        if job is None:
            return None
        try:
            return self.run_job(job)
        except Exception as exc:  # keep the queue moving; the job retries up to 3 times
            self.store.fail_job(job, f"{type(exc).__name__}: {exc}")
            return {"job_id": job["job_id"], "order_id": job["order_id"], "error": str(exc)}

    def drain(self) -> list[dict]:
        done = []
        while (r := self.process_one()) is not None:
            done.append(r)
        return done


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from api.planner_view import load_snapshot
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--once", action="store_true")
    p.add_argument("--drafter", choices=["auto", "claude", "rules"], default="auto",
                   help="auto = Claude if credentials are found, else rules")
    p.add_argument("--poll", type=float, default=2.0)
    p.add_argument("--slow", type=float, default=0, help="demo: pause N seconds inside each job")
    args = p.parse_args()
    snapshot = load_snapshot(Path(os.environ.get("CABINET_SNAPSHOT", ROOT / "demo_snapshot.json")))
    kind = resolve_drafter_kind(args.drafter)
    worker = Worker(Store(base_snapshot=snapshot), snapshot, make_drafter(kind), slow=args.slow)
    print(f"Worker {worker.name} using {kind} drafter, db {worker.store.path}")
    try:
        while True:
            for r in worker.drain():
                print(json.dumps(r))
            if args.once:
                break
            time.sleep(args.poll)
    except KeyboardInterrupt:
        print("Stopped. Unfinished jobs will be picked up by the next worker.")


if __name__ == "__main__":
    main()
