import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

const QUICK = [
  "Thursday",
  "25 November",
  "Haan, sahi hai",
  "Nahi",
  "Please email me the upload link",
  "Can someone call back?",
  "The second one",
  "I need tax advice",
  "Bye",
];

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

export default function ClientCall({ linkToken }) {
  const [session, setSession] = useState(null);
  const [turns, setTurns] = useState([]);
  const [events, setEvents] = useState([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [ended, setEnded] = useState(false);
  const [error, setError] = useState("");
  const [speak, setSpeak] = useState(true);
  const [listening, setListening] = useState(false);
  const bottom = useRef(null);
  const recog = useRef(null);

  const say = (lines, lang) => {
    if (!speak || !window.speechSynthesis) return;
    for (const line of lines) {
      const u = new SpeechSynthesisUtterance(line);
      u.lang = lang === "hi" ? "hi-IN" : "en-IN";
      window.speechSynthesis.speak(u);
    }
  };

  useEffect(() => {
    api("/api/client/open", { method: "POST", body: { link_token: linkToken } })
      .then((r) => {
        setSession(r);
        setTurns(r.transcript.map((t) => ({ who: t.speaker, text: t.text, label: t.label })));
        setEvents(r.turn.events);
        if (r.turn.ended) setEnded(true);
        say(r.turn.agent, r.language);
      })
      .catch((e) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linkToken]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns]);

  const send = async (msg) => {
    const t = (msg ?? text).trim();
    if (!t || busy || ended) return;
    setText("");
    setBusy(true);
    setTurns((x) => [...x, { who: "CLIENT", text: t }]);
    try {
      const r = await api("/api/client/say", { method: "POST", token: session.session_token, body: { text: t } });
      const transcript = await api("/api/client/transcript", { token: session.session_token });
      setTurns(transcript.map((x) => ({ who: x.speaker, text: x.text, label: x.label })));
      setEvents((e) => [...e, ...r.events]);
      say(r.agent, session.language);
      if (r.ended) setEnded(true);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const toggleMic = () => {
    if (!Recognition) return setError("Voice input needs Chrome or Edge. You can type instead.");
    if (listening) return recog.current?.stop();
    const r = new Recognition();
    r.lang = session?.language === "hi" ? "hi-IN" : "en-IN";
    r.interimResults = false;
    r.onresult = (e) => send(e.results[0][0].transcript);
    r.onend = () => setListening(false);
    r.onerror = (e) => setError(`Microphone: ${e.error}`);
    recog.current = r;
    setListening(true);
    r.start();
  };

  const hangUp = async () => {
    window.speechSynthesis?.cancel();
    await api("/api/client/end", { method: "POST", token: session.session_token }).catch(() => {});
    setEnded(true);
  };

  if (error && !session) return <div className="center-page"><div className="card narrow"><h2>Can't open this call</h2><p className="muted">{error}</p></div></div>;
  if (!session) return <div className="center-page muted">Connecting…</div>;

  return (
    <div className="call-layout">
      <div className="call-main card">
        <header className="call-head">
          <div>
            <div className="eyebrow">{session.firm_name}</div>
            <h2>Hello, {session.client_name}</h2>
          </div>
          <div className="row">
            <label className="toggle"><input type="checkbox" checked={speak} onChange={(e) => setSpeak(e.target.checked)} /> Speak replies</label>
            {!ended && <button className="danger" onClick={hangUp}>End call</button>}
          </div>
        </header>
        <div className="chat">
          {turns.map((t, i) => (
            <div key={i} className={`bubble ${t.who === "AGENT" ? "agent" : "me"}`}>
              {t.text}
              {t.label && <span className={`label label-${t.label}`}>{t.label}</span>}
            </div>
          ))}
          {busy && <div className="bubble agent muted">…</div>}
          {ended && <div className="ended">Call ended. You can close this page.</div>}
          <div ref={bottom} />
        </div>
        {!ended && (
          <>
            <div className="chips">
              {QUICK.map((q) => <button key={q} className="chip" onClick={() => send(q)} disabled={busy}>{q}</button>)}
            </div>
            <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
              <button type="button" className={`mic ${listening ? "on" : ""}`} onClick={toggleMic} title="Speak">{listening ? "●" : "🎤"}</button>
              <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Type or press the mic and speak…" autoFocus />
              <button className="primary" disabled={busy || !text.trim()}>Send</button>
            </form>
          </>
        )}
        {error && <p className="error">{error}</p>}
      </div>
      <aside className="card events">
        <h3>Behind the scenes</h3>
        <p className="muted small">Every tool the assistant called, and what the action server answered. The server, not the assistant, decides whether a promise is recorded.</p>
        {events.length === 0 && <p className="muted small">Nothing yet.</p>}
        {[...events].reverse().map((e, i) => (
          <div key={i} className={`event ${e.ok ? "ok" : "bad"}`}>
            <div className="event-head"><code>{e.tool}</code><span>{e.ok ? "ok" : e.result?.error?.reason || e.result?.error?.code}</span></div>
            {Object.keys(e.args).length > 0 && <pre>{JSON.stringify(e.args, null, 1)}</pre>}
            {!e.ok && <div className="small">{e.result?.error?.message}</div>}
          </div>
        ))}
      </aside>
    </div>
  );
}
