"""
Pydantic models for API I/O and internal typed structures.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class HealthzResponse(BaseModel):
    status: Literal["ok"]
    config: dict


class IngestStats(BaseModel):
    file_id: str
    filename: str
    file_sha256: str
    bytes_received: int
    total_lines: int
    chunks_created: int
    chunks_embedded: int
    chunks_reused: int
    ingest_seconds: float
    detected_format: str


class UploadResponse(BaseModel):
    stats: IngestStats


class EvidenceChunk(BaseModel):
    chunk_id: str
    score: float
    # short, human-readable snippet (not necessarily full chunk)
    excerpt: str
    # minimal metadata useful for debugging
    start_line: int
    end_line: int
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    error_count: int = 0
    warn_count: int = 0
    source: str


class ChatRequest(BaseModel):
    session_id: Optional[str] = Field(
        default=None,
        description="If omitted, server creates a new session_id.",
    )
    file_id: str
    question: str = Field(min_length=1, max_length=4000)


class ChatAnswer(BaseModel):
    root_cause_hypothesis: str
    confidence: Literal["Low", "Medium", "High"]
    next_steps: list[str]
    citations: list[str] = Field(
        description="List of cited chunk_ids used as evidence for the answer."
    )


class ChatResponse(BaseModel):
    session_id: str
    answer: ChatAnswer
    evidence: list[EvidenceChunk]


class _StoredChunk(BaseModel):
    """Internal representation persisted to vector DB + sqlite mapping."""

    chunk_id: str
    file_id: str
    file_sha256: str
    source: str
    start_line: int
    end_line: int
    text: str
    chunk_sha256: str
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    error_count: int = 0
    warn_count: int = 0
    extra: dict[str, Any] = Field(default_factory=dict)

