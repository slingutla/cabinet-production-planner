"""Handoff agent tests with a scripted stand-in for the Claude client (no network, no cost)."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from cabinet_agent import SnapshotAdapter
from api import handoff_agent as ha, main
from api.eval_cases import CASES

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "demo_snapshot.json").read_text())


def tool(name, _id, **inp):
    return NS(type="tool_use", id=_id, name=name, input=inp)


def turn(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop, usage=NS(input_tokens=100, output_tokens=50))


class ScriptedClient:
    """Mimics client.beta.messages.create and records every request."""
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.turns.pop(0)


def good_so104(_id="s1"):
    return tool("submit_handoff", _id, recommendation="DECISION_OPEN",
                headline="SO-104 can't be promised yet: the quality feed for this order never arrived.",
                findings=[{"statement": "No quality record was received, so holds are unknown.",
                           "cites": ["quality_holds", "E1"]}],
                next_owner="Production planning",
                next_step="Get the quality record for WO-104 before confirming Friday's truck.",
                what_would_change_this="A quality record with no active holds would clear it.")


def inspect_so104():
    return turn(tool("get_quality_holds", "t1", order_id="SO-104"),
                tool("run_rule_checks", "t2", order_id="SO-104"))


def run(turns, order="SO-104", data=DATA):
    client = ScriptedClient(turns)
    return ha.run_handoff(SnapshotAdapter(data), order, client=client), client


def test_so104_handoff_accepted_and_leaves_decision_open():
    result, client = run([inspect_so104(), turn(good_so104())])
    assert result["outcome"] == "ACCEPTED"
    assert result["handoff"]["recommendation"] == "DECISION_OPEN"
    assert result["sources"] == {"quality_holds": "missing"}
    assert result["rules_status"] == "NEEDS_DATA"
    assert [t["tool"] for t in result["trace"]] == ["get_quality_holds", "run_rule_checks"]
    # The missing record is reported to Claude as missing, not as an empty list.
    tool_results = client.requests[1]["messages"][2]["content"]
    assert json.loads(tool_results[0]["content"])["status"] == "missing"


def test_request_shape_read_only_tools_and_model():
    _, client = run([inspect_so104(), turn(good_so104())])
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert all(t["strict"] for t in req["tools"])
    assert {t["name"] for t in req["tools"]} == set(ha.RECORD_TOOLS) | {"run_rule_checks", "submit_handoff"}
    assert "tool_choice" not in req and "thinking" not in req
    assert req["fallbacks"] == "default"


def test_bad_draft_is_sent_back_and_repaired():
    bad = tool("submit_handoff", "s0", recommendation="NO_BLOCKER_UNDER_RULES", headline="Looks fine.",
               findings=[{"statement": "Truck is booked.", "cites": ["shipment_plan"]}],
               next_owner="Shipping", next_step="Ship it.", what_would_change_this="")
    result, client = run([inspect_so104(), turn(bad), turn(good_so104("s1"))])
    assert result["outcome"] == "ACCEPTED" and result["repairs"] == 1
    problems = " ".join(result["attempts"][0]["problems"])
    assert "less cautious than the rule result NEEDS_DATA" in problems
    assert "'shipment_plan', which was never read" in problems
    assert "missing source 'quality_holds'" in problems
    assert "next_owner 'Shipping'" in problems
    rejection = client.requests[2]["messages"][-1]["content"][0]
    assert rejection["is_error"] is True and rejection["content"].startswith("Not accepted")


def test_repeated_bad_drafts_end_rejected():
    bad = lambda i: tool("submit_handoff", f"s{i}", recommendation="NO_BLOCKER_UNDER_RULES", headline="ok",
                         findings=[], next_owner="None", next_step="", what_would_change_this="")
    result, _ = run([inspect_so104()] + [turn(bad(i)) for i in range(ha.MAX_REPAIRS + 1)])
    assert result["outcome"] == "REJECTED"
    assert len(result["attempts"]) == ha.MAX_REPAIRS + 1


def test_at_risk_order_cannot_be_softened_to_decision_open():
    state = ha.RunState("SO-103")
    ha.execute_tool(SnapshotAdapter(DATA), state, "run_rule_checks", {"order_id": "SO-103"})
    problems = ha.validate_handoff({"recommendation": "DECISION_OPEN",
                                    "findings": [{"statement": "Hold", "cites": ["E1"]}],
                                    "next_owner": "Quality"}, state)
    assert any("less cautious" in p for p in problems)


def test_submit_before_rule_checks_is_refused():
    assert ha.validate_handoff({"recommendation": "DECISION_OPEN"}, ha.RunState("SO-104")) == [
        "Run run_rule_checks before submitting."]


def test_other_orders_are_out_of_scope():
    state = ha.RunState("SO-104")
    content, is_error = ha.execute_tool(SnapshotAdapter(DATA), state, "get_sales_order", {"order_id": "SO-101"})
    assert is_error and "SO-104 only" in content


def test_refusal_is_reported_not_retried():
    result, client = run([turn(stop="refusal")])
    assert result["outcome"] == "UNAVAILABLE" and len(client.requests) == 1


def test_rules_only_baseline_matches_labels():
    for case in CASES:
        h = ha.rules_only_handoff(SnapshotAdapter(case["snapshot"]), case["order_id"])
        assert h["next_owner"] == case["owner"], case["id"]
        assert (h["recommendation"] == "NO_BLOCKER_UNDER_RULES") == (not case["blocked"]), case["id"]


@pytest.fixture
def api(monkeypatch):
    yield TestClient(main.app)
    monkeypatch.setattr(main, "CLAUDE_CLIENT", None)


def test_handoff_endpoint_queues_and_worker_writes_version(api, monkeypatch):
    monkeypatch.setattr(main, "CLAUDE_CLIENT", ScriptedClient([inspect_so104(), turn(good_so104())]))
    assert api.get("/api/orders/SO-104/handoff").json()["latest"] is None
    queued = api.post("/api/orders/SO-104/handoff")
    assert queued.status_code == 202 and queued.json()["pending_jobs"] == 1
    main.make_worker().drain()
    body = api.get("/api/orders/SO-104/handoff").json()
    latest = body["latest"]
    assert latest["drafter"] == "claude:claude-opus-5-5"
    assert latest["handoff"]["recommendation"] == "DECISION_OPEN"
    assert latest["run"]["claude"]["outcome"] == "ACCEPTED"
    assert latest["run"]["rules_only"]["recommendation"] == "DECISION_OPEN"
    assert body["case"] == {**body["case"], "state": "WAITING_FOR_DATA", "waiting_on": ["quality_holds"]}
    assert api.post("/api/orders/SO-999/handoff").status_code == 404
    assert api.get("/api/health").json()["claude"]["configured"] is True


def test_rejected_claude_draft_falls_back_to_rules(api, monkeypatch):
    bad = lambda i: tool("submit_handoff", f"s{i}", recommendation="NO_BLOCKER_UNDER_RULES", headline="ok",
                         findings=[], next_owner="None", next_step="", what_would_change_this="")
    monkeypatch.setattr(main, "CLAUDE_CLIENT",
                        ScriptedClient([inspect_so104()] + [turn(bad(i)) for i in range(ha.MAX_REPAIRS + 1)]))
    api.post("/api/orders/SO-104/handoff")
    main.make_worker().drain()
    latest = api.get("/api/orders/SO-104/handoff").json()["latest"]
    assert latest["drafter"] == "rules (Claude draft not accepted)"
    assert latest["handoff"]["recommendation"] == "DECISION_OPEN"
    assert latest["run"]["claude"]["outcome"] == "REJECTED"


@pytest.mark.parametrize("raw", [
    "ANTHROPIC_API_KEY=sk-test-123\n".encode("utf-16"),          # PowerShell echo > .env
    "﻿ANTHROPIC_API_KEY=sk-test-123\r\n".encode("utf-8"),   # UTF-8 with BOM
    b'ANTHROPIC_API_KEY = "sk-test-123"\n',
    b"export ANTHROPIC_API_KEY='sk-test-123'\n",
    b"$env:ANTHROPIC_API_KEY=sk-test-123\n",
])
def test_env_file_variants_load(tmp_path, monkeypatch, raw):
    from api import env
    monkeypatch.setattr(env, "ROOT", tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    (tmp_path / ".env").write_bytes(raw)
    status = env.load_env()
    import os
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test-123"
    assert status["key_source"] == ".env"
    assert "sk-test" not in env.describe(status)


def test_env_txt_is_found_and_flagged(tmp_path, monkeypatch):
    from api import env
    monkeypatch.setattr(env, "ROOT", tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    (tmp_path / ".env.txt").write_text("ANTHROPIC_API_KEY=sk-test-123\n")
    status = env.load_env()
    assert status["key_source"] == ".env" and "renaming it to .env" in env.describe(status)


def test_missing_key_gives_clear_message(tmp_path, monkeypatch):
    from api import env
    monkeypatch.setattr(env, "ROOT", tmp_path)
    monkeypatch.setattr(env.Path, "home", lambda: tmp_path)
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.setenv(name, "")
    (tmp_path / ".env").write_text("ANTHROPIC_KEY=oops\n")
    msg = env.describe(env.load_env())
    assert msg.startswith("No Claude credentials found") and "ANTHROPIC_KEY" in msg and "oops" not in msg


def test_clean_order_cannot_be_worded_as_a_promise():
    state = ha.RunState("SO-100")
    ha.execute_tool(SnapshotAdapter(DATA), state, "run_rule_checks", {"order_id": "SO-100"})
    draft = {"recommendation": "NO_BLOCKER_UNDER_RULES", "findings": [], "next_owner": "None",
             "headline": "SO-100 is on track and can ship Friday.", "next_step": ""}
    problems = ha.validate_handoff(draft, state)
    assert any("promises more than that" in p and "on track" in p for p in problems)
    draft["headline"] = "No blocker found on the records checked for SO-100; this is not a guarantee."
    assert ha.validate_handoff(draft, state) == []


def test_next_owner_must_be_most_serious_item():
    data = json.loads(json.dumps(DATA))
    data["orders"]["SO-101"]["holds"] = [{"id": "QH-101-PAINT", "status": "ACTIVE"}]
    state = ha.RunState("SO-101")
    ha.execute_tool(SnapshotAdapter(data), state, "run_rule_checks", {"order_id": "SO-101"})
    draft = {"recommendation": "DO_NOT_PROMISE", "findings": [{"statement": "x", "cites": ["E1", "E2"]}],
             "next_owner": "Materials planning", "headline": "h", "next_step": "s"}
    assert any("should be 'Quality'" in p for p in ha.validate_handoff(draft, state))
