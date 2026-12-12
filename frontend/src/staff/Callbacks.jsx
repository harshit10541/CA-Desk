import { api, fmtTime } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function Callbacks({ token, onOpen }) {
  const { data, error, reload, setError } = useLoad(() => api("/api/callbacks", { token }), [token]);
  const set = async (id, status) => {
    try { await api(`/api/callbacks/${id}/status`, { method: "POST", token, body: { status } }); reload(); }
    catch (e) { setError(e.message); }
  };
  return (
    <div className="stack">
      <h1>Callbacks</h1>
      <p className="muted small">Booked by clients during a call, in the firm's calendar (local calendar in demo mode).</p>
      {error && <p className="error">{error}</p>}
      <div className="card">
        <table><thead><tr><th>When</th><th>Client</th><th>Status</th><th></th></tr></thead>
          <tbody>{data?.map((b) => (
            <tr key={b.id}><td>{fmtTime(b.slot_start)}</td><td><button className="link" onClick={() => onOpen(b.client_id)}>{b.client_id}</button></td>
              <td><span className={`pill s-${b.status}`}>{b.status}</span></td>
              <td>{b.status === "BOOKED" && <div className="row"><button onClick={() => set(b.id, "DONE")}>Done</button><button className="danger" onClick={() => set(b.id, "CANCELLED")}>Cancel</button></div>}</td></tr>
          ))}</tbody></table>
        {data?.length === 0 && <p className="muted">No callbacks booked.</p>}
      </div>
    </div>
  );
}
