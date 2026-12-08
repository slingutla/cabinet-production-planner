"""Read-only cabinet order exception workflow with an optional local triage model."""
import argparse
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import sys
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

HERE = Path(__file__).resolve().parent
TOOLS = {
    "get_sales_order": "order",
    "get_allocated_material": "materials",
    "get_work_order_operations": "operations",
    "get_quality_holds": "holds",
    "get_shipment_plan": "shipment",
}
class SnapshotAdapter:
    """The only tool provider in this demo; no writes, network, or database access."""
    def __init__(self, snapshot):
        self.as_of = iso(snapshot["as_of"])
        self.orders = snapshot["orders"]

    def read(self, name, order_id):
        return deepcopy(self.orders[order_id].get(TOOLS[name]))

def iso(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("Expected YYYY-MM-DD")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return result

def quantity(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected nonnegative integer quantity in this prototype")
    return value

def identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing record ID")
    return value

def assess(adapter, order_id):
    evidence, trace = [], []
    def add(code, status, source, detail, owner, next_step):
        evidence.append(dict(id=f"E{len(evidence)+1}", code=code, status=status,
                             source=source, detail=detail, owner=owner, next_step=next_step))
    def call(tool):
        value = adapter.read(tool, order_id)
        trace.append(dict(tool=tool, result="missing" if value is None else "read"))
        return value
    def unknown(source, detail):
        add("DATA_GAP", "NEEDS_DATA", source, detail, "Production planning",
            "Verify the source record before confirming the ship date.")

    order = call("get_sales_order")
    promise = None
    try:
        promise = iso(order["promise_ship"])
        if adapter.as_of > promise and order["status"] == "OPEN":
            add("PAST_PROMISE", "AT_RISK", f"Sales order {order_id}",
                f"Open order is past the {promise} ship promise.", "Customer service",
                "Confirm shipment status and coordinate a revised promise if needed.")
        if order["status"] != "OPEN":
            raise ValueError("Open orders only")
    except (KeyError, TypeError, ValueError):
        unknown(f"Sales order {order_id}", "Missing ship promise or invalid order status.")
        promise = None

    ship_by = promise
    plan = call("get_shipment_plan")
    try:
        ref = "Shipment " + identifier(plan["id"])
        cutoff = iso(plan["pack_by"])
        planned = iso(plan["planned_ship"])
        if cutoff > planned:
            raise ValueError("Pack cutoff after shipment")
        ship_by = min(cutoff, promise) if promise else cutoff
        if promise and planned > promise:
            add("SHIP_PLAN_LATE", "AT_RISK", ref, f"Planned shipment {planned} is after promise {promise}.",
                "Shipping", "Review the shipment plan with production and customer service.")
    except (KeyError, TypeError, ValueError):
        unknown("Shipment plan", "Missing or inconsistent shipment and pack cutoff dates.")

    rows = call("get_allocated_material")
    if not isinstance(rows, list) or not rows:
        unknown("Material allocation", "No component allocation records were supplied.")
    else:
        for row in rows:
            try:
                ref = "Component " + identifier(row["id"])
                due = iso(row["need_by"])
                forecast = iso(row["allocation_as_of_need_by"])
                delivered = quantity(row["qty_allocated_by_need_by"])
                required = quantity(row["qty_required"])
                if forecast != due:
                    raise ValueError("Forecast and need date differ")
                if delivered < required:
                    add("MATERIAL_SHORT", "AT_RISK", ref,
                        f"{required-delivered} units short against this order's allocation by {due}.",
                        "Materials planning", "Check the allocated inbound receipt or a qualified substitute.")
            except (KeyError, TypeError, ValueError):
                unknown("Material allocation", "Invalid component requirement or dated allocation record.")

    rows = call("get_work_order_operations")
    if not isinstance(rows, list) or not rows:
        unknown("Work order routing", "No scheduled operations were supplied.")
    else:
        for row in rows:
            try:
                ref = ("Work order " + identifier(row["work_order"]) + " / " +
                       identifier(row["operation"]))
                if row["status"] == "DONE":
                    continue
                if row["status"] != "OPEN":
                    raise ValueError("Unknown operation status")
                end = iso(row["planned_finish"])
                if ship_by and end > ship_by:
                    add("OPERATION_LATE", "AT_RISK", ref,
                        f"Scheduled completion {end} is after the {ship_by} ship/pack deadline.",
                        "Production scheduling", "Review the operation slot and any feasible resequence.")
                elif end < adapter.as_of:
                    add("OPERATION_OVERDUE", "AT_RISK", ref,
                        f"Operation was scheduled to finish {end} and is still open.",
                        "Production supervision", "Verify shop-floor progress and update the finish forecast.")
            except (KeyError, TypeError, ValueError):
                unknown("Work order routing", "Invalid operation reference, status, or completion date.")

    rows = call("get_quality_holds")
    if not isinstance(rows, list):
        unknown("Quality system", "No quality feed supplied; missing is not the same as no holds.")
    else:
        for row in rows:
            try:
                ref = "Quality hold " + identifier(row["id"])
                status = row["status"]
                if status not in {"ACTIVE", "RELEASED"}:
                    raise ValueError("Unknown hold state")
                if status == "ACTIVE":
                    add("QUALITY_HOLD", "AT_RISK", ref, "Active hold blocks shipment.",
                        "Quality", "Confirm disposition or rework; only Quality can clear the hold.")
            except (KeyError, TypeError, ValueError):
                unknown("Quality system", "Invalid hold record or disposition.")
    statuses = {e["status"] for e in evidence}
    return dict(order_id=order_id,
                status="AT_RISK" if "AT_RISK" in statuses else
                       "NEEDS_DATA" if "NEEDS_DATA" in statuses else "NO_FLAG",
                evidence=evidence, trace=trace)

def validate_priority(result, risk_ids):
    if not isinstance(result, dict) or set(result) != {"priorities"}:
        raise ValueError("Wrong output shape")
    values = result["priorities"]
    if not isinstance(values, list) or any(not isinstance(x, str) for x in values):
        raise ValueError("Priority IDs must be strings")
    if len(values) != len(risk_ids) or set(values) != set(risk_ids):
        raise ValueError("Omitted, duplicated, or invented priority ID")
    return values

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def ask_ollama(model, results, opener=None):
    # Only synthetic order tokens and controlled risk codes reach the model.
    # Do not forward ERP narrative, customer names, or the source snapshot.
    risks = [o for o in results if o["status"] == "AT_RISK"]
    tokens = {f"R{i+1}": o["order_id"] for i, o in enumerate(risks)}
    if not tokens:
        return []
    facts = [{"id": k, "risk_codes": [e["code"] for e in o["evidence"] if e["status"] == "AT_RISK"]}
             for k, o in zip(tokens, risks)]
    schema = {"type":"object","additionalProperties":False,"required":["priorities"],"properties":{
        "priorities":{"type":"array","minItems":len(tokens),"maxItems":len(tokens),
                      "items":{"type":"string","enum":list(tokens)}}}}
    payload = dict(model=model, stream=False, format=schema, options={"temperature": 0}, messages=[
        {"role":"system","content":"Rank manufacturing exceptions for a planner to review. Put past promises and active quality holds first where practical. Return all IDs exactly once. No actions, prose or new IDs."},
        {"role":"user","content":json.dumps(facts)}])
    request = Request("http://127.0.0.1:11434/api/chat", data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type":"application/json"}, method="POST")
    client = opener if opener is not None else build_opener(ProxyHandler({}), NoRedirect())
    with client.open(request, timeout=10) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("Model response too large")
    message = json.loads(raw)["message"]["content"]
    return [tokens[k] for k in validate_priority(json.loads(message), tokens)]

def run(args):
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    adapter = SnapshotAdapter(snapshot)
    selected = [args.order] if args.order else sorted(adapter.orders)
    results = [assess(adapter, order_id) for order_id in selected]
    report = dict(as_of=str(adapter.as_of), results=results, model_triage=None)
    if args.ollama_model:
        try:
            report["model_triage"] = {"status":"SUGGESTED", "order_ids":ask_ollama(args.ollama_model, results)}
        except (OSError, KeyError, TypeError, ValueError):
            report["model_triage"] = {"status":"UNAVAILABLE", "order_ids":[]}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"CABINET SHIP RISK | snapshot {report['as_of']}")
        for item in results:
            print(f"{item['order_id']}: {item['status']}")
            for e in item["evidence"]:
                print(f"  [{e['id']}] {e['source']}: {e['detail']}")
                print(f"       {e['owner']}: {e['next_step']}")
        if report["model_triage"]:
            item = report["model_triage"]
            print("Optional model review order:", ", ".join(item["order_ids"]) or item["status"])
    return 0

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", type=Path, default=HERE / "demo_snapshot.json")
    p.add_argument("--order")
    p.add_argument("--json", action="store_true")
    p.add_argument("--ollama-model", help="Optional installed local Ollama model name")
    try:
        return run(p.parse_args())
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"Cannot evaluate snapshot: {exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main())
