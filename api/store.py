"""SQLite run state: cases, handoff versions, incoming record updates, and a job queue.

Why each table exists:
- events: every simulated or real record update, keyed so the same update can
  arrive twice and be applied once (idempotency).
- overlays: the latest record per (order, source) from those updates, laid over
  the base snapshot. This is what the rules and Claude read.
- jobs: work for the worker. A job claimed by a worker holds a lease; if the
  worker dies, the lease expires and another worker picks the job up.
- handoffs: every handoff version with the code-computed "what changed" note.
  UNIQUE(order_id, trigger) means a job that runs twice still writes one version.
- cases: per-order state, e.g. WAITING_FOR_DATA on quality_holds.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cabinet_agent import SnapshotAdapter

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "planner.db"
LEASE_SECONDS = float(os.environ.get("CABINET_LEASE_SECONDS", "120"))

# source_id (what Claude and updates name) -> key in the snapshot order record
SOURCE_KEYS = {
    "sales_order": "order",
    "shipment_plan": "shipment",
    "material_allocation": "materials",
    "work_order_routing": "operations",
    "quality_holds": "holds",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id    TEXT PRIMARY KEY,
    order_id    TEXT NOT NULL,
    source      TEXT NOT NULL,
    payload     TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    received_at REAL NOT NULL,
    UNIQUE(order_id, source, payload_hash)
);
CREATE TABLE IF NOT EXISTS overlays (
    order_id TEXT NOT NULL,
    source   TEXT NOT NULL,
    record   TEXT NOT NULL,
    event_id TEXT NOT NULL,
    PRIMARY KEY (order_id, source)
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id    TEXT NOT NULL,
    trigger     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'queued',
    attempts    INTEGER NOT NULL DEFAULT 0,
    worker      TEXT,
    lease_until REAL,
    error       TEXT,
    created_at  REAL NOT NULL,
    finished_at REAL,
    UNIQUE(order_id, trigger)
);
CREATE TABLE IF NOT EXISTS handoffs (
    order_id     TEXT NOT NULL,
    version      INTEGER NOT NULL,
    trigger      TEXT NOT NULL,
    created_at   REAL NOT NULL,
    drafter      TEXT NOT NULL,
    rules_status TEXT NOT NULL,
    handoff      TEXT NOT NULL,
    changes      TEXT NOT NULL,
    sources      TEXT NOT NULL,
    evidence     TEXT NOT NULL,
    run          TEXT,
    PRIMARY KEY (order_id, version),
    UNIQUE(order_id, trigger)
);
CREATE TABLE IF NOT EXISTS usage (
    day   TEXT PRIMARY KEY,
    claude_runs INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS study_events (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    tester TEXT NOT NULL,
    task   TEXT NOT NULL,
    kind   TEXT NOT NULL,
    at     REAL NOT NULL,
    data   TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS cases (
    order_id   TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    waiting_on TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);
"""


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def db_path() -> Path:
    return Path(os.environ.get("CABINET_DB", DEFAULT_DB))


