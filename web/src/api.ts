import type { OrderView, QueueResponse } from "./types";

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} for ${path}`);
  return res.json() as Promise<T>;
}

export const fetchQueue = () => get<QueueResponse>("/api/queue");
export const fetchOrder = (id: string) => get<OrderView>(`/api/orders/${encodeURIComponent(id)}`);

export const fetchHealth = () => get<import("./types").Health>("/api/health");

export const fetchHandoff = (id: string) =>
  get<import("./types").HandoffHistory>(`/api/orders/${encodeURIComponent(id)}/handoff`);

async function post<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `${res.status} ${res.statusText}`);
  return data as T;
}

export const requestHandoff = (id: string) =>
  post<import("./types").HandoffHistory>(`/api/orders/${encodeURIComponent(id)}/handoff`);

export const postUpdate = (id: string, source: string, record: unknown, eventId?: string) =>
  post<import("./types").UpdateResult>(`/api/orders/${encodeURIComponent(id)}/updates`, {
    source, record, ...(eventId ? { event_id: eventId } : {}),
  });
