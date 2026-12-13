"""Abuse limits for the public sign-in routes (Redis sliding windows)."""

import math

from api.services.auth.session import auth_error
from api.services.call_concurrency.rate_limiter import rate_limiter

CODE_SEND_WINDOW_SECONDS = 3600
# Strict per (email, IP) so one attacker can't use up a victim's sends; the
# looser per-email cap still bounds mail to one inbox across many IPs.
CODE_SENDS_PER_EMAIL_IP = 5
CODE_SENDS_PER_EMAIL = 30
CODE_SENDS_PER_IP = 20
VERIFY_FAILURE_WINDOW_SECONDS = 86400
VERIFY_FAILURES_PER_EMAIL = 10
LOGIN_FAILURE_WINDOW_SECONDS = 60
LOGIN_FAILURES_PER_IP = 20


async def _retry_after(scope_key: str, limit: int, window: int) -> int:
    wait = await rate_limiter.get_next_available_slot(
        0, limit, scope_key=scope_key, window_seconds=window
    )
    return max(1, math.ceil(wait))


async def enforce_code_send_limit(email: str, ip: str | None, error_code: str) -> None:
    """Per hour: 5 per (email, IP), 30 per email, 20 per IP.

    Shared by signup and otp/start.
    """
    email = email.lower()
    buckets = [
        (f"auth:code_send:email_ip:{email}:{ip or '-'}", CODE_SENDS_PER_EMAIL_IP),
        (f"auth:code_send:email:{email}", CODE_SENDS_PER_EMAIL),
    ]
    if ip:
        buckets.append((f"auth:code_send:ip:{ip}", CODE_SENDS_PER_IP))
    for scope_key, limit in buckets:
        allowed = await rate_limiter.acquire_token(
            0, limit, scope_key=scope_key, window_seconds=CODE_SEND_WINDOW_SECONDS
        )
        if not allowed:
            raise auth_error(
                429,
                error_code,
                "Too many codes requested. Please try again later.",
                retry_after=await _retry_after(
                    scope_key, limit, CODE_SEND_WINDOW_SECONDS
                ),
            )


def _login_key(ip: str) -> str:
    return f"auth:login_failures:ip:{ip}"


async def ensure_login_allowed(ip: str | None) -> None:
    """Checked before the password, so a blocked IP can't keep guessing."""
    if ip and await rate_limiter.is_rate_limited(
        _login_key(ip), LOGIN_FAILURES_PER_IP, LOGIN_FAILURE_WINDOW_SECONDS
    ):
        raise auth_error(
            429,
            "rate_limited",
            "Too many failed sign-in attempts. Please try again shortly.",
            retry_after=await _retry_after(
                _login_key(ip), LOGIN_FAILURES_PER_IP, LOGIN_FAILURE_WINDOW_SECONDS
            ),
        )


async def record_login_failure(ip: str | None) -> None:
    if ip:
        await rate_limiter.acquire_token(
            0,
            LOGIN_FAILURES_PER_IP,
            scope_key=_login_key(ip),
            window_seconds=LOGIN_FAILURE_WINDOW_SECONDS,
        )


def _verify_failure_key(email: str) -> str:
    return f"auth:otp_verify_failures:email:{email.lower()}"


async def verify_budget_exhausted(email: str) -> bool:
    """10 wrong codes per email per 24h, across all of its challenges."""
    return await rate_limiter.is_rate_limited(
        _verify_failure_key(email),
        VERIFY_FAILURES_PER_EMAIL,
        VERIFY_FAILURE_WINDOW_SECONDS,
    )


async def record_verify_failure(email: str) -> None:
    await rate_limiter.acquire_token(
        0,
        VERIFY_FAILURES_PER_EMAIL,
        scope_key=_verify_failure_key(email),
        window_seconds=VERIFY_FAILURE_WINDOW_SECONDS,
    )
