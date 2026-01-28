"""
Log ingestion pipeline:
- detect format
- parse timestamps/levels
- chunk intelligently (time gaps + error/warn focus)
- embed concurrently (Ollama embeddings)
- upsert into Qdrant with metadata payload
- store sqlite metadata for dedupe (no unnecessary re-embedding)
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import httpx

from .config import Settings
from .models import IngestStats, _StoredChunk
from .parsers import ParsedLine, detect_format, parse_lines
from .storage.qdrant_store import QdrantStore
from .storage.sqlite_store import SqliteStore


@dataclass(frozen=True)
class _Chunk:
    start_idx: int
    end_idx: int
    start_line: int
    end_line: int
    text: str
    start_time: Optional[datetime]
    end_time: Optional[datetime]
    error_count: int
    warn_count: int


def _sha256_bytes(b: bytes) -> str:
    h = hashlib.sha256()
    h.update(b)
    return h.hexdigest()


def _sha256_text(s: str) -> str:
    h = hashlib.sha256()
    h.update(s.encode("utf-8", errors="replace"))
    return h.hexdigest()


def _chunk_by_time_gaps(
    parsed: list[ParsedLine],
    *,
    gap_seconds: int = 60,
    max_lines: int = 450,
) -> list[tuple[int, int]]:
    """Return list of (start_idx, end_idx) inclusive indices into `parsed`."""

    if not parsed:
        return []

    chunks: list[tuple[int, int]] = []
    start = 0
    last_ts: Optional[datetime] = parsed[0].ts
    for i in range(1, len(parsed)):
        ts = parsed[i].ts
        split = False
        if ts and last_ts:
            try:
                if (ts - last_ts).total_seconds() > gap_seconds:
                    split = True
            except Exception:
                split = False
        if (i - start) >= max_lines:
            split = True
        if split:
            chunks.append((start, i - 1))
            start = i
        if ts:
            last_ts = ts
    chunks.append((start, len(parsed) - 1))
    return chunks


def _focus_error_windows(
    parsed: list[ParsedLine],
    base_chunks: list[tuple[int, int]],
    *,
    window: int = 60,
    min_errorish: int = 3,
) -> list[tuple[int, int]]:
    """
    For large chunks with error/warn bursts, create smaller focused windows around them.
    Always returns a covering set that includes the base chunks, plus extra focused chunks
    (duplicates allowed; dedupe via chunk hash).
    """

    out = list(base_chunks)
    for (a, b) in base_chunks:
        span = b - a + 1
        if span < (window * 2):
            continue
        errorish = [i for i in range(a, b + 1) if parsed[i].is_error or parsed[i].is_warn]
        if len(errorish) < min_errorish:
            continue

        # cluster nearby error lines
        clusters: list[list[int]] = []
        cur: list[int] = []
        for idx in errorish:
            if not cur or idx - cur[-1] <= window:
                cur.append(idx)
            else:
                clusters.append(cur)
                cur = [idx]
        if cur:
            clusters.append(cur)

        for c in clusters:
            lo = max(a, c[0] - window)
            hi = min(b, c[-1] + window)
            out.append((lo, hi))
    return out


def _materialize_chunks(parsed: list[ParsedLine], spans: list[tuple[int, int]]) -> list[_Chunk]:
    chunks: list[_Chunk] = []
    for (a, b) in spans:
        lines = parsed[a : b + 1]
        text = "\n".join(l.raw for l in lines).strip()
        if not text:
            continue
        start_time = next((l.ts for l in lines if l.ts), None)
        end_time = next((l.ts for l in reversed(lines) if l.ts), None)
        error_count = sum(1 for l in lines if l.is_error)
        warn_count = sum(1 for l in lines if l.is_warn)
        chunks.append(
            _Chunk(
                start_idx=a,
                end_idx=b,
                start_line=lines[0].line_no,
                end_line=lines[-1].line_no,
                text=text,
                start_time=start_time,
                end_time=end_time,
                error_count=error_count,
                warn_count=warn_count,
            )
        )
    return chunks


async def _ollama_embed_one(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    model: str,
    text: str,
    timeout_s: float = 60.0,
) -> list[float]:
    r = await client.post(
        f"{base_url.rstrip('/')}/api/embeddings",
        json={"model": model, "prompt": text},
        timeout=timeout_s,
    )
    r.raise_for_status()
    data = r.json()
    emb = data.get("embedding")
    if not isinstance(emb, list) or not emb:
        raise RuntimeError("Ollama embeddings returned empty vector")
    return [float(x) for x in emb]


async def _embed_texts_concurrently(
    *,
    texts: list[str],
    settings: Settings,
) -> list[list[float]]:
    sem = asyncio.Semaphore(settings.embed_concurrency)
    async with httpx.AsyncClient() as client:

        async def run_one(t: str) -> list[float]:
            async with sem:
                return await _ollama_embed_one(
                    client,
                    base_url=settings.ollama_base_url,
                    model=settings.ollama_embed_model,
                    text=t,
                )

        return await asyncio.gather(*(run_one(t) for t in texts))


async def ingest_bytes(
    *,
    settings: Settings,
    qdrant: QdrantStore,
    sqlite: SqliteStore,
    filename: str,
    content: bytes,
    source: str = "upload",
) -> IngestStats:
    t0 = time.perf_counter()

    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise ValueError(f"File too large (>{settings.max_upload_mb}MB)")

    file_sha256 = _sha256_bytes(content)
    file_id = file_sha256  # stable id for dedupe + reuse

    # Decode conservatively; logs are typically UTF-8 but may contain junk
    text = content.decode("utf-8", errors="replace")
    raw_lines = text.splitlines()
    total_lines = len(raw_lines)

    sample = [ln for ln in raw_lines[:400] if ln.strip()][:60]
    fmt = detect_format(sample)
    parsed = parse_lines(raw_lines, fmt)

    base_spans = _chunk_by_time_gaps(parsed, gap_seconds=60, max_lines=450)
    spans = _focus_error_windows(parsed, base_spans, window=60, min_errorish=3)
    chunks = _materialize_chunks(parsed, spans)

    # Dedupe by chunk hash (same file hash + same chunk hash)
    stored_chunks: list[_StoredChunk] = []
    chunks_reused = 0
    chunks_to_embed: list[_StoredChunk] = []

    for ch in chunks:
        chunk_id = f"{file_id}:{ch.start_line}-{ch.end_line}"
        chunk_sha = _sha256_text(ch.text)
        existing = sqlite.get_chunk_by_hash(file_sha256=file_sha256, chunk_sha256=chunk_sha)
        if existing:
            chunks_reused += 1
            continue
        stored = _StoredChunk(
            chunk_id=chunk_id,
            file_id=file_id,
            file_sha256=file_sha256,
            source=source,
            start_line=ch.start_line,
            end_line=ch.end_line,
            text=ch.text,
            chunk_sha256=chunk_sha,
            start_time=ch.start_time,
            end_time=ch.end_time,
            error_count=ch.error_count,
            warn_count=ch.warn_count,
            extra={"detected_format": fmt},
        )
        stored_chunks.append(stored)
        chunks_to_embed.append(stored)

    chunks_embedded = 0

    if chunks_to_embed:
        vectors = await _embed_texts_concurrently(
            texts=[c.text for c in chunks_to_embed],
            settings=settings,
        )
        qdrant.ensure_collection(vector_size=len(vectors[0]))

        for c, v in zip(chunks_to_embed, vectors, strict=True):
            payload = {
                "chunk_id": c.chunk_id,
                "file_id": c.file_id,
                "file_sha256": c.file_sha256,
                "source": c.source,
                "start_line": c.start_line,
                "end_line": c.end_line,
                "start_time": c.start_time.isoformat() if c.start_time else None,
                "end_time": c.end_time.isoformat() if c.end_time else None,
                "error_count": c.error_count,
                "warn_count": c.warn_count,
                "text": c.text,
                "detected_format": fmt,
            }
            point_id = c.chunk_id  # deterministic
            qdrant.upsert(point_id=point_id, vector=v, payload=payload)
            sqlite.insert_chunk(
                chunk_id=c.chunk_id,
                file_id=file_id,
                file_sha256=file_sha256,
                chunk_sha256=c.chunk_sha256,
                start_line=c.start_line,
                end_line=c.end_line,
                start_time=payload["start_time"],
                end_time=payload["end_time"],
                error_count=c.error_count,
                warn_count=c.warn_count,
                qdrant_point_id=point_id,
            )
            chunks_embedded += 1

    sqlite.upsert_file(
        file_id=file_id,
        filename=filename,
        file_sha256=file_sha256,
        detected_format=fmt,
        bytes_received=len(content),
    )

    ingest_seconds = time.perf_counter() - t0
    return IngestStats(
        file_id=file_id,
        filename=filename,
        file_sha256=file_sha256,
        bytes_received=len(content),
        total_lines=total_lines,
        chunks_created=len(chunks),
        chunks_embedded=chunks_embedded,
        chunks_reused=chunks_reused,
        ingest_seconds=round(ingest_seconds, 3),
        detected_format=fmt,
    )

