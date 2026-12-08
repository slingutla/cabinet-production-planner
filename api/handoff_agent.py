"""Claude drafts a planner handoff from read-only record tools.

Division of labour:
- Code owns every quantity and date check (cabinet_agent.assess, exposed as the
  run_rule_checks tool) and the final guardrails (validate_handoff).
- Claude chooses which records to inspect, explains the situation in planner
  language, cites the records it read, and names who acts next.

Claude submits the handoff through the submit_handoff tool. If the draft breaks
a guardrail (cites a record it never read, clears an order the rules block,
names an owner the evidence does not support), the problems go back to Claude
as a tool error and it gets MAX_REPAIRS chances to fix them. A draft that still
fails is returned as REJECTED and the planner sees the rules-only output.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable

from cabinet_agent import SnapshotAdapter, assess

MODEL = os.environ.get("CABINET_CLAUDE_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("CABINET_CLAUDE_EFFORT", "medium")
MAX_TURNS = 12
MAX_REPAIRS = 2

# Record tools map 1:1 onto the SnapshotAdapter reads. source_id is what Claude cites.
RECORD_TOOLS = {
    "get_sales_order": ("sales_order", "Sales order header: status and customer ship promise."),
    "get_shipment_plan": ("shipment_plan", "Planned truck date and pack cutoff for the order."),
    "get_allocated_material": ("material_allocation",
                               "Components allocated to this order: required vs allocated by need date."),
    "get_work_order_operations": ("work_order_routing",
                                  "Routing operations on the order's work orders, with planned finish and status."),
    "get_quality_holds": ("quality_holds",
                          "Quality holds for the order. A missing feed is NOT the same as no holds."),
}
SOURCE_IDS = {sid for sid, _ in RECORD_TOOLS.values()}

RECOMMENDATIONS = ["DO_NOT_PROMISE", "DECISION_OPEN", "NO_BLOCKER_UNDER_RULES"]
# The handoff may be more cautious than the rules, never less.
ALLOWED = {
    "AT_RISK": {"DO_NOT_PROMISE"},
    "NEEDS_DATA": {"DECISION_OPEN", "DO_NOT_PROMISE"},
    "NO_FLAG": set(RECOMMENDATIONS),
}

_order_param = {
    "type": "object",
    "properties": {"order_id": {"type": "string", "description": "Sales order ID, e.g. SO-104"}},
    "required": ["order_id"],
    "additionalProperties": False,
}

TOOLS: list[dict[str, Any]] = [
    {"name": name, "description": desc, "strict": True, "input_schema": _order_param}
    for name, (_, desc) in RECORD_TOOLS.items()
] + [
    {
        "name": "run_rule_checks",
        "description": ("Run the plant's deterministic quantity and date checks for the order. Returns a "
                        "status (AT_RISK, NEEDS_DATA, NO_FLAG) and evidence items E1, E2... with owner and "
                        "next step. Use these numbers; do not recompute shortages or dates yourself."),
        "strict": True,
        "input_schema": _order_param,
    },
    {
        "name": "submit_handoff",
        "description": "Submit the finished planner handoff. Call exactly once when done.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "recommendation": {"type": "string", "enum": RECOMMENDATIONS},
                "headline": {"type": "string", "description": "One sentence a planner reads first."},
                "findings": {
                    "type": "array",
                    "description": "What is blocking or missing, one statement per item.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "statement": {"type": "string"},
                            "cites": {
                                "type": "array",
                                "description": "source_ids you read (e.g. quality_holds) and/or evidence IDs (E1).",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["statement", "cites"],
                        "additionalProperties": False,
                    },
                },
                "next_owner": {"type": "string", "description": "Team that acts next, or 'None'."},
                "next_step": {"type": "string"},
                "what_would_change_this": {
                    "type": "string",
                    "description": "The record or event that would change the recommendation.",
                },
            },
            "required": ["recommendation", "headline", "findings", "next_owner", "next_step",
                         "what_would_change_this"],
            "additionalProperties": False,
        },
    },
]

SYSTEM = """You prepare shipment handoffs for a cabinet plant's production planner.

For the order you are given, inspect the records you need with the read-only tools, run the rule checks, then submit one handoff with submit_handoff.

