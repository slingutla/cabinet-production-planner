"""FastAPI service for the planner queue.

Reads the base snapshot plus any record updates stored in SQLite. Writes only
to its own SQLite run-state file (handoff versions, updates, jobs); never to
the snapshot or any source system.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.env import describe, load_env  # noqa: E402

ENV_STATUS = load_env()  # picks up ANTHROPIC_API_KEY from .env before anything reads it
print(describe(ENV_STATUS))

from cabinet_agent import SnapshotAdapter  # noqa: E402
from api.planner_view import load_snapshot, order_view, queue  # noqa: E402
from api import handoff_agent  # noqa: E402
from api.store import SOURCE_KEYS, Store, db_path  # noqa: E402
from api.worker import Worker, daily_limit_from_env, make_drafter, resolve_drafter_kind  # noqa: E402
from api import study  # noqa: E402

DEMO = os.environ.get("CABINET_DEMO", "0") == "1"

DEFAULT_SNAPSHOT = ROOT / "demo_snapshot.json"
WEB_DIST = ROOT / "web" / "dist"
# Tests swap this for a scripted fake; None means a real anthropic.Anthropic() when Claude is used.
CLAUDE_CLIENT = None
_stores: dict[Path, Store] = {}


def snapshot_path() -> Path:
    return Path(os.environ.get("CABINET_SNAPSHOT", DEFAULT_SNAPSHOT))


def base_snapshot() -> dict:
    return load_snapshot(snapshot_path())


def store() -> Store:
    path = db_path()
    if path not in _stores:
        _stores[path] = Store(path)
    return _stores[path]


def adapter() -> SnapshotAdapter:
    # Re-read on each request: base snapshot + stored updates.
    return store().adapter(base_snapshot())


def drafter_kind() -> str:
    if CLAUDE_CLIENT is not None:
        return "claude"
    # The public demo defaults to rules so a shared link can't spend the API key.
    return resolve_drafter_kind(os.environ.get("CABINET_DRAFTER", "rules" if DEMO else "auto"))


def make_worker(name: str | None = None) -> Worker:
    snap = base_snapshot()
    drafter = make_drafter(drafter_kind(), client=CLAUDE_CLIENT, store=store(), daily_limit=daily_limit_from_env())
    return Worker(store(), snap, drafter, name=name)


def _worker_loop(stop: threading.Event) -> None:
    worker = make_worker(name=f"api-inprocess:{os.getpid()}")
    while not stop.is_set():
        try:
            worker.drain()
        except Exception as exc:  # never kill the API because a draft failed
            print(f"Worker error: {exc}")
        stop.wait(1.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop = threading.Event()
    thread = None
    snap = base_snapshot()
    for order_id in snap["orders"]:  # first handoff per order, once per database
        store().enqueue(order_id, "initial")
    if os.environ.get("CABINET_INPROCESS_WORKER", "1") != "0":
        thread = threading.Thread(target=_worker_loop, args=(stop,), daemon=True)
        thread.start()
    yield
    stop.set()
    if thread:
        thread.join(timeout=5)


app = FastAPI(title="Cabinet production planner", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def claude_configured() -> bool:
    return bool(load_env()["key_source"])


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "snapshot": snapshot_path().name, "db": str(store().path.name),
            "drafter": drafter_kind(), "demo": DEMO,
            "claude_runs_today": store().claude_runs_today(), "claude_daily_limit": daily_limit_from_env(),
            "claude": {"configured": CLAUDE_CLIENT is not None or claude_configured(),
                       "model": handoff_agent.MODEL}}


@app.get("/api/queue")
def get_queue() -> dict:
    a = adapter()
    rows = queue(a)
    for r in rows:
        r["case"] = store().case(r["order_id"])
    return {"as_of": a.as_of.isoformat(), "orders": rows}


@app.get("/api/orders/{order_id}")
def get_order(order_id: str) -> dict:
    a = adapter()
    if order_id not in a.orders:
        raise HTTPException(status_code=404, detail=f"Unknown order {order_id}")
    view = order_view(a, order_id)
    view["case"] = store().case(order_id)
    return view


def _history(order_id: str) -> dict:
    versions = store().handoffs(order_id)
    pending = [j for j in store().jobs(order_id) if j["status"] in ("queued", "running")]
    return {"order_id": order_id, "case": store().case(order_id),
            "pending_jobs": len(pending), "drafter": drafter_kind(),
            "latest": versions[-1] if versions else None,
            "versions": [{k: v[k] for k in ("version", "trigger", "created_at", "drafter", "rules_status",
                                             "changes")} | {"recommendation": v["handoff"]["recommendation"]}
                         for v in versions]}


@app.get("/api/orders/{order_id}/handoff")
def get_handoff(order_id: str) -> dict:
    if order_id not in base_snapshot()["orders"]:
        raise HTTPException(status_code=404, detail=f"Unknown order {order_id}")
    return _history(order_id)


@app.post("/api/orders/{order_id}/handoff", status_code=202)
def request_handoff(order_id: str) -> dict:
    """Queue a fresh draft. The worker writes it as a new version; poll GET for it."""
    if order_id not in base_snapshot()["orders"]:
        raise HTTPException(status_code=404, detail=f"Unknown order {order_id}")
    store().enqueue(order_id, f"manual:{time.time():.6f}")
    return _history(order_id)


@app.post("/api/orders/{order_id}/updates", status_code=202)
def post_update(order_id: str, body: dict[str, Any] = Body(...)) -> dict:
    """Simulate a record arriving from a source system, e.g. the quality feed.

    Body: {"source": "quality_holds", "record": [...], "event_id": "optional"}.
    Sending the same update again is acknowledged as a duplicate and drafts nothing.
    """
    if order_id not in base_snapshot()["orders"]:
        raise HTTPException(status_code=404, detail=f"Unknown order {order_id}")
    source = body.get("source")
    if source not in SOURCE_KEYS:
        raise HTTPException(status_code=422, detail=f"source must be one of {sorted(SOURCE_KEYS)}")
    if "record" not in body:
        raise HTTPException(status_code=422, detail="record is required")
    result = store().ingest_update(order_id, source, body["record"], body.get("event_id"))
    return result | {"history": _history(order_id)}


def reset_run_state() -> None:
    store().reset()
    for order_id in base_snapshot()["orders"]:
        store().enqueue(order_id, "initial")


@app.post("/api/demo/reset")
def demo_reset() -> dict:
    """Start the next tester from the original five orders. Demo mode only."""
    if not DEMO:
        raise HTTPException(status_code=403, detail="Reset is only available with CABINET_DEMO=1")
    reset_run_state()
    return {"ok": True}


app.include_router(study.router(lambda: store(), reset_run_state, lambda: DEMO))


# Serve the built React app (web/dist) when it exists, so one process runs the demo.
if WEB_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404)
        return FileResponse(WEB_DIST / "index.html")
