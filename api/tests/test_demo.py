"""Days 9-14: demo mode, Claude daily cap, tester study recording."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from api import main
from api.store import Store
from api.worker import Worker, make_drafter

ROOT = Path(__file__).resolve().parents[2]
SNAP = json.loads((ROOT / "demo_snapshot.json").read_text())


def test_claude_daily_cap_falls_back_to_rules(tmp_path):
    store = Store(tmp_path / "cap.db", SNAP)
    calls = []

    class Client:  # would fail loudly if called past the cap
        def __init__(self):
            from types import SimpleNamespace as NS
            self.beta = NS(messages=NS(create=lambda **k: calls.append(k) or (_ for _ in ()).throw(RuntimeError("called"))))

    w = Worker(store, SNAP, make_drafter("claude", client=Client(), store=store, daily_limit=0), name="w")
    store.enqueue("SO-104", "initial")
    [r] = w.drain()
    assert "error" not in r and calls == []
    assert store.latest_handoff("SO-104")["drafter"] == "rules (daily Claude limit reached)"


def test_take_claude_run_counts_per_day(tmp_path):
    store = Store(tmp_path / "cap.db", SNAP)
    assert [store.take_claude_run(2) for _ in range(3)] == [True, True, False]
    assert store.claude_runs_today() == 2


def test_demo_defaults_to_rules_and_reset(monkeypatch):
    monkeypatch.delenv("CABINET_DRAFTER", raising=False)
    monkeypatch.setattr(main, "DEMO", True)
    api = TestClient(main.app)
    assert api.get("/api/health").json()["drafter"] == "rules"
    api.post("/api/orders/SO-104/updates", json={"source": "quality_holds", "record": []})
    main.make_worker().drain()
    assert api.post("/api/demo/reset").json() == {"ok": True}
    main.make_worker().drain()
    assert api.get("/api/orders/SO-104").json()["status"] == "NEEDS_DATA"
    monkeypatch.setattr(main, "DEMO", False)
    assert api.post("/api/demo/reset").status_code == 403


def test_study_records_time_views_and_grades_answers(monkeypatch):
    monkeypatch.setattr(main, "DEMO", True)
    api = TestClient(main.app)
    t = {"tester": "P1"}
    now = {"t": 100.0}
    import api.store as store_mod
    monkeypatch.setattr(store_mod.time, "time", lambda: now["t"])

    def at(t_):
        now["t"] = t_
    api.post("/api/study/event", json={**t, "task": "T1", "kind": "start"})
    at(104.0)
    api.post("/api/study/event", json={**t, "task": "T1", "kind": "view", "data": {"order_id": "SO-104"}})
    at(130.5)
    api.post("/api/study/event", json={**t, "task": "T1", "kind": "answer", "data": {
        "decision": "Can't decide yet: information is missing", "owner": "Production planning"}})
    at(200.0)
    api.post("/api/study/event", json={**t, "task": "T2", "kind": "start"})
    at(241.0)
    api.post("/api/study/event", json={**t, "task": "T2", "kind": "answer", "data": {
        "order": "SO-103", "decision": "Do not promise", "owner": "Production planning"}})
    api.post("/api/study/event", json={**t, "task": "T3", "kind": "start"})
    rows = api.get("/api/study/results").json()["rows"]
    assert [(r["task"], r["seconds"], r["correct"], r["owner_correct"]) for r in rows] == [
        ("T1", 30.5, True, True), ("T2", 41.0, False, False)]
    assert rows[0]["orders_opened"] == ["SO-104"]
    # Starting T3 delivered the quality update for SO-104.
    assert any(j["trigger"].startswith("update:QE-STUDY-P1") for j in main.store().jobs("SO-104"))
    csv_text = api.get("/api/study/results?format=csv").text
    assert csv_text.splitlines()[0].startswith("tester,round,task,seconds")
    assert api.post("/api/study/event", json={**t, "task": "T9", "kind": "start"}).status_code == 422


def test_results_can_be_token_protected(monkeypatch):
    monkeypatch.setenv("CABINET_ADMIN_TOKEN", "s3cret")
    api = TestClient(main.app)
    assert api.get("/api/study/results").status_code == 403
    assert api.get("/api/study/results?token=s3cret").status_code == 200
