from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, field_validator


class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    id: int
    email: str | None
    first_name: str | None = None
    last_name: str | None = None
    name: str | None = None
    organization_id: int | None = None
    provider_id: str | None = None
    is_superuser: bool = False
    is_developer: bool = False
    role: str = "normal_user"
    enforce_global_ai_models: bool = False
    must_change_password: bool = False


class UpdateProfileRequest(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    name: str | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("New password must be at least 8 characters")
        return v


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("New password must be at least 8 characters")
        return v


class AuthResponse(BaseModel):
    token: str
    user: UserResponse
    # Session sign-ins (Phase 2): the access token lives expires_in seconds;
    # the refresh token is kept by the UI server in an httpOnly cookie.
    refresh_token: str | None = None
    expires_in: int | None = None


class OtpRequiredResponse(BaseModel):
    """Password/OAuth was right but this browser is not trusted: verify the
    emailed code with /auth/otp/verify."""

    otp_required: Literal[True] = True
    challenge_id: str
    expires_in: int
    resend_after: int


class TokenRefreshRequest(BaseModel):
    # Optional: the refresh token may come in the 42v_rt cookie instead.
    refresh_token: str | None = None


class TokenRefreshResponse(BaseModel):
    token: str
    expires_in: int
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class TrustedDeviceResponse(BaseModel):
    id: str
    label: str | None
    last_seen_at: datetime
    last_country: str | None
    current: bool


class UserSessionResponse(BaseModel):
    id: str
    label: str
    ip: str | None
    last_used_at: datetime
    current: bool


class OtpChallengeResponse(BaseModel):
    challenge_id: str
    expires_in: int
    resend_after: int


class SignupChallengeResponse(OtpChallengeResponse):
    verification_required: bool = True


class OtpStartRequest(BaseModel):
    email: EmailStr
    purpose: Literal["signup", "signin"]
    name: str | None = None


class OtpVerifyRequest(BaseModel):
    # str, not UUID: a malformed id must give 400 otp_invalid, not 422.
    challenge_id: str
    code: str
    trust_device: bool = False


class VerifiedAuthResponse(AuthResponse):
    is_new_user: bool


class OAuthProvidersResponse(BaseModel):
    google: bool
    microsoft: bool


class OAuthExchangeRequest(BaseModel):
    code: str
