// Fixtures are generated from the real API: see README "Regenerate UI fixtures".
import { render, screen, within, fireEvent, waitFor } from "@testing-library/react";
import App from "./App";
import queue from "./__fixtures__/queue.json";
import orders from "./__fixtures__/orders.json";
import handoffV1 from "./__fixtures__/handoff_v1.json";
import handoffV2 from "./__fixtures__/handoff_v2.json";
import duplicate from "./__fixtures__/update_duplicate.json";

let handoffBody: unknown = handoffV1;

beforeEach(() => {
  window.location.hash = "";
  handoffBody = handoffV1;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const reply = (body: unknown, status = 200) =>
      ({ ok: status < 400, status, statusText: "", json: async () => body }) as Response;
    if (url === "/api/health") return reply({ ok: true, claude: { configured: true, model: "claude-opus-5-5" } });
    if (url.endsWith("/handoff")) return reply(handoffBody, init?.method === "POST" ? 202 : 200);
    if (url.endsWith("/updates")) return reply(duplicate, 202);
    const id = url.match(/\/api\/orders\/(.+)$/)?.[1];
    const body = url === "/api/queue" ? queue : (orders as Record<string, unknown>)[decodeURIComponent(id ?? "")];
    return { ok: body !== undefined, status: body ? 200 : 404, statusText: "", json: async () => body } as Response;
  }));
});
afterEach(() => vi.unstubAllGlobals());

test("queue shows all five orders with blocker and next owner", async () => {
  render(<App />);
  const table = await screen.findByRole("table", { name: "Order queue" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(5);
  const so104 = rows.find((r) => r.textContent?.includes("SO-104"))!;
  expect(so104).toHaveTextContent("Needs data");
  expect(so104).toHaveTextContent("Missing data: Quality system");
  expect(so104).toHaveTextContent("Production planning");
});

test("opening SO-104 explains the missing quality record without reading code", async () => {
  render(<App />);
  fireEvent.click(await screen.findByText("SO-104"));
  const detail = await screen.findByRole("article", { name: "Order SO-104" });
  expect(detail).toHaveTextContent("Decision open: evidence missing");
  expect(detail).toHaveTextContent("No quality feed supplied; missing is not the same as no holds.");
  expect(detail).toHaveTextContent("Production planning");
  const sources = within(detail).getByRole("region", { name: "Sources checked" });
  expect(sources).toHaveTextContent("Quality holds: Not received");
  expect(sources).toHaveTextContent("Shipment plan: Read");
  expect(window.location.hash).toBe("#/orders/SO-104");
});

test("a link to an order opens it directly", async () => {
  window.location.hash = "#/orders/SO-103";
  render(<App />);
  const detail = await screen.findByRole("article", { name: "Order SO-103" });
  expect(detail).toHaveTextContent("Quality hold QH-103-FINISH");
  expect(detail).toHaveTextContent("Do not promise shipment");
});

test("no-flag order is not presented as a guarantee", async () => {
  window.location.hash = "#/orders/SO-100";
  render(<App />);
  const detail = await screen.findByRole("article", { name: "Order SO-100" });
  expect(detail).toHaveTextContent("not a guarantee");
});

test("handoff shows Claude next to the rules-only version and the waiting state", async () => {
  window.location.hash = "#/orders/SO-104";
  render(<App />);
  const panel = await screen.findByRole("region", { name: "Planner handoff" });
  await within(panel).findByText(/Passed code checks/);
  expect(panel).toHaveTextContent("Planner handoff · v1");
  expect(panel).toHaveTextContent("Waiting for Quality holds");
  expect(panel).toHaveTextContent("Claude (claude-opus-5-5)");
  expect(panel).toHaveTextContent("Rules only");
  expect(panel).toHaveTextContent("the quality feed for this order never arrived");
  expect(panel).toHaveTextContent("Claude inspected: Quality holds (missing) → Rule checks");
  expect(within(panel).getByRole("button", { name: "Redraft with Claude" })).toBeEnabled();
});

test("revised handoff explains what changed, and a replayed update is reported as a duplicate", async () => {
  handoffBody = handoffV2;
  window.location.hash = "#/orders/SO-104";
  render(<App />);
  const panel = await screen.findByRole("region", { name: "Planner handoff" });
  const changes = await within(panel).findByRole("region", { name: "What changed" });
  expect(changes).toHaveTextContent("What changed since v1");
  expect(changes).toHaveTextContent("Recommendation: Decision open → Do not promise.");
  expect(changes).toHaveTextContent("Next owner: Production planning → Quality.");
  expect(panel).not.toHaveTextContent("Waiting for Quality holds");
  fireEvent.click(within(panel).getByRole("button", { name: "Quality record: active hold" }));
  await waitFor(() => expect(within(panel).getByRole("status")).toHaveTextContent(
    "Update QE-SO-104-hold was already received. No new handoff."));
});
