import { useCallback, useMemo, useState } from "react";

export type IngestStats = {
  file_id: string;
  filename: string;
  file_sha256: string;
  bytes_received: number;
  total_lines: number;
  chunks_created: number;
  chunks_embedded: number;
  chunks_reused: number;
  ingest_seconds: number;
  detected_format: string;
};

type UploadResponse = { stats: IngestStats };

type Props = {
  apiBase: string;
  onStats: (s: IngestStats) => void;
};

export default function UploadPanel({ apiBase, onStats }: Props) {
  const [dragOver, setDragOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const upload = useCallback(
    async (file: File) => {
      setBusy(true);
      setError(null);
      try {
        const fd = new FormData();
        fd.append("file", file);
        const r = await fetch(`${apiBase}/api/upload`, { method: "POST", body: fd });
        if (!r.ok) {
          const t = await r.text();
          throw new Error(t || `Upload failed (${r.status})`);
        }
        const data = (await r.json()) as UploadResponse;
        onStats(data.stats);
      } catch (e: any) {
        setError(String(e?.message || e));
      } finally {
        setBusy(false);
      }
    },
    [apiBase, onStats],
  );

  const onDrop = useCallback(
    (ev: React.DragEvent) => {
      ev.preventDefault();
      setDragOver(false);
      const f = ev.dataTransfer.files?.[0];
      if (f) void upload(f);
    },
    [upload],
  );

  const help = useMemo(() => {
    return (
      <div className="muted" style={{ marginTop: 10, fontSize: 13 }}>
        Limits: backend enforces max upload size. Ingestion dedupes chunks by content hash to avoid re-embedding the same
        file.
      </div>
    );
  }, []);

  return (
    <div>
      <div style={{ fontWeight: 700 }}>Upload log file</div>
      <div
        className={"dropzone" + (dragOver ? " dragover" : "")}
        style={{ marginTop: 10 }}
        onDragEnter={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          setDragOver(false);
        }}
        onDrop={onDrop}
      >
        <div style={{ fontWeight: 600 }}>Drag & drop a log file here</div>
        <div className="muted" style={{ marginTop: 6 }}>
          JSON, logfmt, syslog, Java/Hadoop-style, or raw text.
        </div>
        <div style={{ marginTop: 10 }}>
          <input
            type="file"
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void upload(f);
            }}
          />
        </div>
      </div>

      {busy ? <div className="muted" style={{ marginTop: 10 }}>Ingesting…</div> : null}
      {error ? (
        <div style={{ marginTop: 10, color: "var(--danger)" }}>
          <b>Upload error</b>: {error}
        </div>
      ) : null}
      {help}
    </div>
  );
}

