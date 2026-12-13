"""Revocable sessions: 15-minute access JWTs carrying ``sid`` plus opaque,
rotating refresh tokens (plan: Phase 2).

* Each refresh token is one ``user_sessions`` row; refreshing marks it
  replaced and adds the next generation in the same family.
* Presenting a replaced token again is treated as theft and revokes the whole
  family -- unless it happens within REUSE_GRACE_SECONDS of the rotation,
  which is two tabs refreshing at once: that caller just gets
  ``refresh_superseded`` (no tokens, no revocation) and re-reads its cookies.
* ``get_user`` asks ``is_sid_revoked``: Redis is the fast path (a key per
  revoked sid, kept for as long as an access token can live). If Redis is
  unreachable it falls back to the database, which is the source of truth;
  it never fails open.
* A revocation that cannot reach Redis is still in the database; access
  tokens minted before it then keep working until they expire (15 minutes at
  most) unless Redis is also down at check time, when the DB check catches it.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import redis.asyncio as aioredis
from loguru import logger

from api.constants import REDIS_URL
from api.db import db_client
from api.services.auth.devices import SignInContext
from api.utils.auth import ACCESS_TOKEN_TTL_SECONDS, create_access_token

REFRESH_TOKEN_TTL_DAYS = 30
REUSE_GRACE_SECONDS = 30
# Revoked-sid keys must outlive any access token minted for that sid.
REVOKED_TTL_SECONDS = ACCESS_TOKEN_TTL_SECONDS + 120
_REVOKED_KEY = "auth:revoked_sid:{}"

_redis_client: aioredis.Redis | None = None


def _redis() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            REDIS_URL, decode_responses=True, socket_timeout=1, socket_connect_timeout=1
        )
    return _redis_client


class RefreshError(Exception):
    """code: refresh_invalid | refresh_expired | refresh_revoked |
    refresh_reused | refresh_superseded"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _refresh_expiry() -> datetime:
    return datetime.now(UTC) + timedelta(days=REFRESH_TOKEN_TTL_DAYS)


def _tokens(user, sid: uuid.UUID, refresh_token: str) -> dict:
    return {
        "token": create_access_token(user.id, user.email, str(sid)),
        "expires_in": ACCESS_TOKEN_TTL_SECONDS,
        "refresh_token": refresh_token,
    }


async def start_session(user, ctx: SignInContext, trusted_device_id=None) -> dict:
    """New session family. Returns {token, expires_in, refresh_token}."""
    refresh_token = secrets.token_urlsafe(32)
    sid = await db_client.create_user_session(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        trusted_device_id=trusted_device_id,
        ip=ctx.ip,
        user_agent=ctx.user_agent,
        expires_at=_refresh_expiry(),
    )
    return _tokens(user, sid, refresh_token)


async def refresh(refresh_token: str, ctx: SignInContext) -> tuple[object, dict]:
    """Rotate a refresh token. Returns (user, tokens) or raises RefreshError.
    Disabled accounts raise ensure_account_active's 403."""
    from api.services.auth.depends import ensure_account_active

    row = await db_client.get_user_session_by_refresh_hash(
        hash_refresh_token(refresh_token or "")
    )
    now = datetime.now(UTC)
    if row is None:
        raise RefreshError("refresh_invalid")
    if row.revoked_at is not None:
        raise RefreshError("refresh_revoked")
    if row.replaced_at is not None:
        if now - row.replaced_at <= timedelta(seconds=REUSE_GRACE_SECONDS):
            raise RefreshError("refresh_superseded")
        logger.warning(
            f"Refresh token reuse for user {row.user_id}, family {row.family_id}: "
            "revoking the family"
        )
        await revoke_sessions(row.user_id, family_id=row.family_id)
        raise RefreshError("refresh_reused")
    if row.expires_at <= now:
        raise RefreshError("refresh_expired")

    user = await db_client.get_user_by_id(row.user_id)
    if user is None:
        raise RefreshError("refresh_invalid")
    await ensure_account_active(user)

    new_token = secrets.token_urlsafe(32)
    sid = await db_client.rotate_user_session(
        row.id,
        refresh_token_hash=hash_refresh_token(new_token),
        ip=ctx.ip,
        user_agent=ctx.user_agent,
        expires_at=_refresh_expiry(),
    )
    if sid is None:
        # A parallel refresh rotated (or someone revoked) it first.
        raise RefreshError("refresh_superseded")
    return user, _tokens(user, sid, new_token)


async def _cache_revoked(rows: list[tuple[uuid.UUID, datetime]]) -> None:
    """Push sids whose access tokens may still be live into Redis."""
    cutoff = datetime.now(UTC) - timedelta(seconds=REVOKED_TTL_SECONDS)
    recent = [sid for sid, created_at in rows if created_at >= cutoff]
    if not recent:
        return
    try:
        pipe = _redis().pipeline()
        for sid in recent:
            pipe.set(_REVOKED_KEY.format(sid), "1", ex=REVOKED_TTL_SECONDS)
        await pipe.execute()
    except Exception as e:
        # The DB already has the revocation; see the module docstring.
        logger.error(f"Could not cache {len(recent)} revoked session(s): {e}")


async def revoke_sessions(user_id: int, **filters) -> int:
    """Revoke the user's matching session families (family_id=,
    trusted_device_id=, except_family_id=, or none for all). Returns the
    number of rows revoked."""
    rows = await db_client.revoke_user_sessions(user_id, **filters)
    await _cache_revoked(rows)
    return len(rows)


async def is_sid_revoked(sid: str, user_id: int) -> bool:
    """True if the session is revoked (or isn't this user's)."""
    try:
        return bool(await _redis().exists(_REVOKED_KEY.format(sid)))
    except Exception as e:
        logger.warning(f"Revoked-session cache unavailable, checking the DB: {e}")
    try:
        row = await db_client.get_user_session(uuid.UUID(sid))
    except ValueError:
        return True
    return row is None or row.user_id != user_id or row.revoked_at is not None


async def family_of(sid: str | None) -> uuid.UUID | None:
    if not sid:
        return None
    try:
        row = await db_client.get_user_session(uuid.UUID(sid))
    except ValueError:
        return None
    return row.family_id if row else None


async def revoke_everything(user_id: int, *, keep_sid: str | None = None) -> None:
    """Password change, email change, sign out everywhere: end every other
    session, drop every trusted device, and retire legacy (sid-less) JWTs."""
    keep_family = await family_of(keep_sid)
    if keep_family is not None:
        await revoke_sessions(user_id, except_family_id=keep_family)
    else:
        await revoke_sessions(user_id)
    await db_client.revoke_trusted_devices(user_id)
    await db_client.set_user_tokens_valid_after(user_id)
