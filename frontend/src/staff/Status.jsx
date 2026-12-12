import { api } from "../api.js";
import { useLoad } from "./useLoad.js";

export default function Status() {
  const { data, error } = useLoad(() => api("/api/health"), []);
  if (!data) return <p className="muted">{error || "Loading…"}</p>;
  return (
    <div className="stack">
      <h1>System</h1>
      <div className="card">
        <h3>{data.firm_name} <span className="muted small">({data.firm_id})</span></h3>
        <table><tbody>{Object.entries(data.backends).map(([k, v]) => (
          <tr key={k}><td>{k}</td><td><code>{v}</code></td><td className="small muted">{HELP[k]?.[v] || ""}</td></tr>
        ))}</tbody></table>
      </div>
      {data.config_problems.length > 0 ? (
        <div className="card warn"><h3>Configuration problems</h3><ul>{data.config_problems.map((p) => <li key={p}>{p}</li>)}</ul></div>
      ) : <p className="success">No configuration problems.</p>}
      <div className="card small">
        <h3>MCP endpoint</h3>
        <p>The voice tools are also served over MCP (Streamable HTTP) at <code>/mcp</code>. Authenticate with a client session token: <code>Authorization: Bearer &lt;token&gt;</code>.</p>
      </div>
    </div>
  );
}

const HELP = {
  tracker: { csv: "Local CSV files (demo). Set TRACKER_BACKEND=google for Google Sheets.", google: "Google Sheets" },
  mail: { console: "Mail is kept in the dev mailbox, not sent.", smtp: "Sent through SMTP" },
  calendar: { local: "In-memory calendar (demo).", google: "Google Calendar" },
  storage: { local: "Files saved on this server.", gcs: "Google Cloud Storage" },
  llm: { rules: "Rule-based voice assistant (no AI key needed).", gemini: "Gemini" },
  database: { sqlite: "SQLite file (local).", postgresql: "PostgreSQL with row-level security" },
};
