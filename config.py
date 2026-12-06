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
    # development = local laptop defaults; production = strict checks at startup (see validate_for_production)
    environment: Literal["development", "production"] = "development"
    mode: Literal["demo", "live"] = "demo"
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"
    log_dir: Path = DATA_DIR / "logs"
    log_format: Literal["text", "json"] = "text"  # json = one JSON object per line (for log aggregators)
    log_to_file: bool = True  # containers usually log to stdout only

    # Database (SQLite locally; any SQLAlchemy URL such as PostgreSQL/Supabase works)
    database_url: str = f"sqlite:///{(DATA_DIR / 'data' / 'mailmind.db').as_posix()}"
    # Create missing tables on startup. Handy locally; in production run `alembic upgrade head` instead.
    db_auto_create: bool = True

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
    # Alternative for containers/PaaS: paste the whole OAuth client JSON into this env var (takes precedence).
    google_client_secrets_json: Optional[str] = Field(default=None, repr=False)
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    # Public URL of the Streamlit UI. Google redirects back here after sign-in in hosted mode.
    # It must also be listed as an authorised redirect URI on the OAuth client.
    ui_base_url: str = "http://localhost:8501"
    oauth_state_ttl_seconds: int = 600
    # Public URL of a separate web frontend (SPA). When set, the API's Google callback redirects there
    # with the session token in the URL fragment (#token=...) instead of showing a plain HTML page.
    frontend_url: Optional[str] = None
    # Built web UI (e.g. frontend-web/dist) served by FastAPI at "/" so UI and API share one origin.
    web_dist_dir: Path = BASE_DIR / "frontend-web" / "dist"
    # Optional allow-list of Google accounts that may sign in (comma separated). Empty = anyone your
    # OAuth consent screen allows (test users while the app is unverified).
    allowed_emails: str = ""
    # Shown on the public /about, /privacy and /terms pages that Google's OAuth verification checks.
    support_email: Optional[str] = None      # must match the support email on the OAuth consent screen
    legal_operator_name: str = ""            # person or company that runs this server; blank = "the <app> team"
    legal_effective_date: str = "2 December 2026"
    legal_jurisdiction: str = "India"
    enable_calendar_write: bool = False
    # Supabase Auth (email + password accounts). When both are set, people sign up / log in with Supabase and
    # then connect their own Gmail from Settings. The publishable (anon) key is public by design.
    supabase_url: Optional[str] = None            # https://<project-ref>.supabase.co
    supabase_publishable_key: Optional[str] = Field(default=None, repr=False)  # sb_publishable_... or legacy anon key
    supabase_timeout_seconds: float = 15.0
    enable_gmail_send: bool = False  # MailMind never sends unless this is on AND the user confirms
    gmail_max_results: int = 200
    gmail_initial_sync_days: int = 30

    # Security
    token_encryption_key: Optional[str] = Field(default=None, repr=False)  # Fernet key
    secret_key: Optional[str] = Field(default=None, repr=False)  # API session signing
    trusted_domains: str = "sitech.edu.in,student.sitech.edu.in"
    session_ttl_hours: int = 12
    cors_origins: str = "http://localhost:8501,http://localhost:5173,http://127.0.0.1:5173"
    rate_limit_per_minute: int = 120  # per client IP for the API; 0 disables
    expose_docs: Optional[bool] = None  # /docs and /openapi.json; default: on except in production
    enable_demo: bool = True
    # Each demo login builds a private account (CPU heavy), so it has its own tighter limits.
    demo_logins_per_ip_per_minute: int = 5
    demo_logins_per_minute: int = 30  # whole server  # set false on a public deployment if you do not want the shared demo inbox

    # Agent
    agent_max_steps: int = 6
    agent_max_retries: int = 1

    # Scheduler
    enable_scheduler: bool = False
    sync_interval_minutes: int = 30
    briefing_hour: int = 8

    @field_validator("trusted_domains", "allowed_emails")
    @classmethod
    def _strip(cls, v: str) -> str:
        return ",".join(d.strip().lower() for d in v.split(",") if d.strip())

    @property
    def allowed_email_list(self) -> list[str]:
        return [e for e in self.allowed_emails.split(",") if e]

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]
        if self.frontend_url and self.frontend_url.rstrip("/") not in origins:
            origins.append(self.frontend_url.rstrip("/"))
        return origins

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_publishable_key)

    @property
    def docs_enabled(self) -> bool:
        return (not self.is_production) if self.expose_docs is None else self.expose_docs

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def production_problems(self) -> list[str]:
        """Configuration mistakes that are unsafe on a real server. Empty list = OK."""
        problems: list[str] = []
        if not self.token_encryption_key:
            problems.append("MAILMIND_TOKEN_ENCRYPTION_KEY must be set (a Fernet key); auto-generated keys are lost "
                            "when a container restarts, which makes every stored Google token unreadable.")
        else:
            try:
                from cryptography.fernet import Fernet
                Fernet(self.token_encryption_key.encode())
            except Exception:
                problems.append("MAILMIND_TOKEN_ENCRYPTION_KEY is not a valid Fernet key.")
        if not self.secret_key or len(self.secret_key) < 32:
            problems.append("MAILMIND_SECRET_KEY must be set to a random string of at least 32 characters.")
        if self.mode == "live":
            for name, url in (("MAILMIND_GOOGLE_REDIRECT_URI", self.google_redirect_uri),
                              ("MAILMIND_UI_BASE_URL", self.ui_base_url),
                              ("MAILMIND_FRONTEND_URL", self.frontend_url or "https://")):
                if not url.startswith("https://"):
                    problems.append(f"{name} must use https:// in production (got {url!r}).")
        if self.database_url.startswith("sqlite") and os.environ.get("MAILMIND_ALLOW_SQLITE_IN_PRODUCTION") != "1":
            problems.append("SQLite is not suitable for a multi-user server. Set MAILMIND_DATABASE_URL to PostgreSQL "
                            "(or set MAILMIND_ALLOW_SQLITE_IN_PRODUCTION=1 for a single-user box with a persistent disk).")
        if "*" in self.cors_origin_list:
            problems.append("MAILMIND_CORS_ORIGINS must list explicit origins, not '*'.")
        if self.enable_gmail_send:
            problems.append("MAILMIND_ENABLE_GMAIL_SEND must stay false; MailMind is a read-only assistant.")
        return problems

    def validate_for_production(self) -> None:
        if not self.is_production:
            return
        problems = self.production_problems()
        if problems:
            raise RuntimeError("Refusing to start in production with unsafe configuration:\n- " + "\n- ".join(problems))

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
