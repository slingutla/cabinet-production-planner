import { useCallback, useEffect, useRef, useState } from "react";
import { fetchHandoff, postUpdate, requestHandoff } from "./api";
import type { Handoff, HandoffHistory, HandoffRun, Recommendation } from "./types";

const REC_TEXT: Record<Recommendation, string> = {
  DO_NOT_PROMISE: "Do not promise",
  DECISION_OPEN: "Decision open",
  NO_BLOCKER_UNDER_RULES: "No blocker under rules",
};
const REC_CLASS: Record<Recommendation, string> = {
  DO_NOT_PROMISE: "at_risk",
  DECISION_OPEN: "needs_data",
  NO_BLOCKER_UNDER_RULES: "no_flag",
};
export const SOURCE_TEXT: Record<string, string> = {
  sales_order: "Sales order",
  shipment_plan: "Shipment plan",
  material_allocation: "Material allocation",
  work_order_routing: "Work order routing",
  quality_holds: "Quality holds",
};
const TOOL_TEXT: Record<string, string> = {
  get_sales_order: "Sales order",
  get_shipment_plan: "Shipment plan",
  get_allocated_material: "Material allocation",
  get_work_order_operations: "Work order routing",
  get_quality_holds: "Quality holds",
  run_rule_checks: "Rule checks",
};

function triggerText(trigger: string): string {
  if (trigger === "initial") return "first draft";
  if (trigger.startsWith("update:")) return `after update ${trigger.slice(7)}`;
  if (trigger.startsWith("manual:")) return "redrafted on request";
  return trigger;
}

interface Props {
  orderId: string;
  onChanged?: () => void;
}

export function HandoffPanel({ orderId, onChanged }: Props) {
  const [hist, setHist] = useState<HandoffHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const lastVersion = useRef<number | null>(null);

  const load = useCallback(() => {
    fetchHandoff(orderId)
      .then((h) => {
        const v = h.latest?.version ?? null;
        if (lastVersion.current !== null && v !== lastVersion.current) onChanged?.();
        lastVersion.current = v;
        setHist(h);
      })
      .catch((e: Error) => setError(e.message));
  }, [orderId, onChanged]);

  useEffect(() => {
    setHist(null);
    setError(null);
    setNotice(null);
    lastVersion.current = null;
    load();
  }, [orderId, load]);

  // Poll while the worker has jobs for this order.
  useEffect(() => {
    if (!hist || hist.pending_jobs === 0) return;
    const t = setTimeout(load, 1500);
    return () => clearTimeout(t);
  }, [hist, load]);

  const redraft = () => {
    setNotice(null);
    requestHandoff(orderId).then(setHist).catch((e: Error) => setError(e.message));
  };

  const simulate = (kind: "clear" | "hold") => {
    const record = kind === "clear" ? [] : [{ id: `QH-${orderId.split("-")[1]}-DOOR`, status: "ACTIVE" }];
    postUpdate(orderId, "quality_holds", record, `QE-${orderId}-${kind}`)
      .then((r) => {
        setNotice(r.status === "duplicate"
          ? `Update ${r.event_id} was already received. No new handoff.`
          : `Quality update ${r.event_id} received. Redrafting…`);
        setHist(r.history);
      })
      .catch((e: Error) => setError(e.message));
  };

  const busy = (hist?.pending_jobs ?? 0) > 0;
  const latest = hist?.latest;
  const usesClaude = hist?.drafter === "claude";

  return (
    <section className="handoff" aria-label="Planner handoff">
      <div className="row spread">
        <h3>Planner handoff{latest ? ` · v${latest.version}` : ""}</h3>
        <button type="button" className="primary" onClick={redraft} disabled={busy}>
          {busy ? (usesClaude ? "Claude is checking records…" : "Drafting…") : usesClaude ? "Redraft with Claude" : "Redraft"}
        </button>
      </div>
      {hist?.case?.state === "WAITING_FOR_DATA" && (
        <p className="waiting small">
          Waiting for {hist.case.waiting_on.map((s) => SOURCE_TEXT[s] ?? s).join(", ")}. The handoff will be
          redrafted automatically when it arrives.
        </p>
      )}
      {!usesClaude && hist && (
        <p className="muted small dev-hint">Drafting with the rules only. Add ANTHROPIC_API_KEY to .env and restart to use Claude.</p>
      )}
      {error && <p role="alert" className="error small">{error}</p>}
      {notice && <p className="notice small" role="status">{notice}</p>}
      {latest ? (
        <>
          {!latest.changes.first_version && (
            <section className="changes" aria-label="What changed">
              <p className="strong small">What changed since v{latest.version - 1}</p>
              <ul className="small">{latest.changes.lines.map((l, i) => <li key={i}>{l}</li>)}</ul>
            </section>
          )}
          <VersionView v={latest} />
        </>
      ) : (
        !busy && hist && <p className="muted">No handoff yet. Click Redraft to create one.</p>
      )}
      {hist && hist.versions.length > 1 && (
        <details className="small">
          <summary>All versions ({hist.versions.length})</summary>
          <ol className="versions">
            {hist.versions.map((v) => (
              <li key={v.version}>
                v{v.version}, {triggerText(v.trigger)}: {REC_TEXT[v.recommendation]} ({v.drafter})
              </li>
            ))}
          </ol>
        </details>
      )}
      <details className="small demo">
        <summary>Demo: simulate a quality record arriving</summary>
        <div className="row">
          <button type="button" onClick={() => simulate("clear")}>Quality record: no holds</button>
          <button type="button" onClick={() => simulate("hold")}>Quality record: active hold</button>
        </div>
        <p className="muted">Each button sends a fixed event ID, so clicking it twice shows the duplicate being ignored.</p>
      </details>
    </section>
  );
}

