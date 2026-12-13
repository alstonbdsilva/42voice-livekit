"""Shared bits for the in-house sign-in flows (email code, OAuth)."""

from fastapi import HTTPException, Request

from api.constants import ENFORCE_GLOBAL_AI_MODELS


def auth_error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    """Contract error shape: {"detail": {"code", "message", ...extra}}."""
    headers = {"Retry-After": str(extra["retry_after"])} if "retry_after" in extra else None
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, **extra},
        headers=headers,
    )


def client_ip(request: Request) -> str | None:
    # shortcut: trusts uvicorn's client address; behind a proxy set
    # FORWARDED_ALLOW_IPS so this is the real client, not the proxy.
    return request.client.host if request.client else None


def user_payload(user, organization_id: int | None = None) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "name": user.full_name,
        "organization_id": organization_id or user.selected_organization_id,
        "provider_id": user.provider_id,
        "is_superuser": bool(user.is_superuser),
        "is_developer": bool(getattr(user, "is_developer", False)),
        "role": user.role or "normal_user",
        "enforce_global_ai_models": ENFORCE_GLOBAL_AI_MODELS,
        "must_change_password": bool(getattr(user, "must_change_password", False)),
    }


async def issue_auth_response(
    user,
    *,
    is_new_user: bool,
    ctx,
    organization_id: int | None = None,
    trusted_device_id=None,
) -> dict:
    """Start a session: AuthResponse ({token, refresh_token, expires_in, user})
    plus is_new_user."""
    from api.services.auth import user_sessions

    tokens = await user_sessions.start_session(user, ctx, trusted_device_id)
    return {
        **tokens,
        "user": user_payload(user, organization_id),
        "is_new_user": is_new_user,
    }
