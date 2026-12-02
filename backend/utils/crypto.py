"""Encryption for sensitive values (OAuth tokens) at rest using Fernet (AES-128-CBC + HMAC).

The key comes from MAILMIND_TOKEN_ENCRYPTION_KEY. If it is not set, a key is
generated once and stored in data/secrets/token.key with restrictive
permissions so local development still never stores tokens in plain text.
"""
from __future__ import annotations

import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from config import DATA_DIR, get_settings

_KEY_FILE = DATA_DIR / "data" / "secrets" / "token.key"


@lru_cache
def _fernet() -> Fernet:
    return Fernet(_fernet_key().encode())


@lru_cache
def _fernet_key() -> str:
    settings = get_settings()
    key = settings.token_encryption_key
    if not key and settings.is_production:
        raise RuntimeError("MAILMIND_TOKEN_ENCRYPTION_KEY is required in production")
    if not key:
        _KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        if _KEY_FILE.exists():
            key = _KEY_FILE.read_text().strip()
        else:
            key = Fernet.generate_key().decode()
            _KEY_FILE.write_text(key)
            try:
                os.chmod(_KEY_FILE, 0o600)
            except OSError:  # pragma: no cover - Windows
                pass
    return key.decode() if isinstance(key, bytes) else key


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Stored token could not be decrypted (wrong key or corrupted data)") from exc


def secret_key() -> bytes:
    """Key used to sign API session tokens."""
    settings = get_settings()
    s = settings.secret_key
    if s:
        return s.encode()
    if settings.is_production:
        raise RuntimeError("MAILMIND_SECRET_KEY is required in production")
    # Derive a separate, stable key from the Fernet key so local setups work without extra config.
    # (Uses HMAC over the key string; does not rely on private attributes of the Fernet object.)
    import hashlib
    import hmac
    return hmac.new(_fernet_key().encode(), b"mailmind-session-signing", hashlib.sha256).digest()
