"""Emailed 6-digit codes for verified signup and passwordless sign-in.

Signup keeps the pending name/password hash on the challenge and only creates
the user once the code is verified, so nobody can claim someone else's email.
"""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks, HTTPException

from api.constants import AUTH_SIGNIN_OTP_REQUIRED, OTP_PEPPER
from api.db import db_client
from api.services.accounts import create_self_signup_account
from api.services.auth import devices
from api.services.auth.depends import ensure_account_active
from api.services.auth.devices import SignInContext
from api.db.user_client import DuplicateEmailError
from api.services.auth.rate_limits import (
    enforce_code_send_limit,
    record_verify_failure,
    verify_budget_exhausted,
)
from api.services.auth.session import auth_error, issue_auth_response
from api.services.email import send_otp_email
from api.utils.auth import hash_password

CODE_TTL_SECONDS = 600
RESEND_AFTER_SECONDS = 30
PURPOSE_SIGNUP = "signup"
PURPOSE_SIGNIN = "signin"
# Second step after a correct password / OAuth on an untrusted browser. Only
# created server-side once the first factor passed, so unlike "signin" it is
# allowed for superusers too.
PURPOSE_LOGIN = "login"


def _hash_code(challenge_id: uuid.UUID, code: str) -> str:
    message = f"{challenge_id}:{code}".encode()
    return hmac.new(OTP_PEPPER.encode(), message, hashlib.sha256).hexdigest()


def _email_taken() -> HTTPException:
    return auth_error(409, "email_taken", "An account with this email already exists.")


def _locked() -> HTTPException:
    return auth_error(423, "otp_locked", "Too many wrong codes.")


def _invalid(attempts_left: int) -> HTTPException:
    return auth_error(
        400, "otp_invalid", "That code is not right.", attempts_left=attempts_left
    )


async def _can_sign_in(user) -> bool:
    try:
        await ensure_account_active(user)
        return True
    except HTTPException:
        return False


async def start_challenge(
    *,
    email: str,
    purpose: str,
    background_tasks: BackgroundTasks,
    ip: str | None,
    user_agent: str | None,
    name: str | None = None,
    password: str | None = None,
    rate_limit_code: str = "otp_rate_limited",
) -> dict:
    """Create a challenge and email its code (when there is someone to send to).

    signin with an unknown, disabled or superuser email still returns a
    normal-looking challenge, whose stored hash matches no 6-digit code, and
    sends nothing. Superusers sign in with their password only.
    """
    email = email.strip().lower()
    await enforce_code_send_limit(email, ip, rate_limit_code)

    user = await db_client.get_user_by_email(email)
    if purpose == PURPOSE_SIGNUP:
        if user is not None:
            raise _email_taken()
        send = True
    elif user is None or user.is_superuser:
        # Same org lookup a real user costs, so timing doesn't reveal who exists.
        await db_client.get_organization_by_id(0)
        send = False
    else:
        send = await _can_sign_in(user)

    password_hash = None
    if password and purpose == PURPOSE_SIGNUP:
        password_hash = await asyncio.to_thread(hash_password, password)

    challenge_id = uuid.uuid4()
    code = f"{secrets.randbelow(1_000_000):06d}"
    await db_client.create_otp_challenge(
        challenge_id=challenge_id,
        email=email,
        purpose=purpose,
        code_hash=_hash_code(challenge_id, code if send else secrets.token_hex(32)),
        expires_at=datetime.now(UTC) + timedelta(seconds=CODE_TTL_SECONDS),
        ip=ip,
        user_agent=(user_agent or "")[:512] or None,
        pending_name=((name or "").strip() or None) if purpose == PURPOSE_SIGNUP else None,
        pending_password_hash=password_hash,
    )
    if send:
        # Sent after the response so known and unknown emails answer equally fast.
        # send_email runs smtplib in asyncio.to_thread, so the loop isn't blocked.
        background_tasks.add_task(send_otp_email, email, code)

    return {
        "challenge_id": str(challenge_id),
        "expires_in": CODE_TTL_SECONDS,
        "resend_after": RESEND_AFTER_SECONDS,
    }


