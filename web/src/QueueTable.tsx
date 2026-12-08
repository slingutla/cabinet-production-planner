import type { QueueRow } from "./types";
import { StatusBadge } from "./StatusBadge";
import { daysLabel, shortDate } from "./format";

interface Props {
  rows: QueueRow[];
  selected: string | null;
  onSelect: (id: string) => void;
}

export function QueueTable({ rows, selected, onSelect }: Props) {
  return (
    <table className="queue" aria-label="Order queue">
      <thead>
        <tr>
          <th>Order</th>
          <th>Status</th>
          <th>Ship date</th>
          <th>Blocker</th>
          <th>Next owner</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr
            key={r.order_id}
            className={r.order_id === selected ? "selected" : undefined}
            onClick={() => onSelect(r.order_id)}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelect(r.order_id)}
            tabIndex={0}
            aria-selected={r.order_id === selected}
          >
            <td className="mono strong">{r.order_id}</td>
            <td>
              <StatusBadge status={r.status} />
              {r.case?.state === "WAITING_FOR_DATA" && (
                <div className="small case-wait">Waiting for data</div>
              )}
            </td>
            <td>
              <div>{shortDate(r.promise_ship)}</div>
              <div className="muted small">pack by {shortDate(r.pack_by)} · {daysLabel(r.days_to_pack)}</div>
            </td>
            <td>
              {r.blocker ? (
                <>
                  <div>{r.blocker.title}</div>
                  <div className="muted small">{r.blocker.source}</div>
                </>
              ) : (
                <span className="muted">None found</span>
              )}
            </td>
            <td>{r.next_owner ?? <span className="muted">No action</span>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
