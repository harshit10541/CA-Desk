import { useEffect, useState } from "react";
import { api } from "../api.js";

export default function UploadPage({ token }) {
  const [info, setInfo] = useState(null);
  const [file, setFile] = useState(null);
  const [done, setDone] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api(`/api/upload/${token}`).then(setInfo).catch((e) => setError(e.message));
  }, [token]);

  const submit = async (e) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError("");
    const form = new FormData();
    form.append("file", file);
    try {
      setDone(await api(`/api/upload/${token}`, { method: "POST", form }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="center-page">
      <div className="card narrow">
        {info && <div className="eyebrow">{info.firm_name}</div>}
        <h2>Upload a document</h2>
        {error && <p className="error">{error}</p>}
        {info && !done && (info.used || info.expired ? (
          <p className="muted">This link has {info.used ? "already been used" : "expired"}. Please ask the firm for a new one.</p>
        ) : (
          <form onSubmit={submit} className="stack">
            <p>Hi {info.client_name}, please upload your <b>{info.doc_label}</b> for <b>{info.period}</b>.</p>
            <input type="file" onChange={(e) => setFile(e.target.files[0])} accept=".pdf,.jpg,.jpeg,.png,.xlsx,.xls,.csv,.zip" />
            <button className="primary" disabled={!file || busy}>{busy ? "Uploading…" : "Upload"}</button>
            <p className="muted small">Up to 15 MB. The link works once.</p>
          </form>
        ))}
        {done && <p className="success">Thank you! We received your {done.doc_label} ({done.file_name}).</p>}
      </div>
    </div>
  );
}
