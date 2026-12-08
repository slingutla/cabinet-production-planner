import type { Status } from "./types";

const TEXT: Record<Status, string> = { AT_RISK: "At risk", NEEDS_DATA: "Needs data", NO_FLAG: "No flag" };

export function StatusBadge({ status }: { status: Status }) {
  return <span className={`badge badge-${status.toLowerCase()}`}>{TEXT[status]}</span>;
}