function VersionView({ v }: { v: NonNullable<HandoffHistory["latest"]> }) {
  const claude = v.run?.claude ?? null;
  return (
    <>
      {claude && <ClaudeStatus run={claude} />}
      <div className={claude ? "compare" : ""}>
        {claude && (
          <HandoffCard title={`Claude (${claude.model})`} h={claude.outcome === "ACCEPTED" ? claude.handoff : null} />
        )}
        <HandoffCard title={claude ? "Rules only" : `Handoff (${v.drafter})`} h={v.run?.rules_only ?? v.handoff} />
      </div>
      {claude && (
        <p className="small muted">
          Claude inspected:{" "}
          {claude.trace.map((t) => `${TOOL_TEXT[t.tool] ?? t.tool}${t.result === "missing" ? " (missing)" : ""}`).join(" → ") || "nothing"}
        </p>
      )}
      {claude && claude.attempts.some((a) => a.problems.length > 0) && (
        <details className="small">
          <summary>What the code checks rejected</summary>
          <ol>
            {claude.attempts.filter((a) => a.problems.length).map((a, i) => <li key={i}>{a.problems.join(" ")}</li>)}
          </ol>
        </details>
      )}
    </>
  );
}

function ClaudeStatus({ run }: { run: HandoffRun }) {
  return (
    <p className="small muted">
      {run.outcome === "ACCEPTED" && "✓ Passed code checks: decision is at least as cautious as the rules, every citation was read."}
      {run.outcome === "REJECTED" && "✗ Claude's draft failed the code checks. The rules-only version is the handoff."}
      {(run.outcome === "UNAVAILABLE" || run.outcome === "INCOMPLETE") && `Claude did not finish: ${run.note ?? run.outcome}. The rules-only version is the handoff.`}
      {run.repairs > 0 && ` Fixed after ${run.repairs} rejected draft${run.repairs > 1 ? "s" : ""}.`}
    </p>
  );
}

function HandoffCard({ title, h }: { title: string; h: Handoff | null }) {
  return (
    <div className="card">
      <h4>{title}</h4>
      {!h ? (
        <p className="muted">No accepted draft.</p>
      ) : (
        <>
          <span className={`badge badge-${REC_CLASS[h.recommendation]}`}>{REC_TEXT[h.recommendation]}</span>
          <p className="strong">{h.headline}</p>
          <ul className="findings">
            {h.findings.map((f, i) => (
              <li key={i}>
                {f.statement} {f.cites.map((c) => <span key={c} className="cite">{SOURCE_TEXT[c] ?? c}</span>)}
              </li>
            ))}
          </ul>
          <p><span className="muted small">Next owner</span><br /><span className="strong">{h.next_owner}</span>: {h.next_step}</p>
          {h.what_would_change_this && (
            <p className="small"><span className="muted">What would change this: </span>{h.what_would_change_this}</p>
          )}
        </>
      )}
    </div>
  );
}
