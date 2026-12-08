# Cabinet ERP Agent — Ship-Risk Starter

**First product question:** Which configured kitchen orders could miss their promise because of what is happening inside the plant, and what should the planner check next?

A carrier can confirm a truck, but it cannot make a kitchen complete if one finish lot is in rework, hardware is short, or a routing operation will miss pack-out. The first assistant links those exceptions to the affected sales order. It is designed to complement existing ERP, Manufacturing Execution System (MES), quality, and freight tools, not replace them.

## Run

Extract the ZIP and open a terminal in this folder. Requires Python 3.10+ and no packages.

    python3 cabinet_agent.py
    python3 cabinet_agent.py --order SO-101 --json
    python3 -m unittest -v

On Windows, use `py -3` instead of `python3` if needed. All records are synthetic. The first command lists five sample orders: no flag, allocated component shortage, late finish operation, active quality hold, and missing quality data. No API access or credentials are required.

Optional: if Ollama is already running locally, use `python3 cabinet_agent.py --ollama-model YOUR_INSTALLED_MODEL`. This calls the [Ollama chat API](https://docs.ollama.com/api/chat) over loopback only. The model can suggest a review order for flagged cases using short tokens and risk codes; it cannot alter findings, invent a new order, call an ERP tool, or execute an action. The rules still run if Ollama fails. The model interface was tested with a mocked HTTP response, not a live model.

## Workflow and harness

1. Read one sales order and its customer ship promise.
2. Gather order-allocated material by the need date, work-order routing status, quality holds, and planned shipment/pack cutoffs. Never assume a shared inventory balance belongs to two orders.
3. Apply auditable rules. Return a status, record-level evidence, owner, suggested check, and tool trace. Missing source data is explicit. `NO_FLAG` means no flag under these rules, not a guarantee that the complete order can ship.
4. Optionally rank flagged orders with the local model. Review remains with the planner; the prototype cannot change anything.

The snapshot is assumed to represent one plant and already-linked records for open orders. Dates have day precision; allocations and operation schedules are inputs, not optimized here. It does not calculate capacity, cross-order reservations, a bill of materials, yield, transit times, or real-time promise dates. The demo has no connectors, roles, multitenancy, or persistent audit log.

## Build outward from manufacturing

| Step | Business flow | What to add |
|---|---|---|
| 1 — one plant, one cabinet family | Order-to-build-to-ship | Map a read-only Oracle EBS or Fusion export into the snapshot shape. Join configured sales-order lines to the bill of materials (BOM) revision, work order, routing operation, finish/lot, quality disposition and shipment. Start with orders whose outcomes planners already know. |
| 2 — compare responses | Procure-to-pay and planning | Add purchase-order receipt estimates, transfers, stock reservations, pack completeness, substitute restrictions, and capacity. Compare options before drafting an expedite or resequence request. |
| 3 — close the order loop | Order-to-cash and logistics | Add customer communication drafts, ship confirmation, invoice readiness, returns, and credits. Keep promise changes and financial transactions in authorized ERP workflows. |

Prioritize source-of-truth ownership, event timestamps and freshness, service-account scopes, order-to-work-order join accuracy, a durable evidence log, and role-specific approvals before turning on any write tools. For one plant, pilot against historical exceptions and then shadow a planner. Measure how early the assistant flags confirmed blockers, which flags are false alarms, and time to identify the responsible team. Determine whether this beats existing reports before investing in more agents.

Oracle Fusion already provides work-order material allocation and prioritization tools ([Oracle documentation](https://docs.oracle.com/en/cloud/saas/readiness/scm/26a/mfg26a/26A-mfg-wn-f41673.htm)). The product hypothesis here is the cross-system connection from the affected customer order to the material, routing, quality, and pack-out evidence, especially when those records are in different systems.
