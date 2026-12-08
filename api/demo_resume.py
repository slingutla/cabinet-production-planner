"""Scripted walk-through of Days 6-8, safe to screen-record.

    python -m api.demo_resume                  # rules drafter, no cost
    python -m api.demo_resume --drafter claude # Claude drafts each version (a few short runs)

Uses its own database (data/demo_resume.db), reset at the start, so it never
touches the app's run state. Simulates the crash with an expired lease, so the
whole story runs in a few seconds; PLANNER_APP.md shows how to kill a real
worker process instead.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.env import load_env  # noqa: E402
from api.store import LEASE_SECONDS, Store  # noqa: E402
from api.worker import Worker, make_drafter  # noqa: E402

load_env()
SNAP = json.loads((ROOT / "demo_snapshot.json").read_text(encoding="utf-8"))
UPDATE = [{"id": "QH-104-DOOR", "status": "ACTIVE"}]


def say(step, text):
    print(f"\n[{step}] {text}")


def show(store, order_id="SO-104"):
    h = store.latest_handoff(order_id)
    c = store.case(order_id)
    print(f"    case: {c['state']}" + (f" (waiting on {', '.join(c['waiting_on'])})" if c["waiting_on"] else ""))
    print(f"    handoff v{h['version']} by {h['drafter']}: {h['handoff']['recommendation']}, "
          f"next owner {h['handoff']['next_owner']}")
    print(f"    headline: {h['handoff']['headline']}")
    for line in h["changes"]["lines"]:
        print(f"      - {line}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("--drafter", choices=["rules", "claude"], default="rules")
    args = p.parse_args()
    clock = {"t": 1_000_000.0}
    now = lambda: clock["t"]  # noqa: E731
    store = Store(ROOT / "data" / "demo_resume.db", SNAP)
    store.reset()
    draft = make_drafter(args.drafter)

    say(1, "First handoff for SO-104. The quality feed for this order has not arrived.")
    store.enqueue("SO-104", "initial")
    Worker(store, SNAP, draft, name="worker-A", clock=now).drain()
    show(store)

    say(2, "Two hours later the quality record arrives (event QE-104-1): an active hold on the doors.")
    print("    ", store.ingest_update("SO-104", "quality_holds", UPDATE, "QE-104-1")["status"])

    say(3, "worker-A picks up the job and is killed before it finishes.")
    job = store.claim_job("worker-A", now=now())
    print(f"    job {job['job_id']} ({job['trigger']}) claimed by worker-A, lease {LEASE_SECONDS}s. worker-A dies.")

    say(4, "worker-B starts. Until worker-A's lease runs out it leaves the job alone.")
    b = Worker(store, SNAP, draft, name="worker-B", clock=now)
    print(f"    jobs processed: {len(b.drain())}")
    clock["t"] += LEASE_SECONDS + 1
    say(5, "Lease expired. worker-B resumes the case.")
    for r in b.drain():
        print(f"    job {r['job_id']} attempt 2 -> handoff v{r['version']} written")
    show(store)

    say(6, "worker-A comes back from the dead and finishes its stale copy of the job.")
    late = Worker(store, SNAP, draft, name="worker-A", clock=now).run_job(job)
    print(f"    written: {late['written']} (still v{late['version']}; no duplicate handoff)")

    say(7, "The quality system resends the same update.")
    print("    ", store.ingest_update("SO-104", "quality_holds", UPDATE, "QE-104-1"))
    print(f"    jobs processed: {len(b.drain())}")

    versions = store.handoffs("SO-104")
    say(8, f"Result: {len(versions)} handoff versions for SO-104: "
           + ", ".join(f"v{v['version']} ({v['trigger']})" for v in versions))


if __name__ == "__main__":
    main()
