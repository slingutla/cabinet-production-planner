import { useState } from "react";
import type { OrderView, Source } from "./types";
import { StatusBadge } from "./StatusBadge";
import { HandoffPanel } from "./HandoffPanel";
import { daysLabel, shortDate } from "./format";

export function OrderDetail({ order, onChanged }: { order: OrderView; onChanged?: () => void }) {
  const b = order.blocker;
  return (
    <article className="detail" aria-label={`Order ${order.order_id}`}>
      <header className={`decision decision-${order.status.toLowerCase()}`}>
        <div className="row">
          <h2 className="mono">{order.order_id}</h2>
          <StatusBadge status={order.status} />
        </div>
        <p className="decision-text">{order.decision}</p>
        <p className="small">{order.explanation}</p>
      </header>

      <section aria-label="Summary">
        <p className="summary">{order.summary}</p>
      </section>

      <section className="dates" aria-label="Ship dates">
        <Fact label="Customer promise" value={shortDate(order.promise_ship)} />
        <Fact label="Pack cutoff" value={shortDate(order.pack_by)} hint={daysLabel(order.days_to_pack)} />
        <Fact label="Truck planned" value={shortDate(order.planned_ship)} hint={order.shipment_id ?? undefined} />
      </section>

      <section className="cards">
        <div className="card">
          <h3>What's blocking</h3>
          {b ? (
            <>
              <p className="strong">{b.title}</p>
              <p>{b.detail}</p>
              <p className="muted small">Evidence {b.id} · {b.source}</p>
            </>
          ) : (
            <p className="muted">No rule fired on the records received.</p>
          )}
        </div>
        <div className="card">
          <h3>Next owner</h3>
          {order.next_owner ? (
            <>
              <p className="strong">{order.next_owner}</p>
              <p>{order.next_step}</p>
              {order.other_owners.length > 0 && (
                <p className="muted small">Also involved: {order.other_owners.join(", ")}</p>
              )}
            </>
          ) : (
            <p className="muted">No follow-up needed under current rules.</p>
          )}
        </div>
      </section>

      <section aria-label="Evidence">
        <h3>Evidence ({order.evidence.length})</h3>
        {order.evidence.length === 0 ? (
          <p className="muted">No findings.</p>
        ) : (
          <ul className="evidence">
            {order.evidence.map((e) => (
              <li key={e.id}>
                <span className="mono muted">{e.id}</span> <StatusBadge status={e.status} />{" "}
                <span className="strong">{e.title}</span>
                <div>{e.detail}</div>
                <div className="muted small">Source: {e.source} · Owner: {e.owner}</div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <HandoffPanel orderId={order.order_id} onChanged={onChanged} />

      <section aria-label="Sources checked">
        <h3>Sources checked</h3>
        <ul className="sources">
          {order.sources.map((s) => <SourceRow key={s.tool} source={s} />)}
        </ul>
      </section>
    </article>
  );
}

function Fact({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="fact">
      <div className="muted small">{label}</div>
      <div className="strong">{value}</div>
      {hint && <div className="muted small">{hint}</div>}
    </div>
  );
}

function SourceRow({ source }: { source: Source }) {
  const [open, setOpen] = useState(false);
  const missing = source.result !== "read";
  return (
    <li className={missing ? "source missing" : "source"}>
      <button type="button" className="linklike" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span aria-hidden>{missing ? "✗" : "✓"}</span> {source.label}:{" "}
        <span className="strong">{missing ? "Not received" : "Read"}</span>
        {source.evidence_ids.length > 0 && (
          <span className="muted small"> · cited by {source.evidence_ids.join(", ")}</span>
        )}
      </button>
      {open && (
        <pre className="record">
          {missing ? "No record was supplied by this source." : JSON.stringify(source.record, null, 2)}
        </pre>
      )}
    </li>
  );
}
