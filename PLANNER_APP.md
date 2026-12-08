# Planner queue (Days 1–14)

A browser view of the same five synthetic orders. FastAPI wraps the existing
`cabinet_agent.assess()` rules unchanged; React shows each order's ship date,
headline blocker, evidence and next owner. Everything is read-only.

## Run the demo (one process)

Activate the virtual environment first (`.venv\Scripts\activate` on Windows) and use `python`, not `py -3`, which bypasses the venv.

    python -m pip install -r api/requirements.txt
    python -m uvicorn api.main:app --port 8000

Open http://localhost:8000/#/orders/SO-104. The built UI in `web/dist` is
served by FastAPI, so Node is only needed to change the UI.

## Develop the UI

    cd web
    npm install
    npm run dev        # http://localhost:5173, proxies /api to port 8000

## Tests

    python -m unittest            # the original 11 rule tests (no packages needed)
    python -m pytest api/tests -q # 42 API, handoff, run-state and demo tests (Claude is scripted, no cost)
    cd web && npm test           # 6 UI tests
    cd web && npm run build      # typecheck + production build

## How it fits together

| File | Role |
|---|---|
| `cabinet_agent.py` | Unchanged rules engine. Decides AT_RISK / NEEDS_DATA / NO_FLAG. |
| `api/planner_view.py` | Pure functions: picks the headline blocker (confirmed risk beats data gap, then severity), the next owner, plain-language wording, and attaches each source record that was read or missing. |
| `api/main.py` | `GET /api/queue`, `GET /api/orders/{id}`, `GET /api/health`. Re-reads the snapshot on each request (`CABINET_SNAPSHOT` env var overrides the path). |
| `web/src` | Queue table, order detail, `#/orders/SO-104` deep links. |

The view layer never changes a status. If the rules say NEEDS_DATA, the UI says
"Decision open: evidence missing" and shows which source was not received.

## Claude handoff (Days 3–5)

Click **Draft handoff with Claude** on any order, or call
`POST /api/orders/{id}/handoff`. Needs credentials on the machine running the
API: put `ANTHROPIC_API_KEY=...` in a `.env` file in the project root (loaded
automatically, never committed), or run `ant auth login`. Restart uvicorn after
changing it.
Default model `claude-opus-5-5` at effort `medium`; override with
`CABINET_CLAUDE_MODEL` / `CABINET_CLAUDE_EFFORT`.

How it works (`api/handoff_agent.py`):

- Claude gets five read-only record tools (sales order, shipment plan, material
  allocation, work-order routing, quality holds), each limited to the one order,
  plus `run_rule_checks`, which returns `assess()` findings. It decides what to
  read. All quantity and date arithmetic stays in code.
- It submits through `submit_handoff`: a recommendation (`DO_NOT_PROMISE`,
  `DECISION_OPEN`, `NO_BLOCKER_UNDER_RULES`), findings with citations, next
  owner, next step, and what would change the answer.
- `validate_handoff` rejects a draft that is less cautious than the rules,
  clears an order with a missing source, cites a record Claude never read,
  leaves out a missing source, or names an owner not in the rule evidence. The
  problems go back to Claude as a tool error; after 2 failed repairs the run is
  `REJECTED` and the UI points to the rules-only version.
- The UI shows Claude's draft beside the rules-only draft, what Claude chose to
  inspect, and anything the checks rejected.
- Refusal fallback is on (`fallbacks="default"`, beta
  `server-side-fallback-2026-07-01`): if the model declines, the API reruns the
  request on a fallback model. Remove those two arguments to turn it off.

### Compare with rules-only

    python -m api.compare          # rules-only on the 8 labelled cases (free)
    python -m api.compare --live   # adds Claude: 8 short agent runs, billed to your account

Writes `compare_results.md`. Cases live in `api/eval_cases.py`: 20
hand-labelled cases (the five orders, quality updates, every other rule,
combinations, and bad or missing records). C6, C8, C12, C15, C17 and C20 are
held out: while tuning the prompt use `--dev-only`, and score the held-out
ones only for the report. `--cases C9,C15` runs a subset. Measures: blocked orders wrongly
cleared, decision left open when evidence is missing, correct next owner,
whether the cited record supports the claim, and whether a clean order is
worded as a promise ("on track", "can ship"). The last one is also a code
guardrail: such a draft is sent back to Claude.

