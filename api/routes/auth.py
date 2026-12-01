import jwt
from fastapi import APIRouter, Depends, HTTPException
from loguru import logger

from api.constants import ENABLE_SIGNUP, ENFORCE_GLOBAL_AI_MODELS, UI_APP_URL
from api.db import db_client
from api.db.models import UserModel
from api.enums import PostHogEvent, UserRole
from api.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    SignupRequest,
    UpdateProfileRequest,
    UserResponse,
)
from api.services.auth.depends import (
    ensure_account_active,
    get_user,
    require_local_auth,
)
from api.services.organization_bootstrap import ensure_organization_bootstrapped
from api.services.posthog_client import capture_event
from api.services.email import send_password_reset_email
from api.utils.auth import (
    PASSWORD_RESET_EXPIRY_MINUTES,
    create_jwt_token,
    create_password_reset_token,
    decode_password_reset_token,
    hash_password,
    reset_token_matches_user,
    verify_password,
)

router = APIRouter(
    prefix="/auth",
    tags=["auth"],
)


@router.post(
    "/signup",
    response_model=AuthResponse,
    dependencies=[Depends(require_local_auth)],
)
async def signup(request: SignupRequest):
    if not ENABLE_SIGNUP:
        raise HTTPException(status_code=403, detail="Signup is disabled")

    # Check if email is already taken
    existing_user = await db_client.get_user_by_email(request.email)
    if existing_user:
        raise HTTPException(status_code=409, detail="Email already registered")

    # Hash password and create user as Partner Admin
    hashed = hash_password(request.password)
    user = await db_client.create_user_with_email(
        email=request.email,
        password_hash=hashed,
        name=request.name,
        role=UserRole.PARTNER_ADMIN.value,
    )

    # Create organization for the user
    org_provider_id = f"org_{user.provider_id}"
    organization, _ = await db_client.get_or_create_organization_by_provider_id(
        org_provider_id=org_provider_id, user_id=user.id
    )

    # Link user to organization
    await db_client.add_user_to_organization(user.id, organization.id)
    await db_client.update_user_selected_organization(user.id, organization.id)

    # Create default service configuration.
    await ensure_organization_bootstrapped(
        organization.id,
        created_by=user.provider_id,
    )

    # Create JWT token
    token = create_jwt_token(user.id, request.email)

    capture_event(
        distinct_id=str(user.provider_id),
        event=PostHogEvent.SIGNED_UP,
        properties={
            "organization_id": organization.id,
            "auth_provider": "local",
        },
    )

    return AuthResponse(
        token=token,
        user=UserResponse(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            name=user.full_name or request.name,
            organization_id=organization.id,
            provider_id=user.provider_id,
            is_superuser=bool(user.is_superuser),
            role=user.role or "normal_user",
            enforce_global_ai_models=ENFORCE_GLOBAL_AI_MODELS,
            must_change_password=bool(getattr(user, "must_change_password", False)),
        ),
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(require_local_auth)],
)
async def login(request: LoginRequest):
    # Look up user by email
    user = await db_client.get_user_by_email(request.email)
    if not user or not user.password_hash:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Verify password
    if not verify_password(request.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Only after the password is right, so this message can't be used to find
    # out which emails have an account.
    await ensure_account_active(user)

    # Create JWT token
    token = create_jwt_token(user.id, user.email)

    capture_event(
        distinct_id=str(user.provider_id),
        event=PostHogEvent.SIGNED_IN,
        properties={
            "organization_id": user.selected_organization_id,
            "auth_provider": "local",
        },
    )

    return AuthResponse(
        token=token,
        user=UserResponse(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            name=user.full_name,
            organization_id=user.selected_organization_id,
            provider_id=user.provider_id,
            is_superuser=bool(user.is_superuser),
            role=user.role or "normal_user",
            enforce_global_ai_models=ENFORCE_GLOBAL_AI_MODELS,
            must_change_password=bool(getattr(user, "must_change_password", False)),
        ),
    )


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
    async with db_client.async_session() as session:
        from sqlalchemy import update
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

        if values:
            await session.execute(
                update(UserModel).where(UserModel.id == user.id).values(**values)
            )
            await session.commit()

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
        role=target.role or "normal_user",
        enforce_global_ai_models=ENFORCE_GLOBAL_AI_MODELS,
        must_change_password=bool(getattr(target, "must_change_password", False)),
    )


@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    user: UserModel = Depends(get_user),
):
    """Change/Reset user password after verifying current password."""
    if not user.password_hash or not verify_password(request.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    new_hash = hash_password(request.new_password)
    async with db_client.async_session() as session:
        from sqlalchemy import update
        await session.execute(
            update(UserModel)
            .where(UserModel.id == user.id)
            .values(password_hash=new_hash, must_change_password=False)
        )
        await session.commit()

    return {"success": True, "message": "Password changed successfully"}

