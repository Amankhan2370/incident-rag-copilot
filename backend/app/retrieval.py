"""
Retrieval:
- embed question
- search Qdrant with file_id filter
- return top evidence chunks with excerpts + metadata
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from datetime import datetime
from typing import Optional

import httpx

from .config import Settings
from .models import EvidenceChunk
from .storage.qdrant_store import QdrantStore


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    score: float
    text: str
    start_line: int
    end_line: int
    start_time: Optional[datetime]
    end_time: Optional[datetime]
    error_count: int
    warn_count: int
    source: str


def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _make_excerpt(text: str, max_chars: int = 450) -> str:
    t = text.strip()
    if len(t) <= max_chars:
        return t
    # try to center around an ERROR/WARN line if present
    m = re.search(r"(?im)^.*\b(ERROR|WARN|WARNING|FATAL|CRITICAL)\b.*$", t)
    if m:
        line = m.group(0)
        if len(line) <= max_chars:
            return line
    return t[: max_chars - 3] + "..."


async def _ollama_embed_query(settings: Settings, text: str) -> list[float]:
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{settings.ollama_base_url.rstrip('/')}/api/embeddings",
            json={"model": settings.ollama_embed_model, "prompt": text},
            timeout=60.0,
        )
        r.raise_for_status()
        data = r.json()
        emb = data.get("embedding")
        if not isinstance(emb, list) or not emb:
            raise RuntimeError("Ollama embeddings returned empty vector")
        return [float(x) for x in emb]


async def retrieve_evidence(
    *,
    settings: Settings,
    qdrant: QdrantStore,
    file_id: str,
    question: str,
) -> list[EvidenceChunk]:
    chunks = await retrieve_chunks(settings=settings, qdrant=qdrant, file_id=file_id, question=question)
    return [to_evidence_chunk(c) for c in chunks]


async def retrieve_chunks(
    *,
    settings: Settings,
    qdrant: QdrantStore,
    file_id: str,
    question: str,
) -> list[RetrievedChunk]:
    qvec = await _ollama_embed_query(settings, question)
    hits = qdrant.search(
        query_vector=qvec,
        top_k=settings.retrieval_top_k,
        score_threshold=settings.retrieval_score_threshold,
        file_id=file_id,
    )
    out: list[RetrievedChunk] = []
    for h in hits:
        p = h.payload
        txt = str(p.get("text") or "")
        out.append(
            RetrievedChunk(
                chunk_id=str(p.get("chunk_id") or h.chunk_id),
                score=h.score,
                text=txt,
                start_line=int(p.get("start_line") or 0),
                end_line=int(p.get("end_line") or 0),
                start_time=_parse_dt(p.get("start_time")),
                end_time=_parse_dt(p.get("end_time")),
                error_count=int(p.get("error_count") or 0),
                warn_count=int(p.get("warn_count") or 0),
                source=str(p.get("source") or "unknown"),
            )
        )
    return out


def to_evidence_chunk(c: RetrievedChunk) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=c.chunk_id,
        score=c.score,
        excerpt=_make_excerpt(c.text),
        start_line=c.start_line,
        end_line=c.end_line,
        start_time=c.start_time,
        end_time=c.end_time,
        error_count=c.error_count,
        warn_count=c.warn_count,
        source=c.source,
    )