## Resumable runs (Days 6–8)

Run state lives in SQLite at `data/planner.db` (override with `CABINET_DB`).
Add `data/` to `.gitignore`. The API starts a built-in worker and queues a
first handoff for every order on startup. It uses Claude when credentials are
found and the rules otherwise (`CABINET_DRAFTER=rules|claude|auto`).

- **Waiting for data.** If a source is missing (SO-104's quality feed), the
  case is `WAITING_FOR_DATA` and the order view says what it waits for.
- **Updates.** `POST /api/orders/{id}/updates` with
  `{"source": "quality_holds", "record": [...], "event_id": "..."}`, the demo
  buttons in the order view, or `python -m api.simulate SO-104 quality-hold`.
  The update is stored, laid over the snapshot, and a redraft job is queued.
- **One revision per update.** An update already received (same event ID, or
  the same content for the same order and source) is acknowledged as a
  duplicate and drafts nothing. Each job writes at most one handoff version
  (`UNIQUE(order_id, trigger)`), even if two workers run it.
- **What changed** is computed in code by comparing the new version with the
  previous one: rule result, recommendation, next owner, which sources went
  from missing to read, and which evidence was resolved or is new.
- **Restart.** A worker claims a job with a lease (120 s, `CABINET_LEASE_SECONDS`).
  If it dies, the job goes back to whichever worker comes next once the lease
  expires. A failing draft is retried up to 3 times, then marked failed.

Quick scripted walk-through (no cost, a few seconds):

    python -m api.demo_resume                   # or --drafter claude

Real process kill, for a screen recording (three PowerShell windows, venv active):

    # 1: API without its built-in worker
    $env:CABINET_INPROCESS_WORKER="0"; $env:CABINET_LEASE_SECONDS="15"
    python -m uvicorn api.main:app --port 8000
    # 2: a separate worker that pauses 20 s inside each job
    $env:CABINET_LEASE_SECONDS="15"; python -m api.worker --slow 20
    # 3: send the quality update, then press Ctrl+C in window 2 during the pause
    python -m api.simulate SO-104 quality-hold --event-id QE-104-1
    # restart window 2; about 15 s later it resumes the job and writes v2
    # run the same simulate command again: "duplicate", no v3

`python -m api.simulate --reset` clears run state (not the snapshot).

## Tester demo (Days 9–14)

`CABINET_DEMO=1` turns on demo mode: drafting defaults to rules (no API cost),
`POST /api/demo/reset` restores the five orders, and starting tester task 1
resets automatically. If you turn Claude on in the demo
(`CABINET_DRAFTER=claude` + `ANTHROPIC_API_KEY` as a host secret),
`CABINET_CLAUDE_DAILY_LIMIT` caps Claude runs per UTC day; past it, drafts
fall back to rules.

Tester mode: open `/?tester=P1` (add `&round=2` for the repeat). A task bar
shows three tasks one at a time and records start, orders opened and answers.
Results: `/?token=<CABINET_ADMIN_TOKEN>#/study-results`, or
`/api/study/results?token=...&format=csv`. Demo controls are hidden from testers.

Deploy: `Dockerfile` builds the UI and runs the API; `render.yaml` is a Render
blueprint (free plan) with demo defaults and a generated admin token. The free
plan's disk is wiped on redeploy, so download the results CSV after each session.

### Hooks for the next phases

- **Resumable runs (Days 6–8):** the snapshot is re-read per request, so a
  simulated quality update can be written to a store and picked up. SQLite
  run state would sit behind `api/main.adapter()`. `RunState` in
  `handoff_agent.py` already collects everything a run saw (sources read,
  evidence, attempts), and `main.HANDOFFS` is the in-memory store to replace.

### Regenerate UI fixtures

The UI tests use JSON produced by the real API. After changing
`planner_view.py`, refresh them from the project root:

    python -c "import json; from api.main import adapter; from api.planner_view import queue, order_view; a=adapter(); json.dump({'as_of':a.as_of.isoformat(),'orders':queue(a)},open('web/src/__fixtures__/queue.json','w'),indent=1); json.dump({o:order_view(a,o) for o in a.orders},open('web/src/__fixtures__/orders.json','w'),indent=1)"
