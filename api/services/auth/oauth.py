"""Sign in with Google / Microsoft: authorization code + PKCE + state.

The id_token is read straight from the provider's token endpoint over TLS with
our client secret, so (OIDC Core 3.1.3.7) we check iss/aud/nonce instead of
fetching signing keys.
"""

import base64
import hashlib
import json
import hmac
import secrets
from urllib.parse import urlencode

import httpx
import jwt
import redis.asyncio as aioredis
from fastapi import HTTPException
from loguru import logger

from api.constants import (
    BACKEND_API_ENDPOINT,
    ENABLE_SIGNUP,
    GOOGLE_OAUTH_CLIENT_ID,
    GOOGLE_OAUTH_CLIENT_SECRET,
    MICROSOFT_OAUTH_CLIENT_ID,
    MICROSOFT_OAUTH_CLIENT_SECRET,
    MICROSOFT_OAUTH_TENANT,
    REDIS_URL,
    UI_APP_URL,
)
from api.db import db_client
from api.db.user_client import DuplicateEmailError
from api.services.accounts import create_self_signup_account
from api.services.auth.depends import ensure_account_active
from api.services.auth.devices import SignInContext

STATE_TTL_SECONDS = 600
EXCHANGE_CODE_TTL_SECONDS = 60
# Tenant id Microsoft uses for every personal (consumer) account.
MICROSOFT_CONSUMER_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
# Binds the callback to the browser that started the flow (login CSRF).
STATE_COOKIE_NAME = "voice42_oauth_state"
STATE_COOKIE_PATH = "/api/v1/auth/oauth"


