"""Logging with automatic redaction of secrets (tokens, keys, passwords)."""
from __future__ import annotations

import logging
import re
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


_configured = False


def setup_logging() -> None:
    global _configured
    if _configured:
        return
    s = get_settings()
    s.log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("mailmind")
    root.setLevel(s.log_level.upper())
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(s.log_dir / "mailmind.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(RedactingFilter())
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    sh.addFilter(RedactingFilter())
    root.addHandler(fh)
    root.addHandler(sh)
    root.propagate = False
    _configured = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(f"mailmind.{name}")
