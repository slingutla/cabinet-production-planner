"""Turn the rules engine output into what a planner reads in the queue.

Pure functions, no web framework. The decision itself still comes from
cabinet_agent.assess(); this module only picks the headline blocker, the next
owner, and plain-language wording, and attaches the source records that were
read so every statement can be traced back to a record.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cabinet_agent import SnapshotAdapter, assess, iso

SOURCE_LABELS = {
    "get_sales_order": "Sales order",
    "get_shipment_plan": "Shipment plan",
    "get_allocated_material": "Material allocation",
    "get_work_order_operations": "Work order routing",
    "get_quality_holds": "Quality holds",
}

# Most severe first. Used to choose the headline blocker for an order.
SEVERITY = [
    "QUALITY_HOLD",
    "PAST_PROMISE",
    "MATERIAL_SHORT",
    "OPERATION_LATE",
    "SHIP_PLAN_LATE",
    "OPERATION_OVERDUE",
    "DATA_GAP",
]

CODE_TITLES = {
    "QUALITY_HOLD": "Active quality hold",
    "PAST_PROMISE": "Past the customer ship promise",
    "MATERIAL_SHORT": "Component short for this order",
    "OPERATION_LATE": "Operation finishes after the pack cutoff",
    "SHIP_PLAN_LATE": "Truck planned after the promise date",
    "OPERATION_OVERDUE": "Operation overdue on the shop floor",
    "DATA_GAP": "Source data missing",
}

STATUS_ORDER = {"AT_RISK": 0, "NEEDS_DATA": 1, "NO_FLAG": 2}

DECISIONS = {
    "AT_RISK": {
        "label": "At risk",
        "decision": "Do not promise shipment",
        "explanation": "At least one record shows a blocker for this order.",
    },
    "NEEDS_DATA": {
        "label": "Needs data",
        "decision": "Decision open: evidence missing",
        "explanation": "A source the rules depend on was not received. Missing is not the same as clear.",
    },
    "NO_FLAG": {
        "label": "No flag",
        "decision": "No blocker found under current rules",
        "explanation": "No rule fired on the records received. This is not a guarantee the full order can ship.",
    },
}


def load_snapshot(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _severity(code: str) -> int:
    return SEVERITY.index(code) if code in SEVERITY else len(SEVERITY)


def pick_blocker(evidence: list[dict]) -> dict | None:
    """Headline blocker: confirmed risks beat data gaps, then by severity, then by order found."""
    if not evidence:
        return None
    ranked = sorted(
        enumerate(evidence),
        key=lambda pair: (pair[1]["status"] != "AT_RISK", _severity(pair[1]["code"]), pair[0]),
    )
    return ranked[0][1]


def _safe_date(value: Any) -> str | None:
    try:
        return iso(value).isoformat()
    except (TypeError, ValueError):
        return None


def _dates(adapter: SnapshotAdapter, order_id: str) -> dict[str, Any]:
    order = adapter.read("get_sales_order", order_id) or {}
    plan = adapter.read("get_shipment_plan", order_id) or {}
    promise = _safe_date(order.get("promise_ship"))
    planned = _safe_date(plan.get("planned_ship"))
    pack_by = _safe_date(plan.get("pack_by"))
    days_to_pack = None
    if pack_by:
        days_to_pack = (iso(pack_by) - adapter.as_of).days
    return {
        "promise_ship": promise,
        "planned_ship": planned,
        "pack_by": pack_by,
        "days_to_pack": days_to_pack,
        "shipment_id": plan.get("id"),
    }


def _enrich(e: dict) -> dict:
    if e["code"] == "DATA_GAP":
        title = f"Missing data: {e['source']}"
    else:
        title = CODE_TITLES.get(e["code"], e["code"].replace("_", " ").title())
    return {**e, "title": title}


def _summary(order_id: str, status: str, blocker: dict | None) -> str:
    if blocker is None:
        return (f"{order_id} has no flag under the current rules. Every source was read and no "
                "blocker was found, but this is not a guarantee the complete order can ship.")
    lead = {
        "AT_RISK": f"{order_id} should not be promised yet.",
        "NEEDS_DATA": f"{order_id} cannot be confirmed yet because evidence is missing.",
    }.get(status, f"{order_id}:")
    return (f"{lead} {blocker['source']}: {blocker['detail']} "
            f"Next: {blocker['owner']} should {blocker['next_step'][0].lower()}{blocker['next_step'][1:]}")


def order_view(adapter: SnapshotAdapter, order_id: str) -> dict[str, Any]:
    result = assess(adapter, order_id)
    evidence = [_enrich(e) for e in result["evidence"]]
    blocker = pick_blocker(evidence)
    status = result["status"]
    owners: list[str] = []
    for e in sorted(evidence, key=lambda e: (e["status"] != "AT_RISK", _severity(e["code"]))):
        if e["owner"] not in owners:
            owners.append(e["owner"])
    trace_by_tool = {t["tool"]: t["result"] for t in result["trace"]}
    sources = [
        {
            "tool": tool,
            "label": SOURCE_LABELS[tool],
            "result": trace_by_tool.get(tool, "not_called"),
            "record": adapter.read(tool, order_id),
            "evidence_ids": [e["id"] for e in evidence
                             if e["source"].startswith(SOURCE_PREFIXES[tool])],
        }
        for tool in [t["tool"] for t in result["trace"]]
    ]
    return {
        "order_id": order_id,
        "as_of": adapter.as_of.isoformat(),
        "status": status,
        **DECISIONS[status],
        **_dates(adapter, order_id),
        "blocker": blocker,
        "next_owner": blocker["owner"] if blocker else None,
        "next_step": blocker["next_step"] if blocker else None,
        "other_owners": owners[1:],
        "summary": _summary(order_id, status, blocker),
        "evidence": evidence,
        "sources": sources,
        "trace": result["trace"],
    }


# Prefixes of the `source` strings cabinet_agent.assess() writes for each tool.
SOURCE_PREFIXES = {
    "get_sales_order": ("Sales order",),
    "get_shipment_plan": ("Shipment",),
    "get_allocated_material": ("Component", "Material allocation"),
    "get_work_order_operations": ("Work order",),
    "get_quality_holds": ("Quality",),
}


def queue_row(view: dict[str, Any]) -> dict[str, Any]:
    keys = ["order_id", "status", "label", "decision", "promise_ship", "planned_ship", "pack_by",
            "days_to_pack", "next_owner", "next_step"]
    row = {k: view[k] for k in keys}
    b = view["blocker"]
    row["blocker"] = None if b is None else {k: b[k] for k in ("id", "code", "title", "detail", "source")}
    row["evidence_count"] = len(view["evidence"])
    row["missing_sources"] = [s["label"] for s in view["sources"] if s["result"] == "missing"]
    return row


def queue(adapter: SnapshotAdapter) -> list[dict[str, Any]]:
    rows = [queue_row(order_view(adapter, oid)) for oid in adapter.orders]
    return sorted(rows, key=lambda r: (STATUS_ORDER[r["status"]], r["pack_by"] or "9999", r["order_id"]))
