import type { EvidenceChunk } from "./ChatPanel";

type Props = {
  evidence: EvidenceChunk[];
  highlightedIds: Set<string>;
};

function fmtTime(s?: string | null) {
  if (!s) return "";
  try {
    const d = new Date(s);
    return d.toISOString();
  } catch {
    return String(s);
  }
}

export default function EvidenceList({ evidence, highlightedIds }: Props) {
  if (!evidence.length) {
    return <div className="muted">No evidence retrieved yet.</div>;
  }
  return (
    <div className="evidenceGrid">
      {evidence.map((e) => {
        const hi = highlightedIds.has(e.chunk_id);
        return (
          <div
            key={e.chunk_id + String(e.score)}
            className="panel"
            style={{
              padding: 12,
              borderColor: hi ? "var(--accent)" : "var(--border)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", gap: 10, alignItems: "baseline" }}>
              <div style={{ fontWeight: 700, fontSize: 13 }}>
                <code>{e.chunk_id}</code>
              </div>
              <div className="muted" style={{ fontSize: 12 }}>
                score {e.score.toFixed(3)}
              </div>
            </div>
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
              lines {e.start_line}-{e.end_line}
              {e.start_time || e.end_time ? ` · ${fmtTime(e.start_time)} → ${fmtTime(e.end_time)}` : ""}
              {` · ERROR ${e.error_count} · WARN ${e.warn_count}`}
            </div>
            <pre style={{ marginTop: 10, whiteSpace: "pre-wrap", fontSize: 12, marginBottom: 0 }}>
              {e.excerpt}
            </pre>
          </div>
        );
      })}
    </div>
  );
}

