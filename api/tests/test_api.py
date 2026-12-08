"""API tests for the planner queue. Run from the project root: python -m pytest api/tests -q"""
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import main

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "demo_snapshot.json").read_text())


@pytest.fixture
def client():
    return TestClient(main.app)


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """Write a modified snapshot and point the API at it."""
    def write(data):
        path = tmp_path / "snap.json"
        path.write_text(json.dumps(data))
        monkeypatch.setenv("CABINET_SNAPSHOT", str(path))
        return path
    return write


def test_queue_lists_five_orders_with_rules_status(client):
    body = client.get("/api/queue").json()
    assert body["as_of"] == "2026-12-04"
    got = {r["order_id"]: r["status"] for r in body["orders"]}
    assert got == {"SO-100": "NO_FLAG", "SO-101": "AT_RISK", "SO-102": "AT_RISK",
                   "SO-103": "AT_RISK", "SO-104": "NEEDS_DATA"}


def test_queue_sorted_risk_then_needs_data_then_clear(client):
    statuses = [r["status"] for r in client.get("/api/queue").json()["orders"]]
    assert statuses == sorted(statuses, key=["AT_RISK", "NEEDS_DATA", "NO_FLAG"].index)


def test_every_row_has_ship_dates_blocker_and_owner(client):
    for row in client.get("/api/queue").json()["orders"]:
        assert row["promise_ship"] and row["pack_by"] and row["planned_ship"]
        if row["status"] == "NO_FLAG":
            assert row["blocker"] is None and row["next_owner"] is None
        else:
            assert row["blocker"]["source"] and row["next_owner"]


def test_so104_explains_missing_quality_record(client):
    v = client.get("/api/orders/SO-104").json()
    assert v["status"] == "NEEDS_DATA"
    assert v["decision"] == "Decision open: evidence missing"
    assert v["blocker"]["code"] == "DATA_GAP"
    assert v["blocker"]["source"] == "Quality system"
    assert v["next_owner"] == "Production planning"
    quality = next(s for s in v["sources"] if s["tool"] == "get_quality_holds")
    assert quality["result"] == "missing" and quality["record"] is None
    assert quality["evidence_ids"] == [v["blocker"]["id"]]
    assert all(s["result"] == "read" for s in v["sources"] if s["tool"] != "get_quality_holds")
    assert "missing is not the same as no holds" in v["summary"]


def test_so103_names_the_hold_and_quality_owner(client):
    v = client.get("/api/orders/SO-103").json()
    assert v["blocker"]["source"] == "Quality hold QH-103-FINISH"
    assert v["next_owner"] == "Quality"


def test_no_flag_order_is_not_called_a_guarantee(client):
    v = client.get("/api/orders/SO-100").json()
    assert v["status"] == "NO_FLAG"
    assert "not a guarantee" in v["summary"]


def test_confirmed_risk_outranks_data_gap_for_next_owner(client, snapshot):
    d = copy.deepcopy(DATA)
    del d["orders"]["SO-101"]["holds"]
    snapshot(d)
    v = client.get("/api/orders/SO-101").json()
    assert v["status"] == "AT_RISK"
    assert v["blocker"]["code"] == "MATERIAL_SHORT"
    assert v["next_owner"] == "Materials planning"
    assert v["other_owners"] == ["Production planning"]


def test_quality_record_arriving_changes_the_answer(client, snapshot):
    # The record that was missing arrives with no holds: SO-104 should clear.
    d = copy.deepcopy(DATA)
    d["orders"]["SO-104"]["holds"] = []
    snapshot(d)
    assert client.get("/api/orders/SO-104").json()["status"] == "NO_FLAG"
    # ...or it arrives with an active hold: now Quality owns it.
    d["orders"]["SO-104"]["holds"] = [{"id": "QH-104-DOOR", "status": "ACTIVE"}]
    snapshot(d)
    v = client.get("/api/orders/SO-104").json()
    assert (v["status"], v["next_owner"]) == ("AT_RISK", "Quality")


def test_unknown_order_is_404(client):
    assert client.get("/api/orders/SO-999").status_code == 404


def test_api_is_read_only(client):
    before = (ROOT / "demo_snapshot.json").read_bytes()
    client.get("/api/queue")
    for oid in DATA["orders"]:
        client.get(f"/api/orders/{oid}")
    assert (ROOT / "demo_snapshot.json").read_bytes() == before
    assert client.post("/api/queue").status_code == 405
