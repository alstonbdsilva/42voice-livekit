"""Developer console: the platform-level role above super admin.

Only a developer can grant or revoke super admin, disable a super admin, put
the platform (or one feature) into maintenance, and read the audit log and
recent error logs. Every change is audited in the same transaction
(``api/db/developer_client.py``). The first developer is created from the
server shell: ``python -m api.scripts.developer_role grant --email ...``.
"""

from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from api.db import db_client
from api.db.developer_client import PlatformRoleConflict
from api.db.models import UserModel
from api.services import maintenance
from api.services.auth.depends import get_developer
from api.services.auth.user_sessions import revoke_everything
from api.services.observability import log_buffer

router = APIRouter(prefix="/developer", tags=["developer"])
platform_router = APIRouter(prefix="/platform", tags=["platform"])


class DeveloperUser(BaseModel):
    id: int
    email: Optional[str] = None
    name: Optional[str] = None
    role: str
    is_superuser: bool
    is_developer: bool
    is_active: bool
    created_at: Optional[datetime] = None


def _user(u: UserModel) -> DeveloperUser:
    return DeveloperUser(
        id=u.id,
        email=u.email,
        name=u.full_name or None,
        role=u.role or "normal_user",
        is_superuser=bool(u.is_superuser),
        is_developer=bool(u.is_developer),
        is_active=u.is_active is not False,
        created_at=u.created_at,
    )


class _Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v


class RoleChangeRequest(_Reason):
    grant: bool


class StatusChangeRequest(_Reason):
    is_active: bool


def _audit_context(request: Request) -> dict:
    return {
        "ip": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"),
        "request_id": request.headers.get("x-request-id"),
    }


async def _change(
    user_id: int,
    change: str,
    value: bool,
    reason: str,
    request: Request,
    actor: UserModel,
) -> DeveloperUser:
    try:
        updated = await db_client.change_platform_role(
            user_id,
            change=change,
            value=value,
            actor_user_id=actor.id,
            reason=reason,
            **_audit_context(request),
        )
    except PlatformRoleConflict as exc:
        status = {"user_not_found": 404, "not_developer": 403}.get(exc.code, 409)
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "message": exc.message}
        ) from exc
    if not value:
        # A removed role or a disabled account must not live on in open
        # sessions, trusted devices or old tokens.
        await revoke_everything(updated.id)
    return _user(updated)


@router.get("/users", response_model=list[DeveloperUser])
async def list_users(
    q: Optional[str] = Query(None, max_length=200),
    _: UserModel = Depends(get_developer),
) -> list[DeveloperUser]:
    """Super admins and developers; with ``q``, search every user."""
    return [_user(u) for u in await db_client.list_platform_users(q)]


@router.post("/users/{user_id}/superuser", response_model=DeveloperUser)
async def set_superuser(
    user_id: int,
    body: RoleChangeRequest,
    request: Request,
    actor: UserModel = Depends(get_developer),
) -> DeveloperUser:
    """Grant or revoke super admin. Developers only."""
    return await _change(user_id, "superuser", body.grant, body.reason, request, actor)


@router.post("/users/{user_id}/developer", response_model=DeveloperUser)
async def set_developer(
    user_id: int,
    body: RoleChangeRequest,
    request: Request,
    actor: UserModel = Depends(get_developer),
) -> DeveloperUser:
    """Grant or revoke developer. The last developer cannot be removed."""
    return await _change(user_id, "developer", body.grant, body.reason, request, actor)


@router.put("/users/{user_id}/status", response_model=DeveloperUser)
async def set_superuser_status(
    user_id: int,
    body: StatusChangeRequest,
    request: Request,
    actor: UserModel = Depends(get_developer),
) -> DeveloperUser:
    """Disable or re-enable a super admin account."""
    return await _change(user_id, "active", body.is_active, body.reason, request, actor)


class FeatureState(BaseModel):
    key: str
    label: str
    description: str
    disabled: bool
    message: Optional[str] = None


class MaintenanceState(BaseModel):
    enabled: bool
    message: Optional[str] = None
    features: list[FeatureState]
    updated_at: Optional[str] = None
    updated_by_user_id: Optional[int] = None