class Store:
    def __init__(self, path: Path | str | None = None, base_snapshot: dict | None = None):
        self.path = Path(path) if path else db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.base_snapshot = base_snapshot
        with self.session() as db:
            db.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)  # autocommit; explicit BEGIN
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=30000")
        return db

    @contextmanager
    def session(self):
        db = self.connect()
        try:
            yield db
        finally:
            db.close()

    # ---- snapshot with updates applied -------------------------------------------------
    def effective_snapshot(self, base: dict | None = None) -> dict:
        snap = copy.deepcopy(base if base is not None else self.base_snapshot)
        with self.session() as db:
            for row in db.execute("SELECT order_id, source, record FROM overlays"):
                if row["order_id"] in snap["orders"]:
                    snap["orders"][row["order_id"]][SOURCE_KEYS[row["source"]]] = json.loads(row["record"])
        return snap

    def adapter(self, base: dict | None = None) -> SnapshotAdapter:
        return SnapshotAdapter(self.effective_snapshot(base))

    # ---- updates (idempotent) ----------------------------------------------------------
    def ingest_update(self, order_id: str, source: str, record: Any, event_id: str | None = None,
                      now: float | None = None) -> dict:
        """Record an update and queue a redraft. The same update twice is applied once."""
        if source not in SOURCE_KEYS:
            raise ValueError(f"Unknown source {source}; expected one of {sorted(SOURCE_KEYS)}")
        now = now or time.time()
        payload = _dumps(record)
        payload_hash = hashlib.sha256(payload.encode()).hexdigest()
        event_id = event_id or f"{order_id}:{source}:{payload_hash[:12]}"
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            dup = db.execute(
                "SELECT event_id FROM events WHERE event_id=? OR (order_id=? AND source=? AND payload_hash=?)",
                (event_id, order_id, source, payload_hash)).fetchone()
            if dup:
                db.execute("ROLLBACK")
                return {"status": "duplicate", "event_id": dup["event_id"],
                        "note": "This update was already received; no new handoff was drafted."}
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)",
                       (event_id, order_id, source, payload, payload_hash, now))
            db.execute("INSERT OR REPLACE INTO overlays VALUES (?,?,?,?)",
                       (order_id, source, payload, event_id))
            trigger = f"update:{event_id}"
            db.execute("INSERT OR IGNORE INTO jobs(order_id, trigger, created_at) VALUES (?,?,?)",
                       (order_id, trigger, now))
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()
        return {"status": "accepted", "event_id": event_id, "trigger": trigger}

    def event(self, event_id: str) -> dict | None:
        with self.session() as db:
            row = db.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        return dict(row) if row else None

    # ---- job queue -----------------------------------------------------------------------
    def enqueue(self, order_id: str, trigger: str, now: float | None = None) -> None:
        with self.session() as db:
            db.execute("INSERT OR IGNORE INTO jobs(order_id, trigger, created_at) VALUES (?,?,?)",
                       (order_id, trigger, now or time.time()))

    def claim_job(self, worker: str, now: float | None = None, lease: float = LEASE_SECONDS) -> dict | None:
        """Take the oldest queued job, or a running job whose worker's lease expired."""
        now = now or time.time()
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM jobs WHERE status='queued' OR (status='running' AND lease_until < ?) "
                "ORDER BY job_id LIMIT 1", (now,)).fetchone()
            if row is None:
                db.execute("COMMIT")
                return None
            db.execute("UPDATE jobs SET status='running', worker=?, lease_until=?, attempts=attempts+1 "
                       "WHERE job_id=?", (worker, now + lease, row["job_id"]))
            db.execute("COMMIT")
            job = dict(row)
            job.update(status="running", worker=worker, lease_until=now + lease, attempts=row["attempts"] + 1)
            return job
        except Exception:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def job(self, job_id: int) -> dict | None:
        with self.session() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def jobs(self, order_id: str | None = None) -> list[dict]:
        with self.session() as db:
            q = "SELECT * FROM jobs" + (" WHERE order_id=?" if order_id else "") + " ORDER BY job_id"
            return [dict(r) for r in db.execute(q, (order_id,) if order_id else ())]

    def fail_job(self, job: dict, error: str, max_attempts: int = 3) -> None:
        status = "failed" if job["attempts"] >= max_attempts else "queued"
        with self.session() as db:
            db.execute("UPDATE jobs SET status=?, error=?, lease_until=NULL WHERE job_id=? AND worker=?",
                       (status, error[:500], job["job_id"], job["worker"]))

    def complete_job(self, job: dict, handoff_row: dict, case_state: str, waiting_on: list[str],
                     now: float | None = None) -> dict:
        """Write the handoff version, case state and job status in one transaction.

        If another worker already finished this job (e.g. after our lease expired),
        nothing new is written and the existing version is returned.
        """
        now = now or time.time()
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT version FROM handoffs WHERE order_id=? AND trigger=?",
                                  (job["order_id"], job["trigger"])).fetchone()
            if existing:
                db.execute("UPDATE jobs SET status='done', finished_at=COALESCE(finished_at, ?) WHERE job_id=?",
                           (now, job["job_id"]))
                db.execute("COMMIT")
                return {"version": existing["version"], "written": False}
            version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM handoffs WHERE order_id=?",
                                 (job["order_id"],)).fetchone()[0]
            db.execute("INSERT INTO handoffs VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                job["order_id"], version, job["trigger"], now, handoff_row["drafter"],
                handoff_row["rules_status"], _dumps(handoff_row["handoff"]),
                _dumps(handoff_row["changes"]), _dumps(handoff_row["sources"]),
                _dumps(handoff_row["evidence"]), _dumps(handoff_row.get("run"))))
            db.execute("INSERT OR REPLACE INTO cases VALUES (?,?,?,?)",
                       (job["order_id"], case_state, _dumps(waiting_on), now))
            db.execute("UPDATE jobs SET status='done', finished_at=?, error=NULL WHERE job_id=?",
                       (now, job["job_id"]))
            db.execute("COMMIT")
            return {"version": version, "written": True}
        except Exception:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    # ---- reads -------------------------------------------------------------------------
    def handoffs(self, order_id: str) -> list[dict]:
        with self.session() as db:
            rows = db.execute("SELECT * FROM handoffs WHERE order_id=? ORDER BY version", (order_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("handoff", "changes", "sources", "evidence", "run"):
                d[k] = json.loads(d[k]) if d[k] else None
            out.append(d)
        return out

    def latest_handoff(self, order_id: str) -> dict | None:
        h = self.handoffs(order_id)
        return h[-1] if h else None

    def case(self, order_id: str) -> dict | None:
        with self.session() as db:
            row = db.execute("SELECT * FROM cases WHERE order_id=?", (order_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["waiting_on"] = json.loads(d["waiting_on"])
        return d

    # ---- Claude usage cap ---------------------------------------------------------------
    def take_claude_run(self, limit: int | None, now: float | None = None) -> bool:
        """Count one Claude run against today's limit. False means the limit is reached."""
        day = time.strftime("%Y-%m-%d", time.gmtime(now or time.time()))
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT claude_runs FROM usage WHERE day=?", (day,)).fetchone()
            used = row["claude_runs"] if row else 0
            if limit is not None and used >= limit:
                db.execute("ROLLBACK")
                return False
            db.execute("INSERT INTO usage(day, claude_runs) VALUES (?,1) "
                       "ON CONFLICT(day) DO UPDATE SET claude_runs=claude_runs+1", (day,))
            db.execute("COMMIT")
            return True
        except Exception:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def claude_runs_today(self) -> int:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self.session() as db:
            row = db.execute("SELECT claude_runs FROM usage WHERE day=?", (day,)).fetchone()
        return row["claude_runs"] if row else 0

    # ---- tester study ----------------------------------------------------------------------
    def add_study_event(self, tester: str, task: str, kind: str, data: dict, now: float | None = None) -> None:
        with self.session() as db:
            db.execute("INSERT INTO study_events(tester, task, kind, at, data) VALUES (?,?,?,?,?)",
                       (tester, task, kind, now or time.time(), _dumps(data)))

    def study_events(self) -> list[dict]:
        with self.session() as db:
            rows = db.execute("SELECT * FROM study_events ORDER BY id").fetchall()
        return [dict(r) | {"data": json.loads(r["data"])} for r in rows]

    def reset(self) -> None:
        """Clear run state (handoffs, updates, jobs). Keeps usage counts and study results."""
        with self.session() as db:
            for t in ("events", "overlays", "jobs", "handoffs", "cases"):
                db.execute(f"DELETE FROM {t}")
