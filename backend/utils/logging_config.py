"""Logging with automatic redaction of secrets (tokens, keys, passwords)."""
from __future__ import annotations

import contextvars
import json
import logging
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from config import get_settings

_SECRET_PATTERNS = [
    re.compile(r"(ya29\.[A-Za-z0-9_\-\.]+)"),                      # Google access tokens
    re.compile(r"(1//[A-Za-z0-9_\-]{20,})"),                       # Google refresh tokens
    re.compile(r"(sk-[A-Za-z0-9_\-]{16,})"),                       # OpenAI style keys
    re.compile(r"(?i)((?:access_token|refresh_token|api_key|client_secret|password)\s*[=:]\s*)([^\s,'\"]+)"),
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9_\-\.=]+)"),
]


def redact(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 2:
            text = pat.sub(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        record.msg = redact(msg)
        record.args = ()
        return True


# Set per API request by the request-id middleware so every log line can be correlated.
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line, for log aggregators (Render, Loki, CloudWatch, ...)."""

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            data["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(data, ensure_ascii=False)


_configured = False


def setup_logging() -> None:
    global _configured
    if _configured:
        return
    s = get_settings()
    root = logging.getLogger("mailmind")
    root.setLevel(s.log_level.upper())
    if s.log_format == "json":
        fmt: logging.Formatter = JsonFormatter()
    else:
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if s.log_to_file:
        s.log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(s.log_dir / "mailmind.log", maxBytes=2_000_000, backupCount=3,
                                            encoding="utf-8"))
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(RequestIdFilter())
        h.addFilter(RedactingFilter())
        root.addHandler(h)
    root.propagate = False
    _configured = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(f"mailmind.{name}")