class OAuthError(Exception):
    """Ends the callback with a redirect to /auth/login?error=<code>."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_redis_client: aioredis.Redis | None = None


async def _redis() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)
    return _redis_client


def _provider_config(provider: str) -> dict | None:
    if provider == "google" and GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET:
        return {
            "client_id": GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": GOOGLE_OAUTH_CLIENT_SECRET,
            "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_url": "https://oauth2.googleapis.com/token",
        }
    if (
        provider == "microsoft"
        and MICROSOFT_OAUTH_CLIENT_ID
        and MICROSOFT_OAUTH_CLIENT_SECRET
    ):
        base = f"https://login.microsoftonline.com/{MICROSOFT_OAUTH_TENANT}/oauth2/v2.0"
        return {
            "client_id": MICROSOFT_OAUTH_CLIENT_ID,
            "client_secret": MICROSOFT_OAUTH_CLIENT_SECRET,
            "auth_url": f"{base}/authorize",
            "token_url": f"{base}/token",
        }
    return None


def enabled_providers() -> dict:
    return {p: _provider_config(p) is not None for p in ("google", "microsoft")}


def redirect_uri(provider: str) -> str:
    return f"{BACKEND_API_ENDPOINT.rstrip('/')}/api/v1/auth/oauth/{provider}/callback"


def safe_return_to(return_to: str | None) -> str:
    """Only same-site relative paths; anything else becomes "/"."""
    if (
        not return_to
        or not return_to.startswith("/")
        or return_to.startswith("//")
        or "\\" in return_to
        # Browsers drop tabs/newlines, which would turn "/\t/x" into "//x".
        or any(ord(ch) < 0x20 for ch in return_to)
    ):
        return "/"
    return return_to


def state_cookie_value(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def state_cookie_secure() -> bool:
    return not BACKEND_API_ENDPOINT.startswith("http://localhost")


def login_error_url(code: str) -> str:
    return f"{UI_APP_URL.rstrip('/')}/auth/login?{urlencode({'error': code})}"


async def build_authorization_url(
    provider: str, return_to: str | None
) -> tuple[str, str]:
    """Return (provider URL, state). The route sets the state cookie."""
    config = _provider_config(provider)
    if config is None:
        raise HTTPException(status_code=404, detail="Not found")

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    nonce = secrets.token_urlsafe(16)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    redis = await _redis()
    await redis.set(
        f"auth:oauth:state:{state}",
        json.dumps(
            {
                "provider": provider,
                "verifier": verifier,
                "nonce": nonce,
                "return_to": safe_return_to(return_to),
            }
        ),
        ex=STATE_TTL_SECONDS,
    )
    params = {
        "client_id": config["client_id"],
        "response_type": "code",
        "redirect_uri": redirect_uri(provider),
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    if provider == "microsoft":
        params["response_mode"] = "query"
    return f"{config['auth_url']}?{urlencode(params)}", state


async def _exchange_code(provider: str, code: str, verifier: str, nonce: str) -> dict:
    """Swap the code for an id_token and return its checked claims."""
    config = _provider_config(provider)
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(
            config["token_url"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri(provider),
                "client_id": config["client_id"],
                "client_secret": config["client_secret"],
                "code_verifier": verifier,
            },
        )
    response.raise_for_status()
    claims = jwt.decode(
        response.json()["id_token"], options={"verify_signature": False}
    )

    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if config["client_id"] not in audiences or claims.get("nonce") != nonce:
        raise OAuthError("oauth_failed")
    if provider == "google":
        issuer_ok = claims.get("iss") in GOOGLE_ISSUERS
    else:
        tid = claims.get("tid")
        issuer_ok = claims.get("iss") == f"https://login.microsoftonline.com/{tid}/v2.0"
        if MICROSOFT_OAUTH_TENANT not in ("common", "organizations", "consumers"):
            issuer_ok = issuer_ok and tid == MICROSOFT_OAUTH_TENANT
    if not issuer_ok or not claims.get("sub"):
        raise OAuthError("oauth_failed")
    return claims


def _truthy(value) -> bool:
    return value is True or str(value).lower() in ("true", "1")


def identity_from_claims(provider: str, claims: dict) -> tuple[str, str | None, bool, str | None]:
    """(subject, email, email_is_verified, name).

    Microsoft: the `email` claim of a work/school account is whatever the
    tenant admin typed (nOAuth), so it only counts as verified for personal
    accounts or when Entra says the domain owner verified it (xms_edov).
    """
    email = (claims.get("email") or "").strip().lower() or None
    if provider == "google":
        verified = _truthy(claims.get("email_verified"))
    else:
        verified = claims.get("tid") == MICROSOFT_CONSUMER_TENANT_ID or _truthy(
            claims.get("xms_edov")
        )
    return claims["sub"], email, bool(email) and verified, claims.get("name")


async def _link_identity(user, provider: str, subject: str, email: str | None):
    """Link the identity; if a parallel callback linked it first, use its user."""
    if await db_client.create_user_identity(
        user_id=user.id, provider=provider, provider_subject=subject, email=email
    ):
        return user
    identity = await db_client.get_user_identity(provider, subject)
    owner = await db_client.get_user_by_id(identity.user_id) if identity else None
    if owner is None:
        raise OAuthError("oauth_failed")
    if getattr(owner, "is_developer", False):
        raise OAuthError("developer_password_only")
    await ensure_account_active(owner)
    return owner


async def _resolve_user(
    provider: str,
    claims: dict,
    ip: str | None = None,
    device_token: str | None = None,
):
    """Return (user, organization_id or None, is_new_user).

    Developers never sign in this way (password only); super-admins may. ensure_account_active
    raises 403 for disabled accounts, which the callback maps to
    account_disabled.
    """
    subject, email, verified, name = identity_from_claims(provider, claims)

    identity = await db_client.get_user_identity(provider, subject)
    if identity is not None:
        user = await db_client.get_user_by_id(identity.user_id)
        if user is None:
            raise OAuthError("oauth_failed")
        if getattr(user, "is_developer", False):
            raise OAuthError("developer_password_only")
        await ensure_account_active(user)
        return user, None, False

    # Linking or creating by email needs an email the provider vouches for.
    # An unverified one would let someone claim another person's account or
    # squat their address, so they must use the email code instead.
    if not verified:
        raise OAuthError("email_unverified_at_provider")

    user = await db_client.get_user_by_email(email)
    if user is not None:
        if getattr(user, "is_developer", False):
            raise OAuthError("developer_password_only")
        # Nobody proved this account's email (e.g. an old unverified local
        # signup): it may be a squatter's, so don't hand it to this login.
        if getattr(user, "email_verified_at", None) is None:
            raise OAuthError("account_unverified")
        await ensure_account_active(user)
        # Linking never touches the role or organization.
        return await _link_identity(user, provider, subject, email), None, False

    if not ENABLE_SIGNUP:
        raise OAuthError("signup_disabled")
    try:
        user, organization = await create_self_signup_account(
            email=email,
            password_hash=None,
            name=name,
            ip=ip,
            device_token=device_token,
        )
    except DuplicateEmailError:
        raise OAuthError("oauth_failed")
    owner = await _link_identity(user, provider, subject, email)
    if owner.id != user.id:
        return owner, None, False
    return user, organization.id, True


async def complete_callback(
    provider: str,
    code: str | None,
    state: str | None,
    error: str | None,
    state_cookie: str | None,
    ip: str | None = None,
    device_token: str | None = None,
    ctx: SignInContext | None = None,
) -> str:
    """Handle the provider's redirect. Returns the UI URL to redirect to.

    Like a password sign-in, an untrusted browser gets an emailed code: the
    one-time code then exchanges for {otp_required, challenge_id} instead of
    a session.
    """
    from api.services.auth import otp

    if ctx is None:
        ctx = SignInContext(ip=ip, user_agent=None, country=None, device_token=None)
    if _provider_config(provider) is None:
        raise HTTPException(status_code=404, detail="Not found")

    stored = None
    if state:
        raw = await (await _redis()).getdel(f"auth:oauth:state:{state}")
        stored = json.loads(raw) if raw else None
    cookie_ok = bool(state and state_cookie) and hmac.compare_digest(
        state_cookie.encode(), state_cookie_value(state).encode()
    )
    if stored is None or stored.get("provider") != provider or not cookie_ok:
        return login_error_url("oauth_state_mismatch")
    if error or not code:
        return login_error_url("oauth_failed")

    try:
        claims = await _exchange_code(
            provider, code, stored["verifier"], stored["nonce"]
        )
        user, organization_id, is_new_user = await _resolve_user(
            provider, claims, ip, device_token
        )
    except OAuthError as e:
        return login_error_url(e.code)
    except HTTPException as e:
        if e.status_code == 403:
            return login_error_url("account_disabled")
        logger.exception(f"OAuth {provider} callback failed")
        return login_error_url("oauth_failed")
    except Exception:
        logger.exception(f"OAuth {provider} callback failed")
        return login_error_url("oauth_failed")

    try:
        payload = await otp.complete_sign_in(
            user, ctx, is_new_user=is_new_user, organization_id=organization_id
        )
    except HTTPException as e:
        if e.status_code == 429:
            return login_error_url("otp_rate_limited")
        raise
    one_time_code = secrets.token_urlsafe(32)
    await (await _redis()).set(
        f"auth:oauth:code:{one_time_code}",
        json.dumps(payload),
        ex=EXCHANGE_CODE_TTL_SECONDS,
    )
    query = urlencode({"code": one_time_code, "return_to": stored["return_to"]})
    return f"{UI_APP_URL.rstrip('/')}/auth/oauth/complete?{query}"


async def exchange_one_time_code(code: str) -> dict | None:
    """Return the stored AuthResponse (or otp_required) once, then forget it."""
    raw = await (await _redis()).getdel(f"auth:oauth:code:{code}")
    return json.loads(raw) if raw else None
