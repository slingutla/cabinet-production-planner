"""Tester study: three timed tasks, answers stored and graded in code.

Open the demo with ?tester=T1 (any short ID). The app shows one task at a
time; it records when the tester starts, which orders they open, and their
answer. Results: GET /api/study/results (JSON) or ?format=csv. If
CABINET_ADMIN_TOKEN is set, pass it as ?token=... to read results.
"""
from __future__ import annotations

import csv
import io
import os
from typing import Any, Callable

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import PlainTextResponse

TEAMS = ["Production planning", "Quality", "Materials planning", "Production scheduling",
         "Production supervision", "Shipping", "Customer service", "Nobody, it can ship", "Not sure"]
DECISIONS = ["Promise the ship date", "Do not promise", "Can't decide yet: information is missing", "Not sure"]
ORDERS = ["SO-100", "SO-101", "SO-102", "SO-103", "SO-104", "Not sure"]

TASKS = [
    {"id": "T1", "order_field": False,
     "prompt": "The truck for SO-104 leaves Friday. Can you promise the customer this shipment? "
               "If not, what is missing, and which team has to act next?",
     "expect": {"decision": "Can't decide yet: information is missing", "owner": "Production planning"}},
    {"id": "T2", "order_field": True,
     "prompt": "One order can only be released by the Quality team. Which order is it, and what should "
               "happen next?",
     "expect": {"order": "SO-103", "decision": "Do not promise", "owner": "Quality"}},
    {"id": "T3", "order_field": False, "update": True,
     "prompt": "SO-104's quality record has just arrived. Look at SO-104 again. Can you promise it now, "
               "what changed, and which team acts next?",
     "expect": {"decision": "Do not promise", "owner": "Quality"}},
]
TASK_IDS = [t["id"] for t in TASKS]


def grade(task: dict, answer: dict) -> dict:
    exp = task["expect"]
    marks = {k: answer.get(k) == v for k, v in exp.items()}
    return {"correct": all(marks.values()), "marks": marks}


def summarize(events: list[dict]) -> list[dict]:
    """One row per tester and task attempt: time to answer, orders opened, graded answer."""
    rows: list[dict] = []
    open_attempts: dict[tuple, dict] = {}
    by_id = {t["id"]: t for t in TASKS}
    for e in events:
        key = (e["tester"], e["task"])
        if e["kind"] == "start":
            open_attempts[key] = {"tester": e["tester"], "task": e["task"], "round": e["data"].get("round", 1),
                                  "started_at": e["at"], "orders_opened": [], "answer": None}
        elif e["kind"] == "view" and key in open_attempts:
            open_attempts[key]["orders_opened"].append(e["data"].get("order_id"))
        elif e["kind"] == "answer" and key in open_attempts:
            a = open_attempts.pop(key)
            g = grade(by_id[e["task"]], e["data"]) if e["task"] in by_id else {"correct": None, "marks": {}}
            rows.append({**a, "answer": e["data"], "seconds": round(e["at"] - a["started_at"], 1),
                         "correct": g["correct"], "marks": g["marks"],
                         "owner_correct": g["marks"].get("owner")})
    return rows


def router(get_store: Callable, reset: Callable[[], None], is_demo: Callable[[], bool]) -> APIRouter:
    r = APIRouter(prefix="/api/study")

    def check_token(token: str | None):
        want = os.environ.get("CABINET_ADMIN_TOKEN")
        if want and token != want:
            raise HTTPException(status_code=403, detail="Results need ?token=")

    @r.get("/tasks")
    def tasks() -> dict:
        return {"tasks": [{k: t[k] for k in ("id", "prompt", "order_field")} for t in TASKS],
                "teams": TEAMS, "decisions": DECISIONS, "orders": ORDERS}

    @r.post("/event")
    def event(body: dict[str, Any] = Body(...)) -> dict:
        tester, task, kind = (str(body.get(k, ""))[:40] for k in ("tester", "task", "kind"))
        if not tester or task not in TASK_IDS or kind not in {"start", "view", "answer"}:
            raise HTTPException(status_code=422, detail="tester, task (T1-T3) and kind (start|view|answer) needed")
        data = body.get("data") or {}
        if not isinstance(data, dict):
            raise HTTPException(status_code=422, detail="data must be an object")
        store = get_store()
        if kind == "start" and task == "T1" and is_demo():
            reset()  # every tester starts from the same five orders
        if kind == "start" and task == "T3":
            store.ingest_update("SO-104", "quality_holds", [{"id": "QH-104-DOOR", "status": "ACTIVE"}],
                                f"QE-STUDY-{tester}-{data.get('round', 1)}")
        store.add_study_event(tester, task, kind, {k: str(v)[:500] for k, v in data.items()})
        return {"ok": True}

    @r.get("/results")
    def results(token: str | None = None, format: str = "json"):
        check_token(token)
        rows = summarize(get_store().study_events())
        if format != "csv":
            return {"rows": rows}
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["tester", "round", "task", "seconds", "correct", "owner_correct", "orders_opened",
                    "decision", "owner", "order", "note"])
        for x in rows:
            a = x["answer"] or {}
            w.writerow([x["tester"], x["round"], x["task"], x["seconds"], x["correct"], x["owner_correct"],
                        " ".join(o for o in x["orders_opened"] if o), a.get("decision"), a.get("owner"),
                        a.get("order"), a.get("note")])
        return PlainTextResponse(out.getvalue(), media_type="text/csv")

    return r
