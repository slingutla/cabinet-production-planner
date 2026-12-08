import { useCallback, useEffect, useState } from "react";
import { fetchOrder, fetchQueue } from "./api";
import { OrderDetail } from "./OrderDetail";
import { QueueTable } from "./QueueTable";
import type { OrderView, QueueResponse } from "./types";
import { useHashOrder } from "./useHashOrder";
import { shortDate } from "./format";
import { StudyBar, StudyResults, TESTER, recordView } from "./Study";

export default function App() {
  if (window.location.hash.startsWith("#/study-results")) return <StudyResults />;
  return <Planner />;
}

function Planner() {
  const [queue, setQueue] = useState<QueueResponse | null>(null);
  const [order, setOrder] = useState<OrderView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, select] = useHashOrder();
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    fetchQueue().then(setQueue).catch((e: Error) => setError(e.message));
  }, [tick]);

  useEffect(() => {
    if (TESTER) document.body.classList.add("study-mode");
  }, []);

  useEffect(() => {
    if (selected) recordView(selected);
  }, [selected]);

  useEffect(() => {
    if (!selected) {
      setOrder(null);
      return;
    }
    let live = true;
    fetchOrder(selected)
      .then((o) => live && setOrder(o))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [selected, tick]);

  const counts = queue?.orders.reduce<Record<string, number>>((acc, r) => {
    acc[r.status] = (acc[r.status] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="app">
      <header className="top">
        <div>
          <h1>Ship-risk queue</h1>
          <p className="muted small">
            Synthetic data · snapshot {queue ? shortDate(queue.as_of) : "…"} · rules-based checks · source records are never changed
          </p>
        </div>
        {counts && (
          <p className="counts small">
            {counts.AT_RISK ?? 0} at risk · {counts.NEEDS_DATA ?? 0} need data · {counts.NO_FLAG ?? 0} no flag
          </p>
        )}
      </header>
      <StudyBar onTaskStart={refresh} />
      {error && <p role="alert" className="error">Could not load: {error}</p>}
      <main className="layout">
        <section className="left">
          {queue ? (
            <QueueTable rows={queue.orders} selected={selected} onSelect={select} />
          ) : (
            !error && <p className="muted">Loading queue…</p>
          )}
        </section>
        <section className="right">
          {order && order.order_id === selected ? (
            <OrderDetail order={order} onChanged={refresh} />
          ) : (
            <p className="muted placeholder">Select an order to see its blocker, evidence and next owner.</p>
          )}
        </section>
      </main>
    </div>
  );
}
