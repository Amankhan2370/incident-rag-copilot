"""
LLM orchestration for grounded incident analysis.

Hard requirements:
- RAG mandatory: every answer must cite retrieved chunk_ids.
- If evidence is weak, confidence must be Low/Medium and uncertainty explicit.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import httpx

from .config import Settings
from .models import ChatAnswer
from .retrieval import RetrievedChunk


def _confidence_from_signal(chunks: list[RetrievedChunk]) -> Literal["Low", "Medium", "High"]:
    if not chunks:
        return "Low"
    top = chunks[0].score
    # Conservative heuristic; actual model can override downward
    if top >= 0.45 and len(chunks) >= 3:
        return "High"
    if top >= 0.28:
        return "Medium"
    return "Low"


def _system_prompt() -> str:
    return (
        "You are an incident debugging copilot.\n"
        "You MUST be evidence-backed.\n"
        "Use ONLY the provided log chunks as evidence.\n"
        "If you are uncertain, say so and lower confidence.\n"
        "Always cite chunk_ids you relied on.\n"
        "Return STRICT JSON only (no markdown).\n"
        "JSON schema:\n"
        "{\n"
        '  "root_cause_hypothesis": string,\n'
        '  "confidence": "Low" | "Medium" | "High",\n'
        '  "next_steps": string[],\n'
        '  "citations": string[]  // chunk_ids\n'
        "}\n"
    )


def _user_prompt(question: str, chunks: list[RetrievedChunk], history: list[dict[str, str]]) -> str:
    if not chunks:
        return (
            f"Question: {question}\n\n"
            "No evidence chunks were retrieved. Explain what additional logs/metrics are needed.\n"
        )
    history_block = ""
    if history:
        # Keep history short and high-signal; the evidence still must be cited.
        items = []
        for m in history[-8:]:
            role = m.get("role", "")
            content = (m.get("content", "") or "").strip()
            if not content:
                continue
            items.append(f"{role.upper()}: {content}")
        if items:
            history_block = "Conversation so far (may contain mistakes; trust only evidence):\n" + "\n".join(items) + "\n\n"
    blocks = []
    for c in chunks:
        blocks.append(
            f"[chunk_id={c.chunk_id} score={c.score:.3f} lines={c.start_line}-{c.end_line}]\n{c.text}\n"
        )
    evidence = "\n---\n".join(blocks)
    return f"{history_block}Question: {question}\n\nEvidence chunks:\n{evidence}\n"


def _parse_answer(raw: str, *, default_confidence: Literal["Low", "Medium", "High"]) -> ChatAnswer:
    # Try strict JSON first
    try:
        obj = json.loads(raw)
        return _coerce_answer(obj, default_confidence=default_confidence)
    except Exception:
        # Attempt to extract first JSON object
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(raw[start : end + 1])
                return _coerce_answer(obj, default_confidence=default_confidence)
            except Exception:
                pass
    # Fallback (still evidence-first): return minimal, explicit uncertainty
    return ChatAnswer(
        root_cause_hypothesis=(
            "Unable to parse model output as JSON. Evidence may be insufficient or the model did not follow instructions."
        ),
        confidence="Low",
        next_steps=[
            "Retry with a different model/provider or a smaller question.",
            "Confirm the uploaded log file includes the timeframe of the incident.",
        ],
        citations=[],
    )


def _coerce_answer(obj: Any, *, default_confidence: Literal["Low", "Medium", "High"]) -> ChatAnswer:
    rc = str(obj.get("root_cause_hypothesis") or "").strip()
    conf = obj.get("confidence") or default_confidence
    if conf not in ("Low", "Medium", "High"):
        conf = default_confidence
    steps = obj.get("next_steps") or []
    if not isinstance(steps, list):
        steps = [str(steps)]
    steps = [str(s).strip() for s in steps if str(s).strip()]
    cites = obj.get("citations") or []
    if not isinstance(cites, list):
        cites = [str(cites)]
    cites = [str(c).strip() for c in cites if str(c).strip()]
    if not rc:
        rc = "Insufficient evidence in retrieved chunks to form a strong hypothesis."
        conf = "Low"
    return ChatAnswer(root_cause_hypothesis=rc, confidence=conf, next_steps=steps[:10], citations=cites[:20])


async def generate_answer(
    *,
    settings: Settings,
    question: str,
    chunks: list[RetrievedChunk],
    history: list[dict[str, str]],
) -> ChatAnswer:
    default_conf = _confidence_from_signal(chunks)

    if settings.llm_provider == "ollama":
        return await _ollama_chat(settings, question, chunks, history, default_confidence=default_conf)
    if settings.llm_provider == "groq":
        return await _groq_chat(settings, question, chunks, history, default_confidence=default_conf)
    raise ValueError(f"Unsupported llm_provider: {settings.llm_provider}")


async def _ollama_chat(
    settings: Settings,
    question: str,
    chunks: list[RetrievedChunk],
    history: list[dict[str, str]],
    *,
    default_confidence: Literal["Low", "Medium", "High"],
) -> ChatAnswer:
    payload = {
        "model": settings.ollama_chat_model,
        "stream": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": _system_prompt()},
            {"role": "user", "content": _user_prompt(question, chunks, history)},
        ],
    }
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{settings.ollama_base_url.rstrip('/')}/api/chat",
            json=payload,
            timeout=120.0,
        )
        r.raise_for_status()
        data = r.json()
        content = (data.get("message") or {}).get("content") or ""
        return _parse_answer(str(content), default_confidence=default_confidence)


async def _groq_chat(
    settings: Settings,
    question: str,
    chunks: list[RetrievedChunk],
    history: list[dict[str, str]],
    *,
    default_confidence: Literal["Low", "Medium", "High"],
) -> ChatAnswer:
    if not settings.groq_api_key:
        raise ValueError("GROQ_API_KEY is required when llm_provider=groq")

    # Groq uses OpenAI-compatible endpoint
    payload = {
        "model": settings.groq_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": _system_prompt()},
            {"role": "user", "content": _user_prompt(question, chunks, history)},
        ],
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {settings.groq_api_key}"}
    async with httpx.AsyncClient() as client:
        r = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            json=payload,
            headers=headers,
            timeout=120.0,
        )
        r.raise_for_status()
        data = r.json()
        content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        return _parse_answer(str(content), default_confidence=default_confidence)

