import uuid
from typing import Annotated

import jwt
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import RedirectResponse
from loguru import logger

from api.constants import ENABLE_SIGNUP, ENFORCE_GLOBAL_AI_MODELS, UI_APP_URL
from api.db import db_client
from api.db.models import UserModel
from api.enums import PostHogEvent
from api.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    OAuthExchangeRequest,
    OAuthProvidersResponse,
    OtpChallengeResponse,
    OtpRequiredResponse,
    OtpStartRequest,
    OtpVerifyRequest,
    ResetPasswordRequest,
    SignupChallengeResponse,
    SignupRequest,
    TokenRefreshRequest,
    TokenRefreshResponse,
    TrustedDeviceResponse,
    UpdateProfileRequest,
    UserResponse,
    UserSessionResponse,
    VerifiedAuthResponse,
)
from api.services import accounts
from api.services.auth import devices, oauth, otp, user_sessions
from api.services.auth.depends import (
    ensure_account_active,
    get_user,
    require_local_auth,
)
from api.services.auth.rate_limits import ensure_login_allowed, record_login_failure
from api.services.auth.session import auth_error, client_ip
from api.services.posthog_client import capture_event
from api.services.email import send_password_reset_email
from api.utils.auth import (
    PASSWORD_RESET_EXPIRY_MINUTES,
    create_password_reset_token,
    decode_jwt_token,
    decode_password_reset_token,
    hash_password,
    reset_token_matches_user,
    verify_password,
)

REFRESH_COOKIE = "42v_rt"

def _set_device_cookie(response, value: str | None) -> None:
    if value:
        response.set_cookie(
            accounts.DEVICE_COOKIE,
            value,
            max_age=accounts.DEVICE_COOKIE_MAX_AGE,
            path="/",
            secure=oauth.state_cookie_secure(),
            httponly=True,
            samesite="lax",
        )


router = APIRouter(
    prefix="/auth",
    tags=["auth"],
)


@router.post(
    "/signup",
    response_model=SignupChallengeResponse,
    dependencies=[Depends(require_local_auth)],
)
async def signup(
    request: SignupRequest, http_request: Request, background_tasks: BackgroundTasks
):
    """Start a verified signup: email a code; the account is made on verify."""
    if not ENABLE_SIGNUP:
        raise HTTPException(status_code=403, detail="Signup is disabled")

    challenge = await otp.start_challenge(
        email=request.email,
        purpose=otp.PURPOSE_SIGNUP,
        background_tasks=background_tasks,
        ip=client_ip(http_request),
        user_agent=http_request.headers.get("user-agent"),
        name=request.name,
        password=request.password,
        rate_limit_code="rate_limited",
    )
    return {**challenge, "verification_required": True}


@router.post(
    "/otp/start",
    response_model=OtpChallengeResponse,
    dependencies=[Depends(require_local_auth)],
)
async def otp_start(
    request: OtpStartRequest, http_request: Request, background_tasks: BackgroundTasks
):
    if request.purpose == otp.PURPOSE_SIGNUP and not ENABLE_SIGNUP:
        raise auth_error(403, "signup_disabled", "Signup is disabled.")
    return await otp.start_challenge(
        email=request.email,
        purpose=request.purpose,
        background_tasks=background_tasks,
        ip=client_ip(http_request),
        user_agent=http_request.headers.get("user-agent"),
        name=request.name,
    )


@router.post(
    "/otp/verify",
    response_model=VerifiedAuthResponse,
    dependencies=[Depends(require_local_auth)],
)
async def otp_verify(
    request: OtpVerifyRequest, http_request: Request, response: Response
):
    device_id, new_cookie = accounts.device_cookie(
        http_request.cookies.get(accounts.DEVICE_COOKIE)
    )
    _set_device_cookie(response, new_cookie)
    ctx, new_auth_device = devices.sign_in_context(
        http_request, mint_device=request.trust_device
    )
    if new_auth_device:
        devices.set_device_cookie(response, new_auth_device)
    return await otp.verify_challenge(
        request.challenge_id,
        request.code,
        ip=client_ip(http_request),
        device_token=device_id,
        ctx=ctx,
        trust_device=request.trust_device,
    )


