import { useState } from "react";
import { api } from "../api.js";

const EXAMPLES = ["Who hasn't sent Form 16?", "Anything overdue?", "Which promises were broken?", "Open escalations?", "What is pending from Ravi?"];

export default function Ask({ token, role }) {
  const [q, setQ] = useState("");
  const [a, setA] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (role === "STAFF") return <div className="stack"><h1>Ask</h1><p className="muted">Partner Q&A is for partners and approvers.</p></div>;

  const ask = async (question) => {
    setBusy(true); setError("");
    try { setA(await api("/api/qa", { method: "POST", token, body: { question } })); } catch (e) { setError(e.message); }
    setBusy(false);
  };
  return (
    <div className="stack">
      <h1>Ask about the firm</h1>
      <p className="muted small">Answers come only from this firm's records, and cite them. With Gemini configured it answers in prose; otherwise (or if Gemini cites nothing real) the rules-based fallback answers.</p>
      <form className="row" onSubmit={(e) => { e.preventDefault(); ask(q); }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask a question…" />
        <button className="primary" disabled={busy || !q.trim()}>Ask</button>
      </form>
      <div className="chips">{EXAMPLES.map((x) => <button key={x} className="chip" onClick={() => { setQ(x); ask(x); }}>{x}</button>)}</div>
      {error && <p className="error">{error}</p>}
      {a && (
        <div className="card">
          <div className="muted small">Answered by: {a.engine}</div>
          <pre className="answer">{a.answer}</pre>
          {a.citations.length > 0 && <><h4>Sources</h4>{a.citations.map((c) => <div key={c.id} className="small"><code>{c.id}</code> ({c.kind}): {c.text}</div>)}</>}
        </div>
      )}
    </div>
  );
}
