"""
Application configuration loaded from environment variables.

Rules:
- Never hardcode credentials.
- Keep defaults sensible for local docker-compose dev.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables (and optional `.env`)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App / API
    app_name: str = "incident-rag-copilot"
    app_env: Literal["dev", "test", "prod"] = "dev"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    log_level: str = "INFO"
    max_upload_mb: int = Field(default=50, ge=1, le=200)

    # Storage (metadata + dedupe)
    data_dir: Path = Field(default=Path("./data"))
    sqlite_path: Path = Field(default=Path("./data/metadata.sqlite3"))

    # Qdrant
    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: Optional[str] = None
    qdrant_collection: str = "incident_logs"

    # Retrieval
    retrieval_top_k: int = Field(default=8, ge=1, le=50)
    retrieval_score_threshold: float = Field(default=0.15, ge=0.0, le=1.0)

    # Embeddings
    embed_provider: Literal["ollama"] = "ollama"
    # Ollama supports embeddings via /api/embeddings
    ollama_base_url: str = "http://ollama:11434"
    ollama_embed_model: str = "nomic-embed-text"
    embed_concurrency: int = Field(default=8, ge=1, le=64)
    embed_batch_size: int = Field(default=16, ge=1, le=256)

    # LLM
    llm_provider: Literal["ollama", "groq"] = "ollama"
    ollama_chat_model: str = "llama3.1"
    # Groq (optional)
    groq_api_key: Optional[str] = None
    groq_model: str = "llama-3.1-70b-versatile"

    # Chat
    max_history_turns: int = Field(default=12, ge=1, le=50)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    def public_summary(self) -> dict:
        """Safe config summary for `/healthz` (never include secrets)."""

        return {
            "app_name": self.app_name,
            "app_env": self.app_env,
            "api_host": self.api_host,
            "api_port": self.api_port,
            "log_level": self.log_level,
            "max_upload_mb": self.max_upload_mb,
            "qdrant_url": self.qdrant_url,
            "qdrant_collection": self.qdrant_collection,
            "retrieval_top_k": self.retrieval_top_k,
            "retrieval_score_threshold": self.retrieval_score_threshold,
            "embed_provider": self.embed_provider,
            "ollama_base_url": self.ollama_base_url,
            "ollama_embed_model": self.ollama_embed_model,
            "embed_concurrency": self.embed_concurrency,
            "embed_batch_size": self.embed_batch_size,
            "llm_provider": self.llm_provider,
            "ollama_chat_model": self.ollama_chat_model,
            "groq_model": self.groq_model,
            "max_history_turns": self.max_history_turns,
        }


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s

