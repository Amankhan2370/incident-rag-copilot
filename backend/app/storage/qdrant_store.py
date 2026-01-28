"""
Thin Qdrant wrapper for vector storage and search.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from qdrant_client import QdrantClient
from qdrant_client.http.models import (
    Distance,
    Filter,
    FieldCondition,
    MatchValue,
    PointStruct,
    VectorParams,
)


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    score: float
    payload: dict[str, Any]


class QdrantStore:
    def __init__(self, *, url: str, api_key: Optional[str], collection: str) -> None:
        self.collection = collection
        self.client = QdrantClient(url=url, api_key=api_key)

    def ensure_collection(self, *, vector_size: int) -> None:
        existing = self.client.get_collections().collections
        if any(c.name == self.collection for c in existing):
            return
        self.client.create_collection(
            collection_name=self.collection,
            vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
        )

    def upsert(
        self,
        *,
        point_id: str,
        vector: list[float],
        payload: dict[str, Any],
    ) -> None:
        self.client.upsert(
            collection_name=self.collection,
            points=[PointStruct(id=point_id, vector=vector, payload=payload)],
        )

    def search(
        self,
        *,
        query_vector: list[float],
        top_k: int,
        score_threshold: float,
        file_id: str,
    ) -> list[SearchHit]:
        flt = Filter(
            must=[
                FieldCondition(key="file_id", match=MatchValue(value=file_id)),
            ]
        )
        res = self.client.search(
            collection_name=self.collection,
            query_vector=query_vector,
            limit=top_k,
            score_threshold=score_threshold,
            query_filter=flt,
            with_payload=True,
        )
        hits: list[SearchHit] = []
        for r in res:
            payload = dict(r.payload or {})
            hits.append(
                SearchHit(
                    chunk_id=str(payload.get("chunk_id") or r.id),
                    score=float(r.score),
                    payload=payload,
                )
            )
        return hits

