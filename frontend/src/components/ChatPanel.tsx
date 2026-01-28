import { useCallback, useState } from "react";

export type EvidenceChunk = {
  chunk_id: string;
  score: number;
  excerpt: string;
  start_line: number;
  end_line: number;
  start_time?: string | null;
  end_time?: string | null;
  error_count: number;
  warn_count: number;
  source: string;
};

export type ChatResponse = {
  session_id: string;
  answer: {
    root_cause_hypothesis: string;
    confidence: "Low" | "Medium" | "High";
    next_steps: string[];
    citations: string[];
  };
  evidence: EvidenceChunk[];
};

type Props = {
  apiBase: string;
  fileId: string | null;
  sessionId: string | null;
  onChat: (r: ChatResponse) => void;
  disabled: boolean;
};

export default function ChatPanel({ apiBase, fileId, sessionId, onChat, disabled }: Props) {
  const [q, setQ] = useState<string>("What is the likely root cause of the errors?");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const ask = useCallback(async () => {
    if (!fileId) return;
    setBusy(true);
    setError(null);
    try {
      const r = await fetch(`${apiBase}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_id: fileId, session_id: sessionId, question: q }),
      });
      if (!r.ok) {
        const t = await r.text();
        throw new Error(t || `Chat failed (${r.status})`);
      }
      const data = (await r.json()) as ChatResponse;
      onChat(data);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setBusy(false);
    }
  }, [apiBase, fileId, sessionId, q, onChat]);

  return (
    <div>
      <div style={{ fontWeight: 700 }}>Ask a question</div>
      <div className="muted" style={{ marginTop: 6 }}>
        Answers are grounded in retrieved chunks and must cite chunk_ids.
      </div>
      <textarea
        className="textarea"
        style={{ marginTop: 10 }}
        value={q}
        disabled={disabled || busy}
        onChange={(e) => setQ(e.target.value)}
      />
      <div style={{ marginTop: 10, display: "flex", gap: 10, alignItems: "center" }}>
        <button className="btn primary" disabled={disabled || busy || !q.trim()} onClick={() => void ask()}>
          {busy ? "Thinking…" : "Ask"}
        </button>
        {!fileId ? <span className="muted">Upload a file first.</span> : null}
        {sessionId ? (
          <span className="badge">
            session: <code>{sessionId}</code>
          </span>
        ) : null}
      </div>
      {error ? (
        <div style={{ marginTop: 10, color: "var(--danger)" }}>
          <b>Chat error</b>: {error}
        </div>
      ) : null}
    </div>
  );
}

