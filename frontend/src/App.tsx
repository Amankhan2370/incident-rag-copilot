import { useEffect, useMemo, useState } from "react";
import UploadPanel, { IngestStats } from "./components/UploadPanel";
import ChatPanel, { ChatResponse } from "./components/ChatPanel";
import EvidenceList from "./components/EvidenceList";
import DarkModeToggle from "./components/DarkModeToggle";

const DEFAULT_API_BASE = import.meta.env.VITE_API_BASE || "http://localhost:8000";

export default function App() {
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  const [apiBase, setApiBase] = useState<string>(DEFAULT_API_BASE);
  const [stats, setStats] = useState<IngestStats | null>(null);
  const [chat, setChat] = useState<ChatResponse | null>(null);

  const fileId = stats?.file_id || null;
  const sessionId = chat?.session_id || null;

  useEffect(() => {
    document.body.classList.toggle("light", theme === "light");
  }, [theme]);

  const evidence = useMemo(() => chat?.evidence || [], [chat]);

  return (
    <div className="container">
      <div className="titlebar">
        <div>
          <div style={{ fontWeight: 700, fontSize: 18 }}>incident-rag-copilot</div>
          <div className="muted" style={{ marginTop: 2 }}>
            Evidence-backed incident debugging for large logs (RAG + citations).
          </div>
        </div>
        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
          <span className="badge">API: {apiBase}</span>
          <DarkModeToggle value={theme} onChange={setTheme} />
        </div>
      </div>

      <div className="row">
        <div className="panel">
          <UploadPanel apiBase={apiBase} onStats={setStats} />
          {stats && (
            <div style={{ marginTop: 12 }} className="muted">
              <div>
                <b>file_id</b>: <code>{stats.file_id.slice(0, 16)}…</code>
              </div>
              <div>
                <b>format</b>: {stats.detected_format} · <b>lines</b>: {stats.total_lines} · <b>chunks</b>:{" "}
                {stats.chunks_created} · <b>embedded</b>: {stats.chunks_embedded} · <b>reused</b>:{" "}
                {stats.chunks_reused} · <b>time</b>: {stats.ingest_seconds}s
              </div>
            </div>
          )}
        </div>

        <div className="panel">
          <ChatPanel
            apiBase={apiBase}
            fileId={fileId}
            sessionId={sessionId}
            onChat={setChat}
            disabled={!fileId}
          />
          {chat && (
            <div style={{ marginTop: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <span style={{ fontWeight: 700 }}>Answer</span>
                <span
                  className={
                    "pill " +
                    (chat.answer.confidence === "High"
                      ? "high"
                      : chat.answer.confidence === "Medium"
                        ? "medium"
                        : "low")
                  }
                >
                  {chat.answer.confidence}
                </span>
                <span className="muted">citations: {chat.answer.citations.join(", ") || "none"}</span>
              </div>
              <div style={{ marginTop: 10, whiteSpace: "pre-wrap" }}>{chat.answer.root_cause_hypothesis}</div>
              {chat.answer.next_steps?.length ? (
                <div style={{ marginTop: 10 }}>
                  <div style={{ fontWeight: 700 }}>Next steps</div>
                  <ul>
                    {chat.answer.next_steps.map((s, idx) => (
                      <li key={idx}>{s}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          )}
        </div>
      </div>

      <div className="panel" style={{ marginTop: 16 }}>
        <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 10 }}>
          <div style={{ fontWeight: 700 }}>Evidence</div>
          <div className="muted">Top retrieved chunks (scored, excerpted)</div>
        </div>
        <div style={{ marginTop: 12 }}>
          <EvidenceList evidence={evidence} highlightedIds={new Set(chat?.answer.citations || [])} />
        </div>
      </div>
    </div>
  );
}

