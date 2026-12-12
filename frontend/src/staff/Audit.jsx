import { useState } from "react";
import { api, fmtTime } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function Audit({ token, role }) {
  const [f, setF] = useState({ tool: "", principal_id: "", call_id: "", outcome: "", text: "" });
  const [q, setQ] = useState(f);
  const { data, error } = useLoad(() => {
    const params = new URLSearchParams(Object.entries(q).filter(([, v]) => v));
    return api(`/api/audit?${params}`, { token });
  }, [token, q]);
  if (role === "STAFF") return <div className="stack"><h1>Audit log</h1><p className="muted">Approvers and partners can search the audit log.</p></div>;
  return (
    <div className="stack">
      <h1>Audit log</h1>
      <p className="muted small">Every action, including failures, in a per-firm hash chain. Editing or deleting any past event breaks the chain.</p>
      {data && <p className={data.chain_ok ? "success" : "error"}>{data.chain_ok ? "✓ Hash chain intact" : `✗ Chain broken at event #${data.first_bad_seq}`}</p>}
      <form className="row wrap" onSubmit={(e) => { e.preventDefault(); setQ(f); }}>
        <select value={f.tool} onChange={(e) => setF({ ...f, tool: e.target.value })}>
          <option value="">any tool</option>
          {["get_pending", "propose_promise", "commit_promise", "record_turn", "send_upload_link", "receive_upload", "list_callback_slots", "book_callback", "escalate", "open_call", "create_call_link", "end_call", "sync_tracker", "run_sweep", "edit_draft", "approve_draft", "reject_draft", "dispatch_outbox", "login", "ask", "resolve_escalation", "audit_search"].map((t) => <option key={t}>{t}</option>)}
        </select>
        <select value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })}><option value="">any outcome</option><option>ok</option><option>error</option></select>
        <input placeholder="who (id)" value={f.principal_id} onChange={(e) => setF({ ...f, principal_id: e.target.value })} />
        <input placeholder="call id" value={f.call_id} onChange={(e) => setF({ ...f, call_id: e.target.value })} />
        <input placeholder="text" value={f.text} onChange={(e) => setF({ ...f, text: e.target.value })} />
        <button className="primary">Search</button>
      </form>
      {error && <p className="error">{error}</p>}
      <div className="card">
        <table className="audit"><thead><tr><th>#</th><th>When</th><th>Who</th><th>Tool</th><th>Outcome</th><th>Details</th></tr></thead>
          <tbody>{data?.events.map((e) => (
            <tr key={e.seq}>
              <td>{e.seq}</td><td className="small">{fmtTime(e.at)}</td>
              <td className="small">{e.principal_kind.toLowerCase()}<br />{e.principal_id}</td>
              <td><code>{e.tool}</code></td>
              <td><span className={`pill ${e.outcome === "ok" ? "s-CONFIRMED" : "bad"}`}>{e.outcome}</span></td>
              <td><details><summary className="small">{e.outcome === "error" ? (e.result.reason || e.result.code) : "show"}</summary><pre>{JSON.stringify({ args: e.args, result: e.result, call_id: e.call_id, hash: e.hash.slice(0, 16) + "…" }, null, 1)}</pre></details></td>
            </tr>
          ))}</tbody></table>
      </div>
    </div>
  );
}
