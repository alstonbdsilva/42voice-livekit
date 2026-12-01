"""Symmetric encryption for third-party tokens stored in the database.

Google access/refresh tokens must never sit in the database as plain text.
The key comes from ``CALENDAR_TOKEN_ENCRYPTION_KEY`` or, when that is not set,
is derived from ``OSS_JWT_SECRET`` so no extra setup is needed.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from api.constants import CALENDAR_TOKEN_ENCRYPTION_KEY, OSS_JWT_SECRET


def _fernet() -> Fernet:
    seed = CALENDAR_TOKEN_ENCRYPTION_KEY or f"calendar-tokens:{OSS_JWT_SECRET}"
    key = base64.urlsafe_b64encode(hashlib.sha256(seed.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_token(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_token(encrypted: str) -> str | None:
    """Return the plain token, or None when it can't be decrypted (key changed)."""
    try:
        return _fernet().decrypt(encrypted.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
