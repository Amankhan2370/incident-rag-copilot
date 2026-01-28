from __future__ import annotations

import time
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .ingest import ingest_bytes
from .llm import generate_answer
from .models import ChatRequest, ChatResponse, HealthzResponse, UploadResponse
from .retrieval import retrieve_chunks, to_evidence_chunk
from .storage.qdrant_store import QdrantStore
from .storage.sqlite_store import SqliteStore


settings = get_settings()
qdrant = QdrantStore(url=settings.qdrant_url, api_key=settings.qdrant_api_key, collection=settings.qdrant_collection)
sqlite = SqliteStore(settings.sqlite_path)

app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Very simple in-memory multi-turn store (sufficient for demo / single node).
# In production you'd replace with Redis + TTL.
_sessions: dict[str, list[dict[str, str]]] = {}


@app.get("/healthz", response_model=HealthzResponse)
async def healthz() -> HealthzResponse:
    return HealthzResponse(status="ok", config=settings.public_summary())


@app.post("/api/upload", response_model=UploadResponse)
async def upload_log(file: UploadFile = File(...)) -> UploadResponse:
    try:
        content = await file.read()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to read upload: {e}") from e

    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File too large (limit {settings.max_upload_mb}MB)")

    try:
        stats = await ingest_bytes(
            settings=settings,
            qdrant=qdrant,
            sqlite=sqlite,
            filename=file.filename or "uploaded.log",
            content=content,
            source="upload",
        )
        return UploadResponse(stats=stats)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {e}") from e


@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    # session id
    session_id = req.session_id or f"sess_{int(time.time() * 1000)}"
    history = _sessions.get(session_id, [])

    try:
        retrieved = await retrieve_chunks(settings=settings, qdrant=qdrant, file_id=req.file_id, question=req.question)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Retrieval failed: {e}") from e

    try:
        answer = await generate_answer(
            settings=settings,
            question=req.question,
            chunks=retrieved,
            history=history,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM failed: {e}") from e

    evidence_models = [to_evidence_chunk(c) for c in retrieved]
    evidence_ids = {e.chunk_id for e in evidence_models}

    # Enforce evidence citations when evidence exists
    if evidence_models:
        cited = [c for c in answer.citations if c in evidence_ids]
        if not cited:
            cited = [evidence_models[0].chunk_id]
            if len(evidence_models) > 1:
                cited.append(evidence_models[1].chunk_id)
            answer.citations = cited
            answer.confidence = "Low"
            if "model did not provide explicit citations" not in answer.root_cause_hypothesis.lower():
                answer.root_cause_hypothesis = (
                    answer.root_cause_hypothesis.rstrip()
                    + "\n\nNote: citations were assigned from retrieved evidence because the model did not return explicit chunk_ids."
                )
        else:
            answer.citations = cited

    # update memory
    history.append({"role": "user", "content": req.question})
    history.append({"role": "assistant", "content": answer.root_cause_hypothesis})
    _sessions[session_id] = history[-(settings.max_history_turns * 2) :]

    return ChatResponse(session_id=session_id, answer=answer, evidence=evidence_models)

