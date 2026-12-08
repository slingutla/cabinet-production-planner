"""Simulate a source-system update without the web server.

    python -m api.simulate SO-104 quality-clear
    python -m api.simulate SO-104 quality-hold --event-id QE-104-1
    python -m api.simulate --reset          # wipe run state (handoffs, updates, jobs)

Run the same command twice to see the duplicate being ignored. A running
worker (python -m api.worker, or the API's built-in one) drafts the revision.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.store import Store  # noqa: E402

PRESETS = {
    "quality-clear": ("quality_holds", []),
    "quality-hold": ("quality_holds", None),  # filled per order below
}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("order_id", nargs="?")
    p.add_argument("preset", nargs="?", choices=sorted(PRESETS))
    p.add_argument("--event-id")
    p.add_argument("--reset", action="store_true")
    args = p.parse_args()
    store = Store()
    if args.reset:
        store.reset()
        print(f"Run state cleared in {store.path}")
        return
    if not (args.order_id and args.preset):
        p.error("give an order and a preset, or --reset")
    source, record = PRESETS[args.preset]
    if record is None:
        record = [{"id": f"QH-{args.order_id.split('-')[-1]}-DOOR", "status": "ACTIVE"}]
    print(json.dumps(store.ingest_update(args.order_id, source, record, args.event_id), indent=2))


if __name__ == "__main__":
    main()
