import { useState } from "react";
import { api, fmtTime } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function Escalations({ token, onOpen }) {
  const { data, error, reload, setError } = useLoad(() => api("/api/escalations", { token }), [token]);
  const [notes, setNotes] = useState({});
  const resolve = async (id) => {
    try { await api(`/api/escalations/${id}/resolve`, { method: "POST", token, body: { note: notes[id] || "" } }); reload(); }
    catch (e) { setError(e.message); }
  };
  return (
    <div className="stack">
      <h1>Escalations</h1>
      <p className="muted small">Raised by the voice assistant when a client needs a human CA: tax advice, disputes, wrong data, an upset client.</p>
      {error && <p className="error">{error}</p>}
      {data?.length === 0 && <p className="muted">No escalations.</p>}
      {data?.map((e) => (
        <div key={e.id} className="card">
          <div className="row between">
            <div><span className={`pill s-${e.status}`}>{e.status}</span> <b>{e.reason}</b> · <button className="link" onClick={() => onOpen(e.client_id)}>{e.client_id}</button></div>
            <span className="muted small">{fmtTime(e.created_at)}</span>
          </div>
          <p>{e.summary}</p>
          {e.status === "OPEN" ? (
            <div className="row">
              <input placeholder="What did you do? (optional)" value={notes[e.id] || ""} onChange={(x) => setNotes({ ...notes, [e.id]: x.target.value })} />
              <button className="primary" onClick={() => resolve(e.id)}>Mark resolved</button>
            </div>
          ) : <p className="muted small">Resolved by {e.resolved_by} {fmtTime(e.resolved_at)}{e.resolution_note && `: ${e.resolution_note}`}</p>}
        </div>
      ))}
    </div>
  );
}
