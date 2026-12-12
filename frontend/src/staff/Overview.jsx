import { useState } from "react";
import { api, fmtDate, fmtTime } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function Overview({ token, onOpen }) {
  const { data, error, reload, setError } = useLoad(() => api("/api/overview", { token }), [token]);
  const [msg, setMsg] = useState("");
  const [links, setLinks] = useState({});

  const sync = async () => {
    setMsg("");
    try {
      const r = await api("/api/tracker/sync", { method: "POST", token });
      setMsg(`Tracker synced: ${r.clients} clients, ${r.requirements} documents.`);
      reload();
    } catch (e) { setError(e.message); }
  };
  const callLink = async (id) => {
    try {
      const r = await api(`/api/clients/${id}/call-link`, { method: "POST", token });
      setLinks((l) => ({ ...l, [id]: r.url }));
    } catch (e) { setError(e.message); }
  };

  if (!data) return <p className="muted">{error || "Loading…"}</p>;
  const c = data.counts;
  return (
    <div className="stack">
      <div className="page-head">
        <h1>Clients</h1>
        <div className="row">
          <span className="muted small">Tracker as of {fmtTime(data.tracker_as_of)}</span>
          <button onClick={sync}>Sync tracker now</button>
        </div>
      </div>
      {msg && <p className="success">{msg}</p>}
      {error && <p className="error">{error}</p>}
      <div className="stats">
        <Stat n={c.pending_documents} label="documents pending" />
        <Stat n={c.confirmed_promises} label="promises (confirmed)" />
        <Stat n={c.broken_promises} label="broken promises" warn={c.broken_promises > 0} />
        <Stat n={c.open_escalations} label="open escalations" warn={c.open_escalations > 0} />
        <Stat n={c.drafts_awaiting_approval} label="drafts to approve" />
        <Stat n={c.callbacks_booked} label="callbacks booked" />
      </div>
      <div className="card">
        <table>
          <thead><tr><th>Client</th><th>Lang</th><th>Pending</th><th>Next due</th><th>Promises</th><th>Escalations</th><th>Voice call</th></tr></thead>
          <tbody>
            {data.clients.map((r) => (
              <tr key={r.id}>
                <td><button className="link" onClick={() => onOpen(r.id)}>{r.name}</button><div className="muted small">{r.phone}</div></td>
                <td>{r.language}</td>
                <td>{r.pending}</td>
                <td>{fmtDate(r.next_due)}</td>
                <td>{r.confirmed_promises} confirmed{r.broken_promises ? <span className="pill bad"> {r.broken_promises} broken</span> : null}</td>
                <td>{r.open_escalations ? <span className="pill bad">{r.open_escalations} open</span> : "—"}</td>
                <td>
                  {links[r.id] ? (
                    <div className="small"><a href={links[r.id]} target="_blank" rel="noreferrer">Open call page ↗</a>
                      <button className="link" onClick={() => navigator.clipboard?.writeText(links[r.id])}>copy</button></div>
                  ) : <button disabled={!r.pending} onClick={() => callLink(r.id)}>Start call</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">“Start call” creates a signed link for the client. Open it to play the client's side of the voice call.</p>
      </div>
    </div>
  );
}

function Stat({ n, label, warn }) {
  return <div className={`stat card ${warn ? "warn" : ""}`}><div className="n">{n}</div><div className="muted small">{label}</div></div>;
}
