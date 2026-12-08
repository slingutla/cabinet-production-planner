"""Days 6-8: SQLite run state, waiting for data, restart recovery, idempotent updates."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from api import main
from api.store import LEASE_SECONDS, Store
from api.worker import Worker, make_drafter

ROOT = Path(__file__).resolve().parents[2]
SNAP = json.loads((ROOT / "demo_snapshot.json").read_text())
HOLD = [{"id": "QH-104-DOOR", "status": "ACTIVE"}]


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def setup(tmp_path, clock=None):
    store = Store(tmp_path / "runs.db", SNAP)
    clock = clock or Clock()
    worker = Worker(store, SNAP, make_drafter("rules"), name="w1", clock=clock)
    return store, worker, clock


def test_missing_quality_record_puts_case_in_waiting(tmp_path):
    store, worker, _ = setup(tmp_path)
    store.enqueue("SO-104", "initial")
    [r] = worker.drain()
    assert (r["state"], r["waiting_on"], r["version"]) == ("WAITING_FOR_DATA", ["quality_holds"], 1)
    assert store.case("SO-104")["state"] == "WAITING_FOR_DATA"


def test_update_resumes_case_with_explained_revision(tmp_path):
    store, worker, _ = setup(tmp_path)
    store.enqueue("SO-104", "initial")
    worker.drain()
    assert store.ingest_update("SO-104", "quality_holds", HOLD, "QE-1")["status"] == "accepted"
    [r] = worker.drain()
    assert r["state"] == "OPEN" and r["version"] == 2
    v2 = store.latest_handoff("SO-104")
    assert v2["trigger"] == "update:QE-1"
    assert v2["changes"]["lines"] == [
        "Quality holds update received (event QE-1).",
        "Rule result: Needs data → At risk.",
        "Recommendation: Decision open → Do not promise.",
        "Next owner: Production planning → Quality.",
        "Quality holds: missing → read.",
        "Resolved: Quality system: No quality feed supplied; missing is not the same as no holds.",
        "New: Quality hold QH-104-DOOR: Active hold blocks shipment.",
    ]


def test_replaying_the_same_update_gives_one_revision(tmp_path):
    store, worker, _ = setup(tmp_path)
    store.enqueue("SO-104", "initial")
    worker.drain()
    first = store.ingest_update("SO-104", "quality_holds", [], "QE-2")
    again = store.ingest_update("SO-104", "quality_holds", [], "QE-2")
    same_payload_new_id = store.ingest_update("SO-104", "quality_holds", [], "QE-2-resent")
    assert first["status"] == "accepted"
    assert again["status"] == same_payload_new_id["status"] == "duplicate"
    worker.drain()
    assert [v["version"] for v in store.handoffs("SO-104")] == [1, 2]
    assert "Recommendation: Decision open → No blocker under rules." in store.latest_handoff("SO-104")["changes"]["lines"]


def test_worker_killed_mid_job_is_resumed_by_next_worker(tmp_path):
    store, _, clock = setup(tmp_path)
    store.enqueue("SO-104", "initial")
    Worker(store, SNAP, make_drafter("rules"), name="w0", clock=clock).drain()
    store.ingest_update("SO-104", "quality_holds", HOLD, "QE-3")
    dead = store.claim_job("worker-that-dies", now=clock())  # claimed, then the process is killed
    assert dead["trigger"] == "update:QE-3"
    # A fresh worker before the lease expires does not steal the job...
    early = Worker(store, SNAP, make_drafter("rules"), name="w2", clock=clock)
    assert early.drain() == []
    # ...after the lease expires it takes over and finishes.
    clock.t += LEASE_SECONDS + 1
    [r] = early.drain()
    assert r["trigger"] == "update:QE-3" and r["written"] is True and r["version"] == 2
    assert store.job(dead["job_id"])["attempts"] == 2
    # If the "dead" worker wakes up and finishes anyway, no duplicate version is written.
    late = Worker(store, SNAP, make_drafter("rules"), name="worker-that-dies", clock=clock).run_job(dead)
    assert late["written"] is False and late["version"] == 2
    assert len(store.handoffs("SO-104")) == 2


def test_state_survives_reopening_the_database(tmp_path):
    store, worker, _ = setup(tmp_path)
    store.enqueue("SO-104", "initial")
    worker.drain()
    store.ingest_update("SO-104", "quality_holds", HOLD, "QE-4")  # queued, not yet processed
    reopened = Store(tmp_path / "runs.db", SNAP)                 # "server restart"
    assert reopened.case("SO-104")["state"] == "WAITING_FOR_DATA"
    assert [j["status"] for j in reopened.jobs("SO-104")] == ["done", "queued"]
    Worker(reopened, SNAP, make_drafter("rules"), name="w3").drain()
    assert reopened.case("SO-104")["state"] == "OPEN"


def test_failing_draft_retries_then_marks_failed(tmp_path):
    store, _, clock = setup(tmp_path)
    def boom(adapter, order_id):
        raise RuntimeError("model timeout")
    w = Worker(store, SNAP, boom, name="w4", clock=clock)
    store.enqueue("SO-104", "initial")
    results = w.drain()
    assert len(results) == 3 and all("error" in r for r in results)
    assert store.jobs("SO-104")[0]["status"] == "failed"
    assert store.handoffs("SO-104") == []


def test_api_update_flow_and_queue_reflects_update(tmp_path):
    api = TestClient(main.app)
    api.post("/api/orders/SO-104/handoff")
    main.make_worker().drain()
    row = next(r for r in api.get("/api/queue").json()["orders"] if r["order_id"] == "SO-104")
    assert row["status"] == "NEEDS_DATA" and row["case"]["state"] == "WAITING_FOR_DATA"
    body = {"source": "quality_holds", "record": HOLD, "event_id": "QE-API-1"}
    assert api.post("/api/orders/SO-104/updates", json=body).json()["status"] == "accepted"
    assert api.post("/api/orders/SO-104/updates", json=body).json()["status"] == "duplicate"
    main.make_worker().drain()
    hist = api.get("/api/orders/SO-104/handoff").json()
    assert [v["version"] for v in hist["versions"]] == [1, 2]
    assert hist["latest"]["handoff"]["next_owner"] == "Quality"
    assert api.get("/api/orders/SO-104").json()["status"] == "AT_RISK"
    assert api.post("/api/orders/SO-104/updates", json={"source": "nope", "record": []}).status_code == 422
