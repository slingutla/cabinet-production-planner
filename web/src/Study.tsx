import { useEffect, useState } from "react";

interface Task { id: string; prompt: string; order_field: boolean }
interface TaskList { tasks: Task[]; teams: string[]; decisions: string[]; orders: string[] }

const params = new URLSearchParams(window.location.search);
export const TESTER = params.get("tester")?.slice(0, 40) ?? null;
const ROUND = params.get("round") ?? "1";

export function studyEvent(task: string, kind: "start" | "view" | "answer", data: Record<string, string> = {}) {
  if (!TESTER) return Promise.resolve();
  return fetch("/api/study/event", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tester: TESTER, task, kind, data: { round: ROUND, ...data } }),
  }).then(() => undefined);
}

let activeTask: string | null = null;
export function recordView(orderId: string) {
  if (activeTask) void studyEvent(activeTask, "view", { order_id: orderId });
}

export function StudyBar({ onTaskStart }: { onTaskStart: () => void }) {
  const [list, setList] = useState<TaskList | null>(null);
  const [idx, setIdx] = useState(0);
  const [working, setWorking] = useState(false);
  const [answer, setAnswer] = useState<Record<string, string>>({});

  useEffect(() => {
    fetch("/api/study/tasks").then((r) => r.json()).then(setList).catch(() => undefined);
  }, []);
  if (!TESTER || !list) return null;
  const task = list.tasks[idx];

  if (!task) {
    return <div className="study done" role="region" aria-label="Tester task"><p className="strong">All done. Thank you!</p></div>;
  }

  const start = () => {
    activeTask = task.id;
    void studyEvent(task.id, "start").then(() => {
      setWorking(true);
      setAnswer({});
      onTaskStart();
    });
  };
  const submit = () => {
    activeTask = null;
    void studyEvent(task.id, "answer", answer).then(() => {
      setWorking(false);
      setIdx(idx + 1);
    });
  };
  const pick = (k: string, options: string[], label: string) => (
    <label className="field">
      {label}
      <select value={answer[k] ?? ""} onChange={(e) => setAnswer({ ...answer, [k]: e.target.value })}>
        <option value="" disabled>Choose…</option>
        {options.map((o) => <option key={o}>{o}</option>)}
      </select>
    </label>
  );
  const ready = !!answer.decision && !!answer.owner && (!task.order_field || !!answer.order);

  return (
    <div className="study" role="region" aria-label="Tester task">
      <p className="small muted">Task {idx + 1} of {list.tasks.length}</p>
      <p className="strong">{task.prompt}</p>
      {!working ? (
        <button type="button" className="primary" onClick={start}>Start task</button>
      ) : (
        <div className="row wrap">
          {task.order_field && pick("order", list.orders, "Order")}
          {pick("decision", list.decisions, "Can you promise it?")}
          {pick("owner", list.teams, "Who acts next?")}
          <label className="field grow">
            What is missing or what changed? (optional)
            <input value={answer.note ?? ""} onChange={(e) => setAnswer({ ...answer, note: e.target.value })} />
          </label>
          <button type="button" className="primary" disabled={!ready} onClick={submit}>Submit answer</button>
        </div>
      )}
    </div>
  );
}

interface Row {
  tester: string; round: string; task: string; seconds: number; correct: boolean | null;
  owner_correct: boolean | null; orders_opened: string[]; answer: Record<string, string>;
}

export function StudyResults() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const token = new URLSearchParams(window.location.search).get("token");
  const q = token ? `?token=${encodeURIComponent(token)}` : "";
  useEffect(() => {
    fetch(`/api/study/results${q}`)
      .then(async (r) => (r.ok ? r.json() : Promise.reject(new Error((await r.json()).detail))))
      .then((d) => setRows(d.rows))
      .catch((e: Error) => setError(e.message));
  }, [q]);
  return (
    <div className="app">
      <h1>Tester results</h1>
      <p className="small"><a href={`/api/study/results${q}${q ? "&" : "?"}format=csv`}>Download CSV</a></p>
      {error && <p className="error">{error}</p>}
      {rows && (
        <table className="queue">
          <thead><tr><th>Tester</th><th>Round</th><th>Task</th><th>Seconds</th><th>Correct</th><th>Owner right</th><th>Orders opened</th><th>Answer</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td>{r.tester}</td><td>{r.round}</td><td>{r.task}</td><td>{r.seconds}</td>
                <td>{r.correct ? "yes" : "no"}</td><td>{r.owner_correct ? "yes" : "no"}</td>
                <td>{r.orders_opened.filter(Boolean).join(", ")}</td>
                <td className="small">{[r.answer.order, r.answer.decision, r.answer.owner, r.answer.note].filter(Boolean).join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
