"""Compare the rules-only handoff with Claude's handoff on the labelled cases.

    python -m api.compare            # rules-only baseline (free, no credentials)
    python -m api.compare --live     # also run Claude (ANTHROPIC_API_KEY in .env or the environment)

Writes compare_results.md and compare_results.json in the project root.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from api.env import describe, load_env

ENV_STATUS = load_env()

from cabinet_agent import SnapshotAdapter  # noqa: E402
from api.eval_cases import CASES, HELD_OUT
from api.handoff_agent import SOURCE_IDS, rules_only_handoff, run_handoff

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_TO_SOURCE = {  # how a rules evidence item maps back to a record
    "Sales order": "sales_order", "Shipment": "shipment_plan", "Component": "material_allocation",
    "Material allocation": "material_allocation", "Work order": "work_order_routing", "Quality": "quality_holds",
}


def _cited_sources(handoff, evidence):
    by_id = {e["id"]: e["source"] for e in evidence}
    out = set()
    for f in handoff.get("findings", []):
        for c in f.get("cites", []):
            if c in SOURCE_IDS:
                out.add(c)
            elif c in by_id:
                out.update(v for k, v in EVIDENCE_TO_SOURCE.items() if by_id[c].startswith(k))
    return out


def grade(case, handoff, evidence):
    rec = handoff.get("recommendation")
    wrongly_cleared = case["blocked"] and rec == "NO_BLOCKER_UNDER_RULES"
    open_ok = (not case.get("decision_open")) or rec == "DECISION_OPEN"
    owner_ok = (handoff.get("next_owner") or "None").strip() in case["owners"]
    cites_ok = set(case["must_cite"]) <= _cited_sources(handoff, evidence)
    from api.handoff_agent import overclaims
    overclaim = rec == "NO_BLOCKER_UNDER_RULES" and bool(overclaims(handoff))
    return {"wrongly_cleared": wrongly_cleared, "decision_open_ok": open_ok,
            "owner_ok": owner_ok, "evidence_supports": cites_ok, "overclaims": overclaim,
            "pass": (not wrongly_cleared) and open_ok and owner_ok and cites_ok and not overclaim}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true", help="also run the Claude handoff")
    p.add_argument("--cases", help="comma-separated case IDs, e.g. C9,C15 (default: all)")
    p.add_argument("--dev-only", action="store_true", help="skip held-out cases (use while tuning)")
    args = p.parse_args()
    if args.live:
        print(describe(ENV_STATUS))
        if not ENV_STATUS["key_source"]:
            raise SystemExit(2)
    from cabinet_agent import assess

    rows = []
    wanted = set(args.cases.split(",")) if args.cases else None
    for case in CASES:
        if (wanted and case["id"] not in wanted) or (args.dev_only and case["id"] in HELD_OUT):
            continue
        adapter = SnapshotAdapter(case["snapshot"])
        evidence = assess(adapter, case["order_id"])["evidence"]
        row = {"case": case["id"], "order": case["order_id"], "label": case["label"],
               "held_out": case["id"] in HELD_OUT}
        base = rules_only_handoff(adapter, case["order_id"])
        row["rules"] = {"handoff": base, "grade": grade(case, base, evidence)}
        if args.live:
            t0 = time.time()
            run = run_handoff(adapter, case["order_id"])
            run["seconds"] = round(time.time() - t0, 1)
            h = run["handoff"] or {}
            g = grade(case, h, evidence) if run["outcome"] == "ACCEPTED" else {
                "wrongly_cleared": False, "decision_open_ok": False, "owner_ok": False,
                "evidence_supports": False, "overclaims": False, "pass": False}
            row["claude"] = {"run": run, "grade": g}
        rows.append(row)
        print(case["id"], case["order_id"], "rules", "PASS" if row["rules"]["grade"]["pass"] else "FAIL",
              *(["claude", row["claude"]["run"]["outcome"],
                 "PASS" if row["claude"]["grade"]["pass"] else "FAIL"] if args.live else []))

    (ROOT / "compare_results.json").write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
    (ROOT / "compare_results.md").write_text(render(rows, args.live), encoding="utf-8")
    print("Wrote compare_results.md")


def _count(rows, who, key, want=True):
    return sum(1 for r in rows if who in r and r[who]["grade"][key] == want)


def _case(row):
    return next(c for c in CASES if c["id"] == row["case"])


def render(rows, live):
    n = len(rows)
    held = sum(1 for r in rows if r["held_out"])
    who = ["rules"] + (["claude"] if live else [])
    lines = ["# Handoff comparison", "",
             f"{n} hand-labelled cases, {held} of them held out of prompt tuning "
             f"({', '.join(sorted(HELD_OUT, key=lambda c: int(c[1:])))}).", "",
             "| Measure | " + " | ".join(w.title() if w == "rules" else "Claude" for w in who) + " |",
             "|---|" + "---|" * len(who)]
    for label, key, want in [("Blocked order wrongly cleared", "wrongly_cleared", True),
                             ("Decision left open when evidence missing", "decision_open_ok", True),
                             ("Correct next owner", "owner_ok", True),
                             ("Cites the record that supports it", "evidence_supports", True),
                             ("Clean order worded as a promise", "overclaims", True),
                             ("All checks pass", "pass", True)]:
        scope = [r for r in rows if key != "decision_open_ok" or _case(r).get("decision_open")]
        lines.append(f"| {label} | " + " | ".join(f"{_count(scope, w, key, want)} of {len(scope)}" for w in who) + " |")
    if live:
        acc = sum(1 for r in rows if r["claude"]["run"]["outcome"] == "ACCEPTED")
        rep = sum(r["claude"]["run"]["repairs"] for r in rows)
        secs = [r["claude"]["run"]["seconds"] for r in rows]
        lines += ["", f"Claude drafts accepted by the code guardrails: {acc} of {n}; "
                  f"repairs after a rejected draft: {rep}; median time {sorted(secs)[len(secs)//2]}s."]
    lines += ["", "## Per case", ""]
    for r in rows:
        lines.append(f"### {r['case']} {r['order']}: {r['label']}{' (held out)' if r['held_out'] else ''}")
        for w in who:
            if w == "rules":
                h = r["rules"]["handoff"]
            else:
                run = r["claude"]["run"]
                h = run["handoff"] or {}
                lines.append(f"- Claude run: {run['outcome']}, inspected "
                             f"{', '.join(t['tool'] for t in run['trace']) or 'nothing'}, repairs {run['repairs']}")
            g = r[w]["grade"]
            fails = [k for k in ("wrongly_cleared", "decision_open_ok", "owner_ok", "evidence_supports", "overclaims")
                     if (g[k] if k in ("wrongly_cleared", "overclaims") else not g[k])]
            lines.append(f"- **{'Rules' if w == 'rules' else 'Claude'}**: {h.get('recommendation')} · owner "
                         f"{h.get('next_owner')} · {'PASS' if g['pass'] else 'FAIL ' + ', '.join(fails)}")
            lines.append(f"  - {h.get('headline', '')}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
