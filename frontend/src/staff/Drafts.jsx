import { useState } from "react";
import { api, fmtTime } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function Drafts({ token, role }) {
  const drafts = useLoad(() => api("/api/drafts", { token }), [token]);
  const outbox = useLoad(() => api("/api/outbox", { token }), [token]);
  const mailbox = useLoad(() => api("/api/dev/mailbox", { token }).catch(() => null), [token]);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [editing, setEditing] = useState(null);
  const canApprove = role === "APPROVER" || role === "PARTNER";

  const reload = () => { drafts.reload(); outbox.reload(); mailbox.reload(); };
  // ok: a message, or a function of the result that returns one.
  const act = async (fn, ok) => {
    setErr(""); setMsg("");
    try {
      const r = await fn();
      setMsg(typeof ok === "function" ? ok(r) : ok);
      reload();
    } catch (e) { setErr(e.message); }
  };
  const sweep = () => act(() => api("/api/sweep", { method: "POST", token }),
    (r) => `Sweep done: ${r.drafts_created} new draft(s), ${r.promises_broken} broken promise(s), ${r.promises_fulfilled} fulfilled.`);

  return (
    <div className="stack">
      <div className="page-head">
        <h1>Reminders & outbox</h1>
        <div className="row">
          <button onClick={sweep} disabled={!canApprove} title={canApprove ? "" : "Approvers and partners run the sweep"}>Run weekly sweep now</button>
          <button onClick={() => act(() => api("/api/outbox/dispatch", { method: "POST", token }), (r) => `Outbox: ${r.sent} sent, ${r.held} held, ${r.failed} failed.`)} disabled={!canApprove}>Retry outbox</button>
        </div>
      </div>
      <p className="muted small">The sweep only writes drafts. Nothing is emailed until an approver approves it.{!canApprove && " You are signed in as staff: you can edit drafts but not approve them."}</p>
      {msg && <p className="success">{msg}</p>}
      {(err || drafts.error) && <p className="error">{err || drafts.error}</p>}
      <section className="card">
        <h3>Drafts</h3>
        {drafts.data?.drafts.length === 0 && <p className="muted">No drafts. Run the sweep.</p>}
        {drafts.data?.drafts.map((d) => (
          <div key={d.id} className="draft">
            <div className="row between">
              <div><b>{d.subject}</b> → {d.to_email} <span className={`pill s-${d.status}`}>{d.status}</span></div>
              <span className="muted small">{fmtTime(d.created_at)}{d.decided_by && ` · ${d.status.toLowerCase()} by ${d.decided_by}`}</span>
            </div>
            {editing?.id === d.id ? (
              <div className="stack">
                <input value={editing.subject} onChange={(e) => setEditing({ ...editing, subject: e.target.value })} />
                <textarea rows={9} value={editing.body} onChange={(e) => setEditing({ ...editing, body: e.target.value })} />
                <div className="row">
                  <button className="primary" onClick={() => act(() => api(`/api/drafts/${d.id}`, { method: "PUT", token, body: { subject: editing.subject, body: editing.body } }).then(() => setEditing(null)), "Draft saved.")}>Save</button>
                  <button onClick={() => setEditing(null)}>Cancel</button>
                </div>
              </div>
            ) : <pre className="mail">{d.body}</pre>}
            {d.status === "DRAFT" && editing?.id !== d.id && (
              <div className="row">
                <button onClick={() => setEditing(d)}>Edit</button>
                <button className="primary" disabled={!canApprove} onClick={() => act(() => api(`/api/drafts/${d.id}/approve`, { method: "POST", token }), "Approved and sent.")}>Approve & send</button>
                <button className="danger" disabled={!canApprove} onClick={() => act(() => api(`/api/drafts/${d.id}/reject`, { method: "POST", token }), "Rejected.")}>Reject</button>
              </div>
            )}
          </div>
        ))}
      </section>
      <section className="card">
        <h3>Outbox</h3>
        <table><thead><tr><th>To</th><th>Subject</th><th>Kind</th><th>Status</th><th>When</th></tr></thead>
          <tbody>{outbox.data?.emails.map((e) => (
            <tr key={e.id}><td>{e.to_email}</td><td>{e.subject}</td><td className="small">{e.draft_id ? "approved reminder" : "upload link (on call)"}</td>
              <td><span className={`pill s-${e.status}`}>{e.status}</span>{e.last_error && <div className="error small">{e.last_error}</div>}</td><td className="small">{fmtTime(e.sent_at || e.created_at)}</td></tr>
          ))}</tbody></table>
      </section>
      {mailbox.data && (
        <section className="card">
          <h3>Dev mailbox</h3>
          <p className="muted small">MAIL_BACKEND=console: mail is not really sent, it is kept here. Set SMTP settings to send for real.</p>
          {mailbox.data.length === 0 && <p className="muted">Empty.</p>}
          {mailbox.data.map((m) => (
            <details key={m.id}><summary>{m.to} — {m.subject}</summary><pre className="mail">{m.body}</pre></details>
          ))}
        </section>
      )}
    </div>
  );
}
