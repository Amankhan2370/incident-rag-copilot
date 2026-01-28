"""
SQLite metadata store for dedupe / reuse.

We store:
- files: file_id, filename, sha256, detected_format, created_at
- chunks: chunk_id, file_id, chunk_sha256, start/end line, times, counts

This enables "no unnecessary re-embedding": if a chunk hash already exists for
the same file hash, we can reuse its vector point id and skip embedding.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class ChunkRecord:
    chunk_id: str
    file_id: str
    file_sha256: str
    chunk_sha256: str
    start_line: int
    end_line: int
    start_time: Optional[str]
    end_time: Optional[str]
    error_count: int
    warn_count: int
    qdrant_point_id: str


class SqliteStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS files (
                    file_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    detected_format TEXT NOT NULL,
                    bytes_received INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY,
                    file_id TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    chunk_sha256 TEXT NOT NULL,
                    start_line INTEGER NOT NULL,
                    end_line INTEGER NOT NULL,
                    start_time TEXT NULL,
                    end_time TEXT NULL,
                    error_count INTEGER NOT NULL,
                    warn_count INTEGER NOT NULL,
                    qdrant_point_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(file_sha256, chunk_sha256),
                    FOREIGN KEY(file_id) REFERENCES files(file_id)
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_file_id ON chunks(file_id);")

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def upsert_file(
        self,
        *,
        file_id: str,
        filename: str,
        file_sha256: str,
        detected_format: str,
        bytes_received: int,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO files(file_id, filename, file_sha256, detected_format, bytes_received, created_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_id) DO UPDATE SET
                    filename=excluded.filename,
                    file_sha256=excluded.file_sha256,
                    detected_format=excluded.detected_format,
                    bytes_received=excluded.bytes_received;
                """,
                (file_id, filename, file_sha256, detected_format, bytes_received, self._now()),
            )

    def get_chunk_by_hash(self, *, file_sha256: str, chunk_sha256: str) -> Optional[ChunkRecord]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT chunk_id, file_id, file_sha256, chunk_sha256, start_line, end_line,
                       start_time, end_time, error_count, warn_count, qdrant_point_id
                FROM chunks
                WHERE file_sha256 = ? AND chunk_sha256 = ?
                LIMIT 1;
                """,
                (file_sha256, chunk_sha256),
            ).fetchone()
            if not row:
                return None
            return ChunkRecord(**dict(row))

    def insert_chunk(
        self,
        *,
        chunk_id: str,
        file_id: str,
        file_sha256: str,
        chunk_sha256: str,
        start_line: int,
        end_line: int,
        start_time: Optional[str],
        end_time: Optional[str],
        error_count: int,
        warn_count: int,
        qdrant_point_id: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO chunks(
                    chunk_id, file_id, file_sha256, chunk_sha256,
                    start_line, end_line, start_time, end_time,
                    error_count, warn_count, qdrant_point_id, created_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    chunk_id,
                    file_id,
                    file_sha256,
                    chunk_sha256,
                    start_line,
                    end_line,
                    start_time,
                    end_time,
                    error_count,
                    warn_count,
                    qdrant_point_id,
                    self._now(),
                ),
            )

    def list_file_chunk_ids(self, *, file_id: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chunk_id FROM chunks WHERE file_id = ? ORDER BY start_line ASC;",
                (file_id,),
            ).fetchall()
        return [r["chunk_id"] for r in rows]