@router.get(
    "/oauth/providers",
    response_model=OAuthProvidersResponse,
    dependencies=[Depends(require_local_auth)],
)
async def oauth_providers():
    return oauth.enabled_providers()


@router.get(
    "/oauth/{provider}/start",
    dependencies=[Depends(require_local_auth)],
)
async def oauth_start(
    http_request: Request, provider: str, return_to: str | None = None
):
    url, state = await oauth.build_authorization_url(provider, return_to)
    response = RedirectResponse(url, status_code=302)
    _set_device_cookie(
        response,
        accounts.device_cookie(http_request.cookies.get(accounts.DEVICE_COOKIE))[1],
    )
    response.set_cookie(
        oauth.STATE_COOKIE_NAME,
        oauth.state_cookie_value(state),
        max_age=oauth.STATE_TTL_SECONDS,
        path=oauth.STATE_COOKIE_PATH,
        secure=oauth.state_cookie_secure(),
        httponly=True,
        samesite="lax",
    )
    return response


@router.get(
    "/oauth/{provider}/callback",
    dependencies=[Depends(require_local_auth)],
)
async def oauth_callback(
    http_request: Request,
    provider: str,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    device_id, new_cookie = accounts.device_cookie(
        http_request.cookies.get(accounts.DEVICE_COOKIE)
    )
    url = await oauth.complete_callback(
        provider,
        code,
        state,
        error,
        http_request.cookies.get(oauth.STATE_COOKIE_NAME),
        ip=client_ip(http_request),
        device_token=device_id,
        ctx=devices.sign_in_context(http_request)[0],
    )
    response = RedirectResponse(url, status_code=302)
    _set_device_cookie(response, new_cookie)
    response.delete_cookie(
        oauth.STATE_COOKIE_NAME,
        path=oauth.STATE_COOKIE_PATH,
        secure=oauth.state_cookie_secure(),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post(
    "/oauth/exchange",
    response_model=VerifiedAuthResponse | OtpRequiredResponse,
    dependencies=[Depends(require_local_auth)],
)
async def oauth_exchange(request: OAuthExchangeRequest):
    payload = await oauth.exchange_one_time_code(request.code)
    if payload is None:
        raise auth_error(
            400, "oauth_code_invalid", "This sign-in link has expired. Please try again."
        )
    return payload


@router.post(
    "/login",
    response_model=AuthResponse | OtpRequiredResponse,
    dependencies=[Depends(require_local_auth)],
)
async def login(
    request: LoginRequest, http_request: Request, background_tasks: BackgroundTasks
):
    """Password sign-in. A trusted browser gets a session; any other browser
    gets {otp_required, challenge_id} and an emailed code (/auth/otp/verify).
    Calling this again with the same password sends a fresh code."""
    ip = client_ip(http_request)
    await ensure_login_allowed(ip)

    # Look up user by email
    user = await db_client.get_user_by_email(request.email)
    if (
        not user
        or not user.password_hash
        or not verify_password(request.password, user.password_hash)
    ):
        await record_login_failure(ip)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Only after the password is right, so this message can't be used to find
    # out which emails have an account.
    await ensure_account_active(user)

    ctx, _ = devices.sign_in_context(http_request)
    result = await otp.complete_sign_in(user, ctx, background_tasks=background_tasks)
    if not result.get("otp_required"):
        capture_event(
            distinct_id=str(user.provider_id),
            event=PostHogEvent.SIGNED_IN,
            properties={
                "organization_id": user.selected_organization_id,
                "auth_provider": "local",
            },
        )
    return result


def _bearer_sid(authorization: str | None) -> str | None:
    """sid of the (already authenticated) bearer token; None for legacy."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    try:
        return decode_jwt_token(token).get("sid")
    except jwt.PyJWTError:
        return None


async def get_session_user(
    user: Annotated[UserModel, Depends(get_user)],
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> UserModel:
    """Session management is for people signed in to the app, not API keys."""
    if x_api_key:
        raise HTTPException(status_code=403, detail="Not available with an API key")
    return user


@router.post(
    "/token/refresh",
    response_model=TokenRefreshResponse,
    dependencies=[Depends(require_local_auth)],
)
async def token_refresh(request: TokenRefreshRequest, http_request: Request):
    """Swap a refresh token for a new access token and a new refresh token.
    The old refresh token stops working; reusing it signs the session out."""
    token = request.refresh_token or http_request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise auth_error(401, "refresh_invalid", "Please sign in again.")
    ctx, _ = devices.sign_in_context(http_request)
    try:
        _, tokens = await user_sessions.refresh(token, ctx)
    except user_sessions.RefreshError as e:
        raise auth_error(401, e.code, "Please sign in again.")
    return tokens


@router.post(
    "/logout",
    status_code=204,
    dependencies=[Depends(require_local_auth)],
)
async def logout(request: LogoutRequest, http_request: Request):
    """End the session the refresh token belongs to (idempotent)."""
    token = request.refresh_token or http_request.cookies.get(REFRESH_COOKIE)
    row = (
        await db_client.get_user_session_by_refresh_hash(
            user_sessions.hash_refresh_token(token)
        )
        if token
        else None
    )
    if row is not None:
        await user_sessions.revoke_sessions(row.user_id, family_id=row.family_id)
    return Response(status_code=204)


@router.get(
    "/devices",
    response_model=list[TrustedDeviceResponse],
    dependencies=[Depends(require_local_auth)],
)
async def list_devices(
    http_request: Request, user: UserModel = Depends(get_session_user)
):
    cookie = http_request.cookies.get(devices.device_cookie_name())
    current_hash = devices.hash_device_token(cookie) if cookie else None
    return [
        TrustedDeviceResponse(
            id=str(d.id),
            label=d.label,
            last_seen_at=d.last_seen_at,
            last_country=d.last_country,
            current=d.device_token_hash == current_hash,
        )
        for d in await db_client.list_trusted_devices(user.id)
    ]


def _uuid_or_404(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")


@router.delete(
    "/devices/{device_id}",
    status_code=204,
    dependencies=[Depends(require_local_auth)],
)
async def revoke_device(device_id: str, user: UserModel = Depends(get_session_user)):
    if not await devices.revoke_device(user.id, _uuid_or_404(device_id)):
        raise HTTPException(status_code=404, detail="Not found")
    return Response(status_code=204)


@router.get(
    "/sessions",
    response_model=list[UserSessionResponse],
    dependencies=[Depends(require_local_auth)],
)
async def list_sessions(
    user: UserModel = Depends(get_session_user),
    authorization: Annotated[str | None, Header()] = None,
):
    current = await user_sessions.family_of(_bearer_sid(authorization))
    return [
        UserSessionResponse(
            id=str(s.family_id),
            label=devices.device_label(s.user_agent),
            ip=str(s.ip) if s.ip else None,
            last_used_at=s.last_used_at,
            current=s.family_id == current,
        )
        for s in await db_client.list_user_sessions(user.id)
    ]


@router.post(
    "/sessions/revoke-all",
    status_code=204,
    dependencies=[Depends(require_local_auth)],
)
async def revoke_all_sessions(
    user: UserModel = Depends(get_session_user),
    authorization: Annotated[str | None, Header()] = None,
):
    """Sign out everywhere else: keeps this session, ends the others and
    drops every trusted device (next sign-in anywhere asks for a code)."""
    await user_sessions.revoke_everything(
        user.id, keep_sid=_bearer_sid(authorization)
    )
    return Response(status_code=204)


@router.delete(
    "/sessions/{session_id}",
    status_code=204,
    dependencies=[Depends(require_local_auth)],
)
async def revoke_session(
    session_id: str, user: UserModel = Depends(get_session_user)
):
    if not await user_sessions.revoke_sessions(
        user.id, family_id=_uuid_or_404(session_id)
    ):
        raise HTTPException(status_code=404, detail="Not found")
    return Response(status_code=204)


@router.post(
    "/forgot-password",
    dependencies=[Depends(require_local_auth)],
)
async def forgot_password(request: ForgotPasswordRequest):
    """Email a password reset link.

    Always answers with the same message so the endpoint cannot be used to
    find out which emails have an account.
    """
    generic = {
        "success": True,
        "message": "If an account exists for that email, a reset link has been sent.",
    }

    user = await db_client.get_user_by_email(request.email)
    if not user or not user.password_hash or not user.email:
        return generic

    token = create_password_reset_token(user.id, user.password_hash)
    reset_url = f"{UI_APP_URL.rstrip('/')}/auth/reset-password?token={token}"
    sent = await send_password_reset_email(
        to_email=user.email,
        reset_url=reset_url,
        recipient_name=user.full_name,
        expires_minutes=PASSWORD_RESET_EXPIRY_MINUTES,
    )
    if not sent:
        logger.error(f"Password reset email could not be sent for user {user.id}")
    return generic


@router.post(
    "/reset-password",
    dependencies=[Depends(require_local_auth)],
)
async def reset_password(request: ResetPasswordRequest):
    """Set a new password using the link sent by /forgot-password."""
    invalid = HTTPException(
        status_code=400,
        detail="This reset link is invalid or has expired. Please request a new one.",
    )
    try:
        user_id, fingerprint = decode_password_reset_token(request.token)
    except (jwt.PyJWTError, ValueError, KeyError):
        raise invalid

    user = await db_client.get_user_by_id(user_id)
    if not user or not reset_token_matches_user(fingerprint, user.password_hash):
        # Unknown user, or the password already changed (link already used).
        raise invalid

    await db_client.set_user_password(user.id, hash_password(request.new_password))
    await user_sessions.revoke_everything(user.id)
    return {"success": True, "message": "Password updated. You can sign in now."}


@router.get("/me", response_model=UserResponse)
async def get_current_user(user: UserModel = Depends(get_user)):
    return UserResponse(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        name=user.full_name,
        organization_id=user.selected_organization_id,
        provider_id=user.provider_id,
        is_superuser=bool(user.is_superuser),
        is_developer=bool(getattr(user, "is_developer", False)),
        role=user.role or "normal_user",
        enforce_global_ai_models=ENFORCE_GLOBAL_AI_MODELS,
        must_change_password=bool(getattr(user, "must_change_password", False)),
    )


@router.put("/me", response_model=UserResponse)
async def update_current_user_profile(
    request: UpdateProfileRequest,
    user: UserModel = Depends(get_user),
):
    """Update profile data (first_name, last_name, name)."""
    values = {}
    if request.first_name is not None:
        values["first_name"] = request.first_name.strip()
    if request.last_name is not None:
        values["last_name"] = request.last_name.strip()
    if request.name is not None:
        values["name"] = request.name.strip()

    # Compute full name if name wasn't explicitly given
    first = values.get("first_name", user.first_name)
    last = values.get("last_name", user.last_name)
    parts = [p for p in [first, last] if p and p.strip()]
    if parts:
        values["name"] = " ".join(parts).strip()

    await db_client.update_user_fields(user.id, **values)

    updated_user = await db_client.get_user_by_id(user.id)
    target = updated_user or user
    return UserResponse(
        id=target.id,
        email=target.email,
        first_name=target.first_name,
        last_name=target.last_name,
        name=target.full_name,
        organization_id=target.selected_organization_id,
        provider_id=target.provider_id,
        is_superuser=bool(target.is_superuser),
        is_developer=bool(getattr(target, "is_developer", False)),
        role=target.role or "normal_user",
        enforce_global_ai_models=ENFORCE_GLOBAL_AI_MODELS,
        must_change_password=bool(getattr(target, "must_change_password", False)),
    )


@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    user: UserModel = Depends(get_user),
    authorization: Annotated[str | None, Header()] = None,
):
    """Change/Reset user password after verifying current password."""
    if not user.password_hash or not verify_password(request.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    new_hash = hash_password(request.new_password)
    await db_client.set_user_password(user.id, new_hash)
    # Every other session and every trusted device ends; this one stays
    # (unless it is a legacy token without a session, which ends too).
    await user_sessions.revoke_everything(
        user.id, keep_sid=_bearer_sid(authorization)
    )

    return {"success": True, "message": "Password changed successfully"}