async def start_login_challenge(
    user, ctx: SignInContext, background_tasks: BackgroundTasks | None = None
) -> dict:
    """Email a code to a user who already passed the password / OAuth step."""
    email = user.email.strip().lower()
    await enforce_code_send_limit(email, ctx.ip, "otp_rate_limited")
    challenge_id = uuid.uuid4()
    code = f"{secrets.randbelow(1_000_000):06d}"
    await db_client.create_otp_challenge(
        challenge_id=challenge_id,
        email=email,
        purpose=PURPOSE_LOGIN,
        code_hash=_hash_code(challenge_id, code),
        expires_at=datetime.now(UTC) + timedelta(seconds=CODE_TTL_SECONDS),
        ip=ctx.ip,
        user_agent=ctx.user_agent,
    )
    if background_tasks is not None:
        background_tasks.add_task(send_otp_email, email, code)
    else:
        await send_otp_email(email, code)
    return {
        "otp_required": True,
        "challenge_id": str(challenge_id),
        "expires_in": CODE_TTL_SECONDS,
        "resend_after": RESEND_AFTER_SECONDS,
    }


async def complete_sign_in(
    user,
    ctx: SignInContext,
    *,
    is_new_user: bool = False,
    organization_id: int | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> dict:
    """After the first factor: a session on a trusted browser, otherwise an
    emailed code ({otp_required, challenge_id, ...})."""
    device = await devices.find_trusted_device(user, ctx)
    if device is None and AUTH_SIGNIN_OTP_REQUIRED:
        return await start_login_challenge(user, ctx, background_tasks)
    return await issue_auth_response(
        user,
        is_new_user=is_new_user,
        ctx=ctx,
        organization_id=organization_id,
        trusted_device_id=device.id if device else None,
    )


async def verify_challenge(
    challenge_id: str,
    code: str,
    *,
    ip: str | None = None,
    device_token: str | None = None,
    ctx: SignInContext | None = None,
    trust_device: bool = False,
) -> dict:
    """Check the code and sign in (or create the account for signup).

    ``device_token`` is the billing trial device id; ``ctx.device_token`` is
    the auth device cookie, trusted when ``trust_device`` is set.
    """
    if ctx is None:
        ctx = SignInContext(ip=ip, user_agent=None, country=None, device_token=None)
    try:
        cid = uuid.UUID(str(challenge_id))
    except ValueError:
        raise _invalid(0)

    challenge = await db_client.get_otp_challenge(cid)
    # Unknown and already-used challenges look the same: nothing to reveal.
    if challenge is None or challenge.consumed_at is not None:
        raise _invalid(0)

    # Per-email guess budget across all challenges, checked before an attempt
    # is spent, so requesting fresh codes doesn't buy more guesses.
    if await verify_budget_exhausted(challenge.email):
        raise _locked()

    attempts = await db_client.claim_otp_attempt(cid)
    if attempts is None:
        if challenge.expires_at <= datetime.now(UTC):
            raise auth_error(410, "otp_expired", "This code has expired.")
        if challenge.attempts >= challenge.max_attempts:
            raise _locked()
        raise _invalid(0)  # used by a parallel request

    if not hmac.compare_digest(_hash_code(cid, code.strip()), challenge.code_hash):
        await record_verify_failure(challenge.email)
        attempts_left = challenge.max_attempts - attempts
        if attempts_left <= 0:
            raise _locked()
        raise _invalid(attempts_left)

    if not await db_client.consume_otp_challenge(cid):
        raise _invalid(0)

    if challenge.purpose == PURPOSE_SIGNUP:
        # Someone may have registered this email since the code was sent.
        if await db_client.get_user_by_email(challenge.email) is not None:
            raise _email_taken()
        try:
            user, organization = await create_self_signup_account(
                email=challenge.email,
                password_hash=challenge.pending_password_hash,
                name=challenge.pending_name,
                ip=ip,
                device_token=device_token,
            )
        except DuplicateEmailError:
            raise _email_taken()
        return await issue_auth_response(
            user,
            is_new_user=True,
            ctx=ctx,
            organization_id=organization.id,
            trusted_device_id=await _maybe_trust(user, ctx, trust_device),
        )

    user = await db_client.get_user_by_email(challenge.email)
    if user is None or (user.is_superuser and challenge.purpose != PURPOSE_LOGIN):
        raise _invalid(0)
    await ensure_account_active(user)
    if getattr(user, "email_verified_at", None) is None:
        # First proof of this email. A password set before it was proven may
        # belong to someone who pre-registered the address, so drop it; the
        # owner can set one again with forgot-password. A "login" code came
        # after that very password was typed, so it stays.
        await db_client.mark_user_email_verified(
            user.id,
            clear_password=bool(user.password_hash)
            and challenge.purpose != PURPOSE_LOGIN,
        )
    return await issue_auth_response(
        user,
        is_new_user=False,
        ctx=ctx,
        trusted_device_id=await _maybe_trust(user, ctx, trust_device),
    )


async def _maybe_trust(user, ctx: SignInContext, trust_device: bool):
    return await devices.trust_device(user, ctx) if trust_device else None
