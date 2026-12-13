import hashlib
import secrets
import string
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from api.constants import OSS_JWT_EXPIRY_HOURS, OSS_JWT_SECRET


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


ACCESS_TOKEN_TTL_SECONDS = 900


def create_access_token(user_id: int, email: str | None, sid: str) -> str:
    """15-minute access token bound to a revocable session (``sid``)."""
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "email": email,
        "sid": sid,
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS),
    }
    return jwt.encode(payload, OSS_JWT_SECRET, algorithm="HS256")


def create_jwt_token(user_id: int, email: str) -> str:
    """Legacy stateless 30-day token (no ``sid``). No longer issued at sign-in;
    kept so tokens already in the wild, and tests, keep their exact shape."""
    payload = {
        "sub": str(user_id),
        "email": email,
        "exp": datetime.now(UTC) + timedelta(hours=OSS_JWT_EXPIRY_HOURS),
        "iat": datetime.now(UTC),
    }
    return jwt.encode(payload, OSS_JWT_SECRET, algorithm="HS256")


def decode_jwt_token(token: str) -> dict:
    return jwt.decode(token, OSS_JWT_SECRET, algorithms=["HS256"])


PASSWORD_RESET_EXPIRY_MINUTES = 30


def _hash_fingerprint(password_hash: str | None) -> str:
    """Short fingerprint of the current password hash.

    Embedded in the reset token so the link stops working as soon as the
    password changes (single use) without needing a database table.
    """
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:16]


def create_password_reset_token(user_id: int, password_hash: str | None) -> str:
    payload = {
        "sub": str(user_id),
        "purpose": "password_reset",
        "ph": _hash_fingerprint(password_hash),
        "exp": datetime.now(UTC) + timedelta(minutes=PASSWORD_RESET_EXPIRY_MINUTES),
        "iat": datetime.now(UTC),
    }
    return jwt.encode(payload, OSS_JWT_SECRET, algorithm="HS256")


def decode_password_reset_token(token: str) -> tuple[int, str]:
    """Return (user_id, hash fingerprint). Raises jwt errors / ValueError if invalid."""
    payload = decode_jwt_token(token)
    if payload.get("purpose") != "password_reset":
        raise ValueError("Not a password reset token")
    return int(payload["sub"]), str(payload.get("ph", ""))


def reset_token_matches_user(fingerprint: str, password_hash: str | None) -> bool:
    return secrets.compare_digest(fingerprint, _hash_fingerprint(password_hash))


def generate_temporary_password(length: int = 12) -> str:
    """Generate a high-entropy temporary password containing uppercase, lowercase, and digits."""
    chars = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(chars) for _ in range(length))
        if (
            any(c.islower() for c in password)
            and any(c.isupper() for c in password)
            and any(c.isdigit() for c in password)
        ):
            return password
