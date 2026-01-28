## incident-rag-copilot

Production‑oriented incident debugging and log analysis system using evidence‑backed Retrieval‑Augmented Generation (RAG).  
Uploads large log files, indexes them into a vector store, and answers natural‑language questions with grounded root‑cause hypotheses, explicit citations, and actionable next steps.

---

### Architecture overview

**High‑level components**

- **Frontend (React + Vite)**: drag‑and‑drop upload, chat UI, evidence cards, dark mode.
- **Backend (FastAPI)**: log parsing, chunking, embeddings, RAG retrieval, LLM orchestration, health/config endpoint.
- **Vector store (Qdrant)**: stores embeddings + rich log metadata for relevant chunk retrieval.
- **LLM / embedding providers**:
  - Local **Ollama** (default) for embeddings + chat.
  - Optional **Groq Cloud** for faster hosted LLM inference.

**ASCII architecture diagram**

```text
                     +------------------------------+
                     |          Frontend            |
                     |  React + Vite SPA           |
                     |  - upload logs              |
   Browser           |  - chat interface           |
   --------- HTTP -->|  - evidence cards           |
                     +--------------+--------------+
                                    |
                                    | REST (JSON)
                                    v
                     +------------------------------+
                     |           Backend            |
                     |         FastAPI              |
                     |                              |
                     |  /healthz                    |
                     |  /api/upload   /api/chat     |
                     +--+------------+--------------+
                        |            |
                        | ingest     | RAG
                        v            v
        +-------------------+    +--------------------+
        |  Parsers /        |    | Retrieval          |
        |  Chunking         |    | - embed question   |
        | - format detect   |    | - search Qdrant    |
        | - ts + level      |    | - evidence chunks  |
        +---------+---------+    +---------+----------+
                  |                         |
                  | embeddings              | vectors + metadata
                  v                         v
        +-------------------+    +--------------------+
        | Embedding client  |    |   Qdrant vector    |
        | (Ollama embed API)|    |   database         |
        +-------------------+    +--------------------+
                  |
                  | grounded context
                  v
        +-----------------------------+
        | LLM orchestration           |
        | - Ollama / Groq             |
        | - JSON answer: hypothesis,  |
        |   confidence, next_steps,   |
        |   citations (chunk_ids)     |
        +-----------------------------+
```

---

### Data flow

**Upload / ingestion**

1. User drags a log file (up to a configurable MB limit) into the UI.
2. Frontend sends the file to `POST /api/upload`.
3. Backend:
   - Enforces the max size limit and fails fast with a clear error if exceeded.
   - Computes a SHA‑256 file hash (`file_id`) for deduplication.
   - Samples lines and **auto‑detects log format** (JSON, logfmt, syslog‑like, Java/Hadoop‑like, or unknown).
   - Parses lines to extract:
     - Best‑effort timestamps.
     - Severity levels (TRACE/DEBUG/INFO/WARN/ERROR/FATAL).
   - **Chunks logs** using:
     - Time‑gap based segmentation (e.g. >60s gap → new chunk).
     - Max lines per chunk (to keep embeddings bounded).
     - Extra focused “error windows” around ERROR/WARN bursts.
   - For each chunk:
     - Computes a content hash and checks a SQLite metadata store.
     - If the same file hash + chunk hash already exists, **reuses** that embedding and skips re‑embedding.
     - Otherwise, calls **Ollama embeddings** concurrently to get a vector and upserts:
       - Vector + payload (text, file_id, line range, error counts, timestamps, format) into **Qdrant**.
       - Chunk metadata into **SQLite** (for future dedupe).
   - Returns ingestion stats to the frontend:
     - Total lines, number of chunks, embedded vs reused, ingestion time, detected format.

**Question answering / RAG**

1. User asks a question in the chat panel for a previously uploaded `file_id`.
2. Frontend calls `POST /api/chat` with `{ file_id, question, session_id? }`.
3. Backend:
   - Embeds the question with the same embedding model.
   - Executes a **filtered similarity search** in Qdrant (by `file_id`), with:
     - Top‑K limit from config.
     - Score threshold to drop low‑relevance hits.
   - Converts Qdrant hits into **evidence chunks** with:
     - Chunk IDs, similarity scores, line ranges, timestamps, error/warn counts, source, and short excerpts.
   - Feeds the question + evidence (and optional short conversation history) into the configured LLM:
     - Strict system prompt: must output JSON, must cite evidence by `chunk_id`, must be explicit about uncertainty.
     - Response is parsed and normalized into:
       - Root cause hypothesis.
       - Confidence (`Low` / `Medium` / `High`), with conservative heuristics.
       - Actionable next steps (list).
       - Citations (chunk IDs).
   - If the model returns no valid citations while evidence exists:
     - The backend **fills in citations** from the top evidence chunks.
     - **Lowers confidence** and annotates the hypothesis to be explicit about this adjustment.
   - Multi‑turn:
     - The backend keeps a short per‑session memory in‑memory (question / answer summaries).
     - Each new question includes a compact, prefixed history block, but **log evidence remains the primary ground truth**.
