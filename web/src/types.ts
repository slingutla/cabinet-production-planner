// Mirrors api/planner_view.py. Keep in sync when the API changes.
export type Status = "AT_RISK" | "NEEDS_DATA" | "NO_FLAG";

export interface Evidence {
  id: string;
  code: string;
  status: Exclude<Status, "NO_FLAG">;
  source: string;
  detail: string;
  owner: string;
  next_step: string;
  title: string;
}

export interface QueueRow {
  order_id: string;
  status: Status;
  label: string;
  decision: string;
  promise_ship: string | null;
  planned_ship: string | null;
  pack_by: string | null;
  days_to_pack: number | null;
  next_owner: string | null;
  next_step: string | null;
  blocker: Pick<Evidence, "id" | "code" | "title" | "detail" | "source"> | null;
  evidence_count: number;
  missing_sources: string[];
  case?: CaseState | null;
}

export interface Source {
  tool: string;
  label: string;
  result: "read" | "missing" | "not_called";
  record: unknown;
  evidence_ids: string[];
}

export interface OrderView {
  order_id: string;
  as_of: string;
  status: Status;
  label: string;
  decision: string;
  explanation: string;
  promise_ship: string | null;
  planned_ship: string | null;
  pack_by: string | null;
  days_to_pack: number | null;
  shipment_id: string | null;
  blocker: Evidence | null;
  next_owner: string | null;
  next_step: string | null;
  other_owners: string[];
  summary: string;
  evidence: Evidence[];
  sources: Source[];
}

export interface QueueResponse {
  as_of: string;
  orders: QueueRow[];
}

export type Recommendation = "DO_NOT_PROMISE" | "DECISION_OPEN" | "NO_BLOCKER_UNDER_RULES";

export interface Handoff {
  recommendation: Recommendation;
  headline: string;
  findings: { statement: string; cites: string[] }[];
  next_owner: string;
  next_step: string;
  what_would_change_this: string;
}

export interface HandoffRun {
  order_id: string;
  model: string;
  outcome: "ACCEPTED" | "REJECTED" | "UNAVAILABLE" | "INCOMPLETE";
  note: string | null;
  handoff: Handoff | null;
  rules_status: Status | null;
  sources: Record<string, "read" | "missing">;
  trace: { tool: string; result: string }[];
  attempts: { problems: string[] }[];
  repairs: number;
  usage: { input_tokens: number; output_tokens: number };
}

export interface CaseState {
  order_id: string;
  state: "WAITING_FOR_DATA" | "OPEN";
  waiting_on: string[];
  updated_at: number;
}

export interface HandoffVersion {
  version: number;
  trigger: string;
  created_at: number;
  drafter: string;
  rules_status: Status;
  handoff: Handoff;
  changes: { lines: string[]; first_version: boolean };
  run: { claude: HandoffRun | null; rules_only: Handoff } | null;
}

export interface HandoffHistory {
  order_id: string;
  case: CaseState | null;
  pending_jobs: number;
  drafter: string;
  latest: HandoffVersion | null;
  versions: (Pick<HandoffVersion, "version" | "trigger" | "created_at" | "drafter" | "rules_status" | "changes"> & {
    recommendation: Recommendation;
  })[];
}

export interface UpdateResult {
  status: "accepted" | "duplicate";
  event_id: string;
  note?: string;
  history: HandoffHistory;
}

export interface Health {
  ok: boolean;
  drafter: string;
  claude: { configured: boolean; model: string };
}
