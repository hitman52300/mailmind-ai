"""Central configuration for MailMind AI.

All settings come from environment variables (or a local ``.env`` file).
Secrets are never hardcoded: API keys, OAuth client files and the token
encryption key are read from the environment only.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

import os

# BASE_DIR holds the read-only program files (code, demo dataset). DATA_DIR holds everything
# MailMind writes (database, vectors, logs, keys, .env). They are the same folder when running
# from source; the packaged Windows app sets MAILMIND_HOME to a per-user folder.
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("MAILMIND_HOME") or BASE_DIR).resolve()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=DATA_DIR / ".env", env_prefix="MAILMIND_", extra="ignore", case_sensitive=False
    )

    # General
    app_name: str = "MailMind AI"
    mode: Literal["demo", "live"] = "demo"
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"
    log_dir: Path = DATA_DIR / "logs"

    # Database (SQLite locally; any SQLAlchemy URL such as PostgreSQL/Supabase works)
    database_url: str = f"sqlite:///{(DATA_DIR / 'data' / 'mailmind.db').as_posix()}"

    # Demo mode
    demo_dataset: Path = BASE_DIR / "data" / "demo_emails" / "demo_emails.json"
    # Fixed clock used in demo mode so relative dates and evaluations are reproducible.
    demo_now: Optional[str] = None  # default: value stored inside the dataset

    # LLM: "ollama", "openai" or "none" (rule-based engines only)
    llm_provider: Literal["ollama", "openai", "none"] = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    openai_api_key: Optional[str] = Field(default=None, repr=False)
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 60.0
    llm_temperature: float = 0.1

    # RAG
    chroma_dir: Path = DATA_DIR / "data" / "chroma"
    embedding_backend: Literal["auto", "sentence-transformers", "hashing"] = "auto"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_model: Optional[str] = None  # e.g. cross-encoder/ms-marco-MiniLM-L-6-v2
    chunk_size: int = 700
    chunk_overlap: int = 120
    retrieval_top_k: int = 6
    min_relevance: float = 0.12

    # Google OAuth (Gmail read-only by default)
    google_client_secrets_file: Path = DATA_DIR / "data" / "secrets" / "client_secret.json"
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    enable_calendar_write: bool = False
    enable_gmail_send: bool = False  # MailMind never sends unless this is on AND the user confirms
    gmail_max_results: int = 200
    gmail_initial_sync_days: int = 30

    # Security
    token_encryption_key: Optional[str] = Field(default=None, repr=False)  # Fernet key
    secret_key: Optional[str] = Field(default=None, repr=False)  # API session signing
    trusted_domains: str = "sitech.edu.in,student.sitech.edu.in"

    # Agent
    agent_max_steps: int = 6
    agent_max_retries: int = 1

    # Scheduler
    enable_scheduler: bool = False
    sync_interval_minutes: int = 30
    briefing_hour: int = 8

    @field_validator("trusted_domains")
    @classmethod
    def _strip(cls, v: str) -> str:
        return ",".join(d.strip().lower() for d in v.split(",") if d.strip())

    @property
    def trusted_domain_list(self) -> list[str]:
        return [d for d in self.trusted_domains.split(",") if d]

    @property
    def is_demo(self) -> bool:
        return self.mode == "demo"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