4. Response is returned as `ChatResponse` and visualized:
   - Answer panel: hypothesis, confidence pill, citations list, next‑steps bullets.
   - Evidence panel: retrieved chunks with scores, line ranges, error/warn counts, and highlighted cited chunks.

---

### Backend structure

Backend (`backend/app`):

- `config.py` – Pydantic `Settings` (env‑driven configuration, no hardcoded secrets).
- `models.py` – Pydantic I/O models and internal typed structures.
- `parsers.py` – format detection and per‑line parsing (timestamps + severity).
- `ingest.py` – ingestion pipeline (chunking, concurrency, embeddings, Qdrant + SQLite writes).
- `retrieval.py` – question embedding + Qdrant search, evidence chunk shaping.
- `llm.py` – LLM orchestration (Ollama + optional Groq, JSON contract enforcement).
- `main.py` – FastAPI application and endpoints:
  - `GET /healthz` – status + safe config summary (no secrets).
  - `POST /api/upload` – log ingestion.
  - `POST /api/chat` – RAG + LLM answer, with multi‑turn support.
- `storage/sqlite_store.py` – SQLite metadata store for file + chunk hashes and Qdrant point IDs.
- `storage/qdrant_store.py` – small wrapper around Qdrant client for upsert + search.

All endpoints are async, use typed Pydantic schemas, and separate concerns cleanly.

---

### Frontend structure

Frontend (`frontend`):

- React + Vite, TypeScript, minimal but practical UI.
- `src/App.tsx`:
  - Top‑level layout: upload panel, chat panel, evidence panel.
  - Dark/light theme toggle (CSS variable‑driven).
- `components/UploadPanel.tsx`:
  - Drag‑and‑drop + file input.
  - POSTs to `/api/upload` and displays ingestion stats.
- `components/ChatPanel.tsx`:
  - Question textbox + “Ask” button.
  - Binds to `/api/chat`.
  - Shows session ID for multi‑turn continuity.
- `components/EvidenceList.tsx`:
  - Renders evidence cards with scores, line ranges, timestamps, error/warn counts, highlighted citations.
- `components/DarkModeToggle.tsx`:
  - Simple dark/light toggle that manipulates the `body` class.
- `src/styles/app.css`:
  - Simple, modern layout and color system for dark/light themes.

The frontend is intentionally restrained and focused on observability, not heavy visual design.

---

### Quickstart

#### 1. Prerequisites

- Docker + Docker Compose.
- **Ollama** installed and running locally (for default embeddings + LLM):
  - See `https://ollama.com` for installation.
  - Ensure a suitable embedding model and chat model are pulled, e.g.:
    - `ollama pull nomic-embed-text`
    - `ollama pull llama3.1`
- Optional: **Groq Cloud** account + API key for faster remote inference.

#### 2. Environment

1. Copy the example env file:

   ```bash
   cd incident-rag-copilot
   cp .env.example .env
   ```

2. Edit `.env` as needed:

   - For most local workflows, defaults are sufficient if Ollama is running on `http://localhost:11434`.
   - To enable Groq, set `LLM_PROVIDER=groq` and `GROQ_API_KEY=...`.

#### 3. Start with Docker Compose (recommended)

This runs:

- Qdrant vector DB
- Backend (FastAPI)
- Frontend (static build served via nginx)

```bash
docker compose up --build
```

Then:

- Frontend: `http://localhost:5173`
- Backend API / docs: `http://localhost:8000/docs`
- Qdrant: `http://localhost:6333` (within Docker network; not exposed externally beyond port 6333).

> Note: The backend in `docker-compose.yml` is configured to talk to Ollama at `http://host.docker.internal:11434` so that Ollama can run on your host machine.

#### 4. Local development without Docker

**Backend**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt

cd ..
cp .env.example .env  # if not already done
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Ensure Qdrant is running (either via Docker or a local install) and `QDRANT_URL` matches.

**Frontend**

```bash
cd frontend
npm install
npm run dev
```

By default the frontend talks to `http://localhost:8000` (configured via `VITE_API_BASE` in `.env`).

---

### Configuration reference

All variables are loaded via Pydantic `Settings` from the root `.env`.  
Secrets are never committed; `.env` itself is git‑ignored by default.

