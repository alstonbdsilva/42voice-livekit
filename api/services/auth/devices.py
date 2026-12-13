"""Trusted browsers: sign-in on one skips the emailed code (plan: Phase 2).

Trust lasts 30 days, slides on each use, and is capped at 90 days from when
it was granted. It is per browser (a random token in an httpOnly cookie; the
database keeps only its hash) and per user, so two people sharing a browser
each have their own trust. A sign-in from a different country than the one
last seen revokes the trust and asks for a code again.
"""

import hashlib
import ipaddress
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Request
from loguru import logger

from api.constants import AUTH_DEVICE_COOKIE_SECURE, BACKEND_API_ENDPOINT
from api.db import db_client
from api.services.billing.geo import ip_country

TRUST_DAYS = 30
TRUST_MAX_DAYS = 90
COOKIE_MAX_AGE = TRUST_MAX_DAYS * 24 * 3600


def device_cookie_secure() -> bool:
    if AUTH_DEVICE_COOKIE_SECURE in ("true", "1", "yes"):
        return True
    if AUTH_DEVICE_COOKIE_SECURE in ("false", "0", "no"):
        return False
    return not BACKEND_API_ENDPOINT.startswith("http://localhost")


def device_cookie_name() -> str:
    # The __Host- prefix makes the browser refuse the cookie unless it is
    # Secure, Path=/ and has no Domain, so it can only be used with Secure.
    return "__Host-42v_dev" if device_cookie_secure() else "42v_dev"


def set_device_cookie(response, token: str) -> None:
    response.set_cookie(
        device_cookie_name(),
        token,
        max_age=COOKIE_MAX_AGE,
        path="/",
        secure=device_cookie_secure(),
        httponly=True,
        samesite="lax",
    )


def hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _safe_ip(value: str | None) -> str | None:
    """Only real addresses go into INET columns (TestClient sends 'testclient')."""
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


@dataclass
class SignInContext:
    ip: str | None
    user_agent: str | None
    country: str | None
    device_token: str | None  # raw cookie value, if the browser has one


def sign_in_context(request: Request, *, mint_device: bool = False) -> tuple[SignInContext, str | None]:
    """Context for a sign-in request, plus a new device token to set as a
    cookie when the browser has none and ``mint_device`` is asked for."""
    from api.services.auth.session import client_ip

    token = request.cookies.get(device_cookie_name()) or None
    new_token = None
    if token is None and mint_device:
        token = new_token = secrets.token_urlsafe(32)
    ctx = SignInContext(
        ip=_safe_ip(client_ip(request)),
        user_agent=(request.headers.get("user-agent") or "")[:512] or None,
        country=ip_country(request),
        device_token=token,
    )
    return ctx, new_token


def device_label(user_agent: str | None) -> str:
    """'Chrome on macOS' style label; good enough to recognise a browser."""
    ua = user_agent or ""
    browser = "Browser"
    for name, pattern in (
        ("Edge", r"Edg(e|A|iOS)?/"),
        ("Opera", r"OPR/|Opera"),
        ("Firefox", r"Firefox/|FxiOS/"),
        ("Chrome", r"Chrome/|CriOS/"),
        ("Safari", r"Safari/"),
    ):
        if re.search(pattern, ua):
            browser = name
            break
    os_name = "unknown OS"
    for name, pattern in (
        ("iOS", r"iPhone|iPad|iPod"),
        ("Android", r"Android"),
        ("ChromeOS", r"CrOS"),
        ("Windows", r"Windows"),
        ("macOS", r"Mac OS X|Macintosh"),
        ("Linux", r"Linux"),
    ):
        if re.search(pattern, ua):
            os_name = name
            break
    return f"{browser} on {os_name}"


async def find_trusted_device(user, ctx: SignInContext):
    """The user's live trust for this browser, slid forward; None if the
    browser is not trusted (or trust just ended because the country changed)."""
    if not ctx.device_token:
        return None
    device = await db_client.find_trusted_device(
        user.id, hash_device_token(ctx.device_token)
    )
    now = datetime.now(UTC)
    if device is None or device.expires_at <= now:
        return None
    if ctx.country and device.last_country and ctx.country != device.last_country:
        logger.info(
            f"Trusted device {device.id} of user {user.id} seen from "
            f"{ctx.country} (was {device.last_country}); trust revoked"
        )
        await revoke_device(user.id, device.id)
        return None
    expires_at = min(now + timedelta(days=TRUST_DAYS), device.created_at + timedelta(days=TRUST_MAX_DAYS))
    await db_client.touch_trusted_device(
        device.id, ip=ctx.ip, country=ctx.country, expires_at=expires_at
    )
    return device


async def trust_device(user, ctx: SignInContext):
    """Trust this browser for the user (after a verified code). Returns the
    device id, reusing live trust if there already is some."""
    if not ctx.device_token:
        return None
    existing = await find_trusted_device(user, ctx)
    if existing is not None:
        return existing.id
    return await db_client.create_trusted_device(
        user_id=user.id,
        device_token_hash=hash_device_token(ctx.device_token),
        label=device_label(ctx.user_agent),
        ip=ctx.ip,
        country=ctx.country,
        expires_at=datetime.now(UTC) + timedelta(days=TRUST_DAYS),
    )


async def revoke_device(user_id: int, device_id) -> bool:
    """Revoke one device and sign out every session that was started on it."""
    from api.services.auth import user_sessions

    revoked = await db_client.revoke_trusted_devices(user_id, device_id=device_id)
    await user_sessions.revoke_sessions(user_id, trusted_device_id=device_id)
    return bool(revoked)
