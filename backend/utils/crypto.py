"""Encryption for sensitive values (OAuth tokens) at rest using Fernet (AES-128-CBC + HMAC).

The key comes from MAILMIND_TOKEN_ENCRYPTION_KEY. If it is not set, a key is
generated once and stored in data/secrets/token.key with restrictive
permissions so local development still never stores tokens in plain text.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from config import BASE_DIR, get_settings

_KEY_FILE = BASE_DIR / "data" / "secrets" / "token.key"


@lru_cache
def _fernet() -> Fernet:
    key = get_settings().token_encryption_key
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
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Stored token could not be decrypted (wrong key or corrupted data)") from exc


def secret_key() -> bytes:
    """Key used to sign API session tokens."""
    s = get_settings().secret_key
    if s:
        return s.encode()
    # derive a stable key from the Fernet key so local setups work without extra config
    import hashlib
    return hashlib.sha256(b"mailmind-session" + _fernet()._signing_key).digest()  # noqa: SLF001