| Name                | Description                                                | Default                          | Required |
|---------------------|------------------------------------------------------------|----------------------------------|----------|
| `APP_ENV`           | Environment (`dev` / `test` / `prod`)                      | `dev`                            | no       |
| `API_HOST`          | Backend bind host                                          | `0.0.0.0`                        | no       |
| `API_PORT`          | Backend port                                               | `8000`                           | no       |
| `LOG_LEVEL`         | Logging level                                              | `INFO`                           | no       |
| `MAX_UPLOAD_MB`     | Max upload size (MB)                                       | `50`                             | no       |
| `DATA_DIR`          | Data directory for backend runtime data                    | `./data`                         | no       |
| `SQLITE_PATH`       | SQLite file path for metadata store                        | `./data/metadata.sqlite3`        | no       |
| `QDRANT_URL`        | Qdrant HTTP endpoint                                       | `http://qdrant:6333`             | yes (for ingestion/query) |
| `QDRANT_API_KEY`    | Qdrant API key (if auth enabled)                           | _none_                           | no       |
| `QDRANT_COLLECTION` | Qdrant collection name                                     | `incident_logs`                  | no       |
| `EMBED_PROVIDER`    | Embedding provider (`ollama`)                              | `ollama`                         | no       |
| `OLLAMA_BASE_URL`   | Ollama base URL                                            | `http://localhost:11434`         | yes (if using Ollama) |
| `OLLAMA_EMBED_MODEL`| Embedding model name for Ollama                            | `nomic-embed-text`              | no       |
| `EMBED_CONCURRENCY` | Max concurrent embedding requests                          | `8`                              | no       |
| `EMBED_BATCH_SIZE`  | Logical batch size hint (currently per‑chunk)              | `16`                             | no       |
| `LLM_PROVIDER`      | LLM provider (`ollama` or `groq`)                          | `ollama`                         | no       |
| `OLLAMA_CHAT_MODEL` | Chat model name for Ollama                                 | `llama3.1`                       | no       |
| `GROQ_API_KEY`      | Groq Cloud API key                                         | _none_                           | yes (if `LLM_PROVIDER=groq`) |
| `GROQ_MODEL`        | Groq model name                                            | `llama-3.1-70b-versatile`        | no       |
| `MAX_HISTORY_TURNS` | Max previous Q/A pairs to include in prompt                | `12`                             | no       |
| `VITE_API_BASE`     | Frontend base URL for backend API                          | `http://localhost:8000`          | no       |

---

### Performance notes

- **Concurrent embeddings**:
  - Embeddings are executed via `asyncio` + semaphore against Ollama’s `/api/embeddings` endpoint.
  - Concurrency is controlled by `EMBED_CONCURRENCY`.
- **Chunking for relevance**:
  - Time‑gap segmentation keeps semantically related log lines together.
  - Additional focused windows around dense ERROR/WARN regions improve retrieval quality.
- **No unnecessary re‑embedding**:
  - Each chunk is identified by `(file_sha256, chunk_sha256)` in SQLite.
  - If the same log file is re‑uploaded unchanged, already‑known chunks are reused.
- **Retrieval filtering**:
  - Qdrant search is always filtered by `file_id` to avoid mixing unrelated incidents.
  - A configurable score threshold drops low‑relevance hits instead of returning noisy evidence.
- **Bounded history**:
  - Multi‑turn chat history is truncated to a maximum number of turns, keeping prompts bounded.

All heuristics (gap size, max lines, top‑K, score threshold, concurrency) are conservative but tunable.

---

### Evidence, trust, and uncertainty

- RAG is **mandatory**:
  - Every answer is generated against a set of retrieved chunks.
  - The LLM is instructed to rely solely on provided evidence and to output JSON including `citations`.
- **Citations are enforced**:
  - If evidence chunks exist but the model does not return valid citations, the backend:
    - Injects citations from top‑scoring chunks.
    - Downgrades confidence to `Low`.
    - Adds a note explaining that citations were patched.
- **Weak evidence handling**:
  - If no chunks are retrieved above threshold, the system:
    - Emits a low‑confidence answer describing what additional data would be needed.
    - Makes uncertainty explicit in the hypothesis text.

This design favors correctness and transparency over forced high confidence.

---

### Limitations

- **In‑memory session store**:
  - Multi‑turn history is kept in the backend process memory.
  - Not suitable for horizontally scaled or long‑lived sessions without replacing it with a distributed store (e.g. Redis).
- **Best‑effort parsing**:
  - The parser supports several common formats (JSON, logfmt, syslog‑like, Java/Hadoop‑like), but real‑world logs can be more varied.
  - Mis‑parsed timestamps or levels may affect chunk boundaries or error region focus.
- **Single embedding + LLM model configuration**:
  - The system assumes one embedding model and one chat model at a time.
  - It does not yet perform per‑tenant or per‑incident model routing.
- **No authentication / RBAC**:
  - The demo is intentionally unauthenticated.
  - For production use, integrate authentication, authorization, and auditing.
- **No UI for multi‑file correlation**:
  - Each `file_id` is treated independently.
  - Cross‑service / multi‑log correlation would require additional indexing and schema.

---

### Roadmap

- **Persistence + scaling**
  - Replace in‑memory sessions with a pluggable store (Redis, database) and expose TTL controls.
  - Add structured metrics (Prometheus, OpenTelemetry) for ingestion and query latency / throughput.
- **Richer parsing**
  - Add pluggable parser registry with explicit format selection overrides.
  - Support custom timestamp and severity extraction rules per service/application.
- **Advanced retrieval**
  - Introduce hybrid retrieval (BM25 + dense) for noisy or semi‑structured logs.
  - Add query‑time constraints (time ranges, service names, instance IDs).
- **UI improvements**
  - Timeline visualization of error density across the log.
  - Filters over evidence (severity, time window).
- **Safety and governance**
  - Configurable output filters and guardrails.
  - More granular confidence calibration based on retrieval statistics and LLM reasoning quality.

The current implementation is intended as a solid, production‑leaning baseline that can be extended in these directions without major architectural changes.