class FeatureUpdate(BaseModel):
    disabled: bool
    message: Optional[str] = Field(None, max_length=500)


class MaintenanceUpdateRequest(BaseModel):
    enabled: bool
    message: Optional[str] = Field(None, max_length=500)
    features: dict[str, FeatureUpdate] = {}
    reason: Optional[str] = Field(None, max_length=500)


def _maintenance(state: dict) -> MaintenanceState:
    return MaintenanceState(
        enabled=state["enabled"],
        message=state["message"],
        features=[
            FeatureState(
                key=key,
                label=feature.label,
                description=feature.description,
                **state["features"][key],
            )
            for key, feature in maintenance.FEATURES.items()
        ],
        updated_at=state["updated_at"],
        updated_by_user_id=state["updated_by_user_id"],
    )


@router.get("/maintenance", response_model=MaintenanceState)
async def get_maintenance(_: UserModel = Depends(get_developer)) -> MaintenanceState:
    maintenance.invalidate_cache()
    return _maintenance(await maintenance.get_state())


@router.put("/maintenance", response_model=MaintenanceState)
async def update_maintenance(
    body: MaintenanceUpdateRequest,
    request: Request,
    actor: UserModel = Depends(get_developer),
) -> MaintenanceState:
    """Switch maintenance mode or single features on and off."""
    unknown = sorted(set(body.features) - set(maintenance.FEATURES))
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"Unknown feature(s): {', '.join(unknown)}"
        )
    try:
        state = await maintenance.set_state(
            enabled=body.enabled,
            message=body.message,
            features={k: f.model_dump() for k, f in body.features.items()},
            actor_user_id=actor.id,
            reason=body.reason,
            **_audit_context(request),
        )
    except PlatformRoleConflict as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": exc.message}
        ) from exc
    return _maintenance(state)


class AuditLogEntry(BaseModel):
    id: int
    occurred_at: datetime
    actor_user_id: int
    actor_email: Optional[str] = None
    actor_role: Optional[str] = None
    action: str
    target_type: str
    target_id: int
    target_email: Optional[str] = None
    before: Optional[dict[str, Any]] = None
    after: Optional[dict[str, Any]] = None
    reason: Optional[str] = None
    ip: Optional[str] = None


class AuditLogResponse(BaseModel):
    items: list[AuditLogEntry]
    total: int


@router.get("/audit-logs", response_model=AuditLogResponse)
async def list_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    action: Optional[str] = Query(None, max_length=100),
    _: UserModel = Depends(get_developer),
) -> AuditLogResponse:
    """The admin audit log (every privileged action), newest first."""
    items, total = await db_client.list_admin_audit(
        limit=limit, offset=offset, action=action
    )
    return AuditLogResponse(items=[AuditLogEntry(**i) for i in items], total=total)


class LogEntry(BaseModel):
    ts: str
    level: str
    message: str
    source: Optional[str] = None
    run_id: Optional[str] = None
    exception: Optional[str] = None
    process: Optional[str] = None


class LogsResponse(BaseModel):
    items: list[LogEntry]


@router.get("/logs", response_model=LogsResponse)
async def list_recent_logs(
    level: Literal["WARNING", "ERROR"] = "WARNING",
    limit: int = Query(200, ge=1, le=1000),
    _: UserModel = Depends(get_developer),
) -> LogsResponse:
    """Recent warnings and errors from the API and background workers."""
    try:
        entries = await log_buffer.read_recent(level, limit)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Recent logs are unavailable right now."
        ) from exc
    return LogsResponse(
        items=[
            LogEntry(
                **{
                    **e,
                    "run_id": None if e.get("run_id") is None else str(e["run_id"]),
                }
            )
            for e in entries
        ]
    )


class DisabledFeature(BaseModel):
    key: str
    label: str
    message: Optional[str] = None


class PlatformStatusResponse(BaseModel):
    maintenance: bool
    message: Optional[str] = None
    disabled_features: list[DisabledFeature]


@platform_router.get("/status", response_model=PlatformStatusResponse)
async def platform_status() -> PlatformStatusResponse:
    """Public: is the platform (or a feature) in maintenance right now."""
    return PlatformStatusResponse(
        **maintenance.public_status(await maintenance.get_state())
    )
