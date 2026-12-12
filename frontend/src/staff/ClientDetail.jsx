import { api, fmtDate, fmtTime } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function ClientDetail({ token, clientId, onBack }) {
  const { data, error } = useLoad(() => api(`/api/clients/${clientId}`, { token }), [token, clientId]);
  if (!data) return <p className="muted">{error || "Loading…"}</p>;
  const { client } = data;
  return (
    <div className="stack">
      <button className="link" onClick={onBack}>← All clients</button>
      <div className="page-head"><h1>{client.name}</h1><span className="muted">{client.email} · {client.phone} · {client.language}</span></div>
      <div className="grid2">
        <section className="card">
          <h3>Documents (from the tracker)</h3>
          <table><thead><tr><th>Document</th><th>Period</th><th>Due</th><th>Status</th></tr></thead>
            <tbody>{data.requirements.map((r) => (
              <tr key={r.id}><td>{r.doc_label}</td><td>{r.period}</td><td>{fmtDate(r.due_date)}</td><td><span className={`pill s-${r.status}`}>{r.status}</span></td></tr>
            ))}</tbody></table>
        </section>
        <section className="card">
          <h3>Promises</h3>
          {data.promises.length === 0 ? <p className="muted">None yet.</p> : (
            <table><thead><tr><th>Document</th><th>By</th><th>State</th><th>Call</th></tr></thead>
              <tbody>{data.promises.map((p) => (
                <tr key={p.id}><td><code>{p.requirement_id}</code></td><td>{fmtDate(p.promised_date)}</td><td><span className={`pill s-${p.state}`}>{p.state}</span></td><td className="small muted">{p.call_id}</td></tr>
              ))}</tbody></table>
          )}
        </section>
      </div>
      <section className="card">
        <h3>Calls and transcripts</h3>
        {data.calls.length === 0 && <p className="muted">No calls yet.</p>}
        {data.calls.map((c) => (
          <details key={c.id} open={data.calls[0].id === c.id}>
            <summary><b>{fmtTime(c.created_at)}</b> · <span className={`pill s-${c.status}`}>{c.status}</span> · <span className="muted small">{c.id}</span></summary>
            <div className="transcript">
              {c.transcript.map((t) => (
                <div key={t.id} className={`line ${t.speaker}`}>
                  <span className="who">{t.speaker === "AGENT" ? "Assistant" : client.name.split(" ")[0]}</span>
                  <span>{t.text}</span>
                  {t.label && <span className={`label label-${t.label}`}>{t.label}</span>}
                </div>
              ))}
            </div>
          </details>
        ))}
      </section>
      <div className="grid3">
        <section className="card"><h3>Uploads</h3>{data.uploads.length === 0 ? <p className="muted">None.</p> : data.uploads.map((u) => (
          <div key={u.id} className="small"><code>{u.requirement_id}</code> — {u.used_at ? `received ${fmtTime(u.used_at)}` : `link sent, expires ${fmtDate(u.expires_at)}`}</div>
        ))}</section>
        <section className="card"><h3>Callbacks</h3>{data.callbacks.length === 0 ? <p className="muted">None.</p> : data.callbacks.map((b) => (
          <div key={b.id} className="small">{fmtTime(b.slot_start)} — {b.status}</div>
        ))}</section>
        <section className="card"><h3>Escalations</h3>{data.escalations.length === 0 ? <p className="muted">None.</p> : data.escalations.map((e) => (
          <div key={e.id} className="small"><b>{e.reason}</b> ({e.status}): {e.summary}</div>
        ))}</section>
      </div>
    </div>
  );
}
