import { useEffect, useState } from "react";
import { api } from "../api.js";
import Overview from "./Overview.jsx";
import ClientDetail from "./ClientDetail.jsx";
import Drafts from "./Drafts.jsx";
import Escalations from "./Escalations.jsx";
import Callbacks from "./Callbacks.jsx";
import Audit from "./Audit.jsx";
import Ask from "./Ask.jsx";
import Status from "./Status.jsx";

const TABS = [
  ["overview", "Clients"],
  ["drafts", "Reminders & outbox"],
  ["escalations", "Escalations"],
  ["callbacks", "Callbacks"],
  ["audit", "Audit log"],
  ["ask", "Ask (partners)"],
  ["status", "System"],
];

function Login({ onIn }) {
  const [email, setEmail] = useState("rajesh@demo.cadesk");
  const [password, setPassword] = useState("demo1234");
  const [error, setError] = useState("");
  const [health, setHealth] = useState(null);
  useEffect(() => { api("/api/health").then(setHealth).catch(() => {}); }, []);

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    try {
      onIn(await api("/api/auth/login", { method: "POST", body: { email, password } }));
    } catch (err) {
      setError(err.message);
    }
  };
  return (
    <div className="center-page">
      <form className="card narrow stack" onSubmit={submit}>
        <div className="eyebrow">{health?.firm_name || "CA Desk"}</div>
        <h2>Sign in to CA Desk</h2>
        <label>Email<input value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button className="primary">Sign in</button>
        {error && <p className="error">{error}</p>}
        {health?.demo && (
          <div className="hint small">
            <b>Demo users</b> (password <code>demo1234</code>):<br />
            {[["meera@demo.cadesk", "Staff"], ["rajesh@demo.cadesk", "Approver"], ["anil@demo.cadesk", "Partner"]].map(([e, r]) => (
              <button type="button" key={e} className="link" onClick={() => setEmail(e)}>{e} ({r})</button>
            ))}
          </div>
        )}
      </form>
    </div>
  );
}

export default function StaffApp() {
  const [user, setUser] = useState(() => JSON.parse(localStorage.getItem("cadesk_user") || "null"));
  const [tab, setTab] = useState("overview");
  const [clientId, setClientId] = useState(null);

  const signIn = (u) => { localStorage.setItem("cadesk_user", JSON.stringify(u)); setUser(u); };
  const signOut = () => { localStorage.removeItem("cadesk_user"); setUser(null); };

  useEffect(() => {
    if (user) api("/api/me", { token: user.token }).catch((e) => e.status === 403 && signOut());
  }, [user]);

  if (!user) return <Login onIn={signIn} />;
  const props = { token: user.token, role: user.role };

  return (
    <div className="shell">
      <nav className="sidebar">
        <div className="brand">CA Desk</div>
        {TABS.map(([id, label]) => (
          <button key={id} className={`nav ${tab === id && !clientId ? "active" : ""}`} onClick={() => { setTab(id); setClientId(null); }}>{label}</button>
        ))}
        <div className="who">
          <div>{user.name}</div>
          <div className="muted small">{user.role.toLowerCase()}</div>
          <button className="link" onClick={signOut}>Sign out</button>
        </div>
      </nav>
      <main className="content">
        {clientId ? <ClientDetail {...props} clientId={clientId} onBack={() => setClientId(null)} /> : (
          <>
            {tab === "overview" && <Overview {...props} onOpen={setClientId} />}
            {tab === "drafts" && <Drafts {...props} />}
            {tab === "escalations" && <Escalations {...props} onOpen={setClientId} />}
            {tab === "callbacks" && <Callbacks {...props} onOpen={setClientId} />}
            {tab === "audit" && <Audit {...props} />}
            {tab === "ask" && <Ask {...props} />}
            {tab === "status" && <Status {...props} />}
          </>
        )}
      </main>
    </div>
  );
}