Rules of the job:
- Quantities and dates come from the tools. Do not do your own arithmetic on them.
- Every finding cites the source_ids or evidence IDs it rests on, and only ones you actually received in this conversation.
- A missing record is unknown, not clear. If any source the decision depends on is missing, the recommendation is DECISION_OPEN or stricter, and the handoff says which record is missing and who should get it.
- If the rule checks report AT_RISK, the recommendation is DO_NOT_PROMISE.
- next_owner is the team named in the rule evidence for the most serious item. Seriousness order: active quality hold, past the ship promise, material shortage, operation finishing after the pack cutoff, truck after the promise date, overdue operation, then missing data. Use "None" only when no rule fired.
- NO_BLOCKER_UNDER_RULES means no rule fired on the records received. It is not a promise that the order will ship. For that recommendation, say that no blocker was found and what was checked; do not write that the order is on track, can ship, will make its date, or is guaranteed.
- Write for a planner who will not read code: plain sentences, no field names, no JSON."""


# Phrases that turn "no rule fired" into a promise. Checked in code on clean-order handoffs.
OVERCLAIM_PHRASES = ["on track", "can ship", "will ship", "ready to ship", "clear to ship", "cleared to ship",
                     "good to go", "can hold", "will hold", "will make", "will meet",
                     "safe to promise", "can be promised", "can promise", "no risk", "is guaranteed", "guaranteed to"]


def overclaims(handoff: dict) -> list[str]:
    text = " ".join([handoff.get("headline", ""), handoff.get("next_step", "")] +
                    [f.get("statement", "") for f in handoff.get("findings") or []]).lower()
    return [p for p in OVERCLAIM_PHRASES if p in text]


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


class RunState:
    """Everything one handoff run saw. Kept separate so a later version can persist it."""

    def __init__(self, order_id: str):
        self.order_id = order_id
        self.read_sources: dict[str, str] = {}   # source_id -> "read" | "missing"
        self.evidence: list[dict] = []
        self.rules_status: str | None = None
        self.trace: list[dict] = []
        self.attempts: list[dict] = []           # each submit_handoff and its problems


def execute_tool(adapter: SnapshotAdapter, state: RunState, name: str, args: dict) -> tuple[str, bool]:
    """Run one tool. Returns (content, is_error). Only reads; never writes."""
    order_id = args.get("order_id")
    if name in RECORD_TOOLS or name == "run_rule_checks":
        if order_id != state.order_id:
            state.trace.append({"tool": name, "order_id": order_id, "result": "refused"})
            return f"This run covers {state.order_id} only.", True
    if name in RECORD_TOOLS:
        source_id = RECORD_TOOLS[name][0]
        record = adapter.read(name, order_id)
        status = "missing" if record is None else "read"
        state.read_sources[source_id] = status
        state.trace.append({"tool": name, "order_id": order_id, "result": status})
        if record is None:
            return _json({"source_id": source_id, "status": "missing",
                          "note": "No record was supplied by this source system."}), False
        return _json({"source_id": source_id, "status": "read", "record": record}), False
    if name == "run_rule_checks":
        result = assess(adapter, order_id)
        state.evidence = result["evidence"]
        state.rules_status = result["status"]
        state.trace.append({"tool": name, "order_id": order_id, "result": result["status"]})
        return _json({"status": result["status"], "evidence": result["evidence"]}), False
    state.trace.append({"tool": name, "result": "unknown_tool"})
    return f"Unknown tool {name}.", True


def validate_handoff(handoff: dict, state: RunState) -> list[str]:
    """Code-side guardrails. Returns a list of problems; empty means the draft is accepted."""
    problems: list[str] = []
    if state.rules_status is None:
        return ["Run run_rule_checks before submitting."]
    rec = handoff.get("recommendation")
    if rec not in ALLOWED[state.rules_status]:
        problems.append(f"Recommendation {rec} is less cautious than the rule result {state.rules_status}. "
                        f"Allowed: {sorted(ALLOWED[state.rules_status])}.")
    missing = sorted(s for s, v in state.read_sources.items() if v == "missing")
    if rec == "NO_BLOCKER_UNDER_RULES" and (found := overclaims(handoff)):
        problems.append(f"No rule fired, but the wording promises more than that ({', '.join(found)}). "
                        "Say no blocker was found on the records checked; do not promise the ship date.")
    if missing and rec == "NO_BLOCKER_UNDER_RULES":
        problems.append(f"Sources {missing} were missing; the decision cannot be cleared.")

    evidence_ids = {e["id"] for e in state.evidence}
    received = set(state.read_sources) | evidence_ids
    cited: set[str] = set()
    findings = handoff.get("findings") or []
    if state.evidence and not findings:
        problems.append("The rules found evidence but the handoff lists no findings.")
    for i, f in enumerate(findings, 1):
        cites = f.get("cites") or []
        if not cites:
            problems.append(f"Finding {i} cites nothing.")
        for c in cites:
            if c not in received:
                why = ("was never read in this run" if c in SOURCE_IDS or c.startswith("E")
                       else "is not a known source_id or evidence ID")
                problems.append(f"Finding {i} cites '{c}', which {why}.")
        cited.update(cites)
    for s in missing:
        gap_ids = {e["id"] for e in state.evidence if e["status"] == "NEEDS_DATA"}
        if s not in cited and not (cited & gap_ids):
            problems.append(f"The missing source '{s}' is not mentioned in any finding.")

    from api.planner_view import pick_blocker
    top = pick_blocker(state.evidence)
    owner = (handoff.get("next_owner") or "").strip()
    if top and owner != top["owner"]:
        problems.append(f"next_owner '{owner}' should be '{top['owner']}', the owner of the most serious "
                        f"item ({top['id']}: {top['code']}).")
    if not top and owner.lower() not in {"none", ""}:
        problems.append("No rule fired, so next_owner should be 'None'.")
    return problems


def _block_dict(block: Any) -> dict:
    return block if isinstance(block, dict) else block.model_dump()


def run_handoff(adapter: SnapshotAdapter, order_id: str, client: Any = None,
                on_event: Callable[[dict], None] | None = None) -> dict[str, Any]:
    """Run the agent loop for one order. `client` is injectable for tests."""
    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    state = RunState(order_id)
    messages: list[dict] = [{"role": "user", "content": f"Prepare the shipment handoff for {order_id}."}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    handoff = None
    outcome = "INCOMPLETE"
    stop_note = None

    for _turn in range(MAX_TURNS):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": EFFORT},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        u = getattr(response, "usage", None)
        if u is not None:
            usage["input_tokens"] += getattr(u, "input_tokens", 0) or 0
            usage["output_tokens"] += getattr(u, "output_tokens", 0) or 0
        if response.stop_reason == "refusal":
            outcome, stop_note = "UNAVAILABLE", "The model declined this request."
            break
        if response.stop_reason == "max_tokens":
            outcome, stop_note = "UNAVAILABLE", "The model ran out of output tokens."
            break
        messages.append({"role": "assistant", "content": response.content})
        tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
        if not tool_uses:
            # auto tool choice does not guarantee a submit; ask once more.
            messages.append({"role": "user", "content": "Submit the handoff with submit_handoff."})
            continue

        results = []
        accepted = False
        for tu in tool_uses:
            args = tu.input if isinstance(tu.input, dict) else {}
            if tu.name == "submit_handoff":
                problems = validate_handoff(args, state)
                state.attempts.append({"handoff": args, "problems": problems})
                if on_event:
                    on_event({"type": "submit", "problems": problems})
                if problems:
                    if len(state.attempts) > MAX_REPAIRS:
                        handoff, outcome = args, "REJECTED"
                        accepted = True
                        content = "Rejected. " + " ".join(problems)
                    else:
                        content = "Not accepted. Fix these and submit again: " + " ".join(problems)
                    results.append({"type": "tool_result", "tool_use_id": tu.id,
                                    "content": content, "is_error": True})
                else:
                    handoff, outcome, accepted = args, "ACCEPTED", True
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": "Accepted."})
            else:
                content, is_error = execute_tool(adapter, state, tu.name, args)
                if on_event:
                    on_event({"type": "tool", "tool": tu.name})
                block = {"type": "tool_result", "tool_use_id": tu.id, "content": content}
                if is_error:
                    block["is_error"] = True
                results.append(block)
        messages.append({"role": "user", "content": results})
        if accepted:
            break

    return {
        "order_id": order_id,
        "model": MODEL,
        "effort": EFFORT,
        "outcome": outcome,           # ACCEPTED | REJECTED | UNAVAILABLE | INCOMPLETE
        "note": stop_note,
        "handoff": handoff,
        "rules_status": state.rules_status,
        "sources": state.read_sources,
        "trace": state.trace,
        "attempts": [{"problems": a["problems"]} for a in state.attempts],
        "repairs": max(0, len(state.attempts) - 1),
        "usage": usage,
    }


def rules_only_handoff(adapter: SnapshotAdapter, order_id: str) -> dict[str, Any]:
    """Baseline: the same handoff shape filled purely from the rules, for comparison."""
    result = assess(adapter, order_id)
    rec = {"AT_RISK": "DO_NOT_PROMISE", "NEEDS_DATA": "DECISION_OPEN",
           "NO_FLAG": "NO_BLOCKER_UNDER_RULES"}[result["status"]]
    from api.planner_view import SEVERITY  # same ranking the queue uses for the headline blocker
    rank = {c: i for i, c in enumerate(SEVERITY)}
    ev = sorted(result["evidence"], key=lambda e: (e["status"] != "AT_RISK", rank.get(e["code"], 99)))
    return {
        "recommendation": rec,
        "headline": ev[0]["detail"] if ev else "No blocker found on the records checked. This is not a guarantee the order ships.",
        "findings": [{"statement": f"{e['source']}: {e['detail']}", "cites": [e["id"]]} for e in ev],
        "next_owner": ev[0]["owner"] if ev else "None",
        "next_step": ev[0]["next_step"] if ev else "No follow-up under current rules.",
        "what_would_change_this": "",
    }
