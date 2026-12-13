import json
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from loguru import logger
from pydantic import BaseModel, Field, field_validator

from api.db import db_client
from api.db.models import UserModel
from api.services.auth.depends import get_admin_user, get_superuser
from api.services.auth.stack_auth import (
    StackAuthSessionError,
    StackAuthUserSearchError,
    stackauth,
)

router = APIRouter(prefix="/superuser", tags=["superuser"])


class ImpersonateRequest(BaseModel):
    """Request payload for superadmin impersonation.

    ``provider_user_id``, ``user_id``, or ``email`` may be supplied. If more
    than one is provided, ``provider_user_id`` takes precedence, followed by
    ``user_id`` and then ``email``.
    """

    provider_user_id: str | None = None
    user_id: int | None = None
    email: str | None = None


class ImpersonateResponse(BaseModel):
    refresh_token: str
    access_token: str


class SuperuserWorkflowRunResponse(BaseModel):
    id: int
    name: str
    workflow_id: int
    workflow_name: Optional[str]
    user_id: Optional[int]
    organization_id: Optional[int]
    organization_name: Optional[str]
    mode: str
    is_completed: bool
    recording_url: Optional[str]
    transcript_url: Optional[str]
    usage_info: Optional[dict]
    cost_info: Optional[dict]
    initial_context: Optional[dict]
    gathered_context: Optional[dict]
    created_at: datetime


class SuperuserWorkflowRunsListResponse(BaseModel):
    workflow_runs: List[SuperuserWorkflowRunResponse]
    total_count: int
    page: int
    limit: int
    total_pages: int


@router.post("/impersonate")
async def impersonate(
    request: ImpersonateRequest, user: UserModel = Depends(get_superuser)
) -> ImpersonateResponse:
    """Impersonate a user as a super-admin.
    Internally, Stack Auth requires the **provider user ID** (a UUID-ish string)
    to create an impersonation session.
    """

    provider_user_id = (
        request.provider_user_id.strip() if request.provider_user_id else None
    ) or None
    email = request.email.strip().lower() if request.email else None

    # ------------------------------------------------------------------
    # Fallback: resolve provider_user_id from internal ``user_id`` or email.
    # ------------------------------------------------------------------
    if provider_user_id is None:
        if request.user_id is not None:
            db_user = await db_client.get_user_by_id(request.user_id)

            if db_user is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"User with ID {request.user_id} not found.",
                )

            provider_user_id = db_user.provider_id
        elif email:
            db_user = await db_client.get_user_by_email(email)

            if db_user is not None:
                provider_user_id = db_user.provider_id
            else:
                try:
                    stack_users = await stackauth.find_users_by_email(email)
                except StackAuthUserSearchError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Failed to search Stack Auth users.",
                    ) from exc

                if len(stack_users) == 1 and isinstance(stack_users[0].get("id"), str):
                    provider_user_id = stack_users[0]["id"]
                elif len(stack_users) > 1:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Multiple Stack Auth users matched that email.",
                    )
                else:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"User with email {email} not found.",
                    )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "One of 'provider_user_id', 'user_id', or 'email' must be provided."
                ),
            )

    # Nobody impersonates a developer: it would hand a super admin the role
    # above their own.
    impersonated = await db_client.get_user_by_provider_id(provider_user_id)
    if impersonated is not None and getattr(impersonated, "is_developer", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Developer accounts cannot be impersonated.",
        )

    # ------------------------------------------------------------------
    # Call Stack Auth to create the impersonation session
    # ------------------------------------------------------------------
    try:
        session = await stackauth.impersonate(provider_user_id)
    except StackAuthSessionError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to create Stack Auth impersonation session.",
        ) from exc

    if (
        not isinstance(session, dict)
        or "refresh_token" not in session
        or "access_token" not in session
    ):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to create Stack Auth impersonation session.",
        )

    return ImpersonateResponse(
        refresh_token=session["refresh_token"],
        access_token=session["access_token"],
    )


@router.get("/workflow-runs")
async def get_workflow_runs(
    page: int = Query(1, ge=1, description="Page number (starts from 1)"),
    limit: int = Query(50, ge=1, le=100, description="Number of items per page"),
    filters: Optional[str] = Query(None, description="JSON-encoded filter criteria"),
    sort_by: Optional[str] = Query(
        None, description="Field to sort by (e.g., 'duration', 'created_at')"
    ),
    sort_order: Optional[str] = Query(
        "desc", description="Sort order ('asc' or 'desc')"
    ),
    user: UserModel = Depends(get_admin_user),
) -> SuperuserWorkflowRunsListResponse:
    """
    Get paginated list of workflow runs with organization information.
    Superusers see all runs; partner admins see runs within their organization.

    Filters should be provided as a JSON-encoded array of filter criteria.
    Example: [{"field": "id", "type": "number", "value": {"value": 680}}]
    """
    offset = (page - 1) * limit

    # Parse filters if provided
    filter_criteria = None
    if filters:
        try:
            filter_criteria = json.loads(filters)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid filter format")

    # Validate sort_order
    if sort_order not in ("asc", "desc"):
        sort_order = "desc"

    org_id_filter = user.selected_organization_id if not user.is_superuser else None

    workflow_runs, total_count = await db_client.get_workflow_runs_for_superadmin(
        limit=limit,
        offset=offset,
        filters=filter_criteria,
        sort_by=sort_by,
        sort_order=sort_order,
        organization_id=org_id_filter,
    )

    total_pages = (total_count + limit - 1) // limit  # Ceiling division

    return SuperuserWorkflowRunsListResponse(
        workflow_runs=[SuperuserWorkflowRunResponse(**run) for run in workflow_runs],
        total_count=total_count,
        page=page,
        limit=limit,
        total_pages=total_pages,
    )


# ---------------------------------------------------------------------------
# Partner & User Management Schemas
# ---------------------------------------------------------------------------

class CreatePartnerRequest(BaseModel):
    name: str
    email: str
    password: Optional[str] = None
    admin_first_name: Optional[str] = None
    admin_last_name: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    admin_name: Optional[str] = None


class UpdatePartnerRequest(BaseModel):
    name: Optional[str] = None
    admin_first_name: Optional[str] = None
    admin_last_name: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    admin_name: Optional[str] = None
    admin_email: Optional[str] = None


class PartnerResponse(BaseModel):
    id: int
    provider_id: str
    name: str
    admin_email: Optional[str] = None
    admin_name: Optional[str] = None
    admin_first_name: Optional[str] = None
    admin_last_name: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    is_superuser: bool = False
    is_active: bool = True
    created_at: datetime
    user_count: int
    # The partner admin's own user id (for actions on that user, e.g. password).
    admin_user_id: Optional[int] = None


class PartnerDetailResponse(BaseModel):
    partner: PartnerResponse
    clients: List["UserDetailResponse"]


class CreateUserRequest(BaseModel):
    email: str
    password: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    name: Optional[str] = None
    partner_organization_id: Optional[int] = None  # Mandatory for superadmin, auto-derived for partner_admin


class UserDetailResponse(BaseModel):
    id: int
    email: Optional[str]
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    name: Optional[str] = None
    provider_id: str
    role: str
    organization_id: Optional[int]
    organization_name: Optional[str]
    is_superuser: bool
    is_active: bool = True
    created_at: datetime


class SetActiveRequest(BaseModel):
    is_active: bool


async def _build_partner_response(org) -> PartnerResponse:
    from api.enums import UserRole
    users = await db_client.get_organization_users(org.id)

    partner_admin = None
    if org.created_by_user_id:
        partner_admin = await db_client.get_user_by_id(org.created_by_user_id)

    if not partner_admin:
        for u in users:
            if getattr(u, "role", None) == UserRole.PARTNER_ADMIN.value:
                partner_admin = u
                break

    if not partner_admin:
        for u in users:
            if getattr(u, "is_superuser", False) or getattr(u, "role", None) == UserRole.SUPERADMIN.value:
                partner_admin = u
                break

    if not partner_admin and users:
        partner_admin = users[0]

    if not partner_admin:
        partner_admin = await db_client.get_first_superuser()

    admin_email = partner_admin.email if partner_admin else None
    admin_name = getattr(partner_admin, "full_name", None) or getattr(partner_admin, "name", None) if partner_admin else None
    first_name = getattr(partner_admin, "first_name", None) if partner_admin else None
    last_name = getattr(partner_admin, "last_name", None) if partner_admin else None
    is_superuser = (partner_admin.is_superuser if partner_admin else False) or (org.id == 1)

    # Priority for clean display name
    if admin_name and admin_name.strip():
        display_name = admin_name.strip()
    elif admin_email:
        display_name = admin_email.split("@")[0].replace(".", " ").title()
    elif org.provider_id.startswith("partner_"):
        display_name = f"Partner Org #{org.id}"
    else:
        display_name = f"Partner #{org.id}"

    # Only count client / normal users (linked client orgs + legacy members)
    client_users = await db_client.get_partner_clients(org.id)

    return PartnerResponse(
        id=org.id,
        provider_id=org.provider_id,
        name=display_name,
        admin_email=admin_email,
        admin_name=admin_name,
        admin_first_name=first_name,
        admin_last_name=last_name,
        first_name=first_name,
        last_name=last_name,
        is_superuser=is_superuser,
        is_active=getattr(org, "is_active", True) is not False,
        created_at=org.created_at,
        user_count=len(client_users),
        admin_user_id=partner_admin.id if partner_admin else None,
    )


@router.post("/partners", response_model=PartnerResponse)
async def create_partner(
    request: CreatePartnerRequest,
    user: UserModel = Depends(get_superuser),
) -> PartnerResponse:
    """Create a new Partner Organization and its initial Partner Admin user."""
    from api.enums import OrganizationType, UserRole
    from api.services.email import send_welcome_credentials_email
    from api.services.organization_bootstrap import ensure_organization_bootstrapped
    from api.utils.auth import generate_temporary_password, hash_password

    # Check if user email already exists
    existing = await db_client.get_user_by_email(request.email)
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")

    raw_password = request.password
    must_change_password = False
    if not raw_password:
        raw_password = generate_temporary_password()
        must_change_password = True

    # Hash password and create partner admin user
    hashed = hash_password(raw_password)
    admin_first_name = request.admin_first_name or request.first_name
    admin_last_name = request.admin_last_name or request.last_name
    admin_user = await db_client.create_user_with_email(
        email=request.email,
        password_hash=hashed,
        first_name=admin_first_name,
        last_name=admin_last_name,
        name=request.admin_name or request.name or (f"{admin_first_name or ''} {admin_last_name or ''}".strip() or None),
        role=UserRole.PARTNER_ADMIN.value,
        must_change_password=must_change_password,
    )

    # Create partner organization
    org_provider_id = f"partner_{admin_user.provider_id}"
    organization, _ = await db_client.get_or_create_organization_by_provider_id(
        org_provider_id=org_provider_id,
        user_id=admin_user.id,
        org_type=OrganizationType.PARTNER.value,
    )

    # Update organization attributes
    await db_client.set_organization_partner_attributes(organization.id, admin_user.id)

    # Link user to organization
    await db_client.add_user_to_organization(admin_user.id, organization.id)
    await db_client.update_user_selected_organization(admin_user.id, organization.id)

    # Bootstrap default settings & API keys
    await ensure_organization_bootstrapped(
        organization.id,
        created_by=admin_user.provider_id,
    )

    if must_change_password:
        await send_welcome_credentials_email(
            to_email=request.email,
            temporary_password=raw_password,
            recipient_name=admin_user.full_name or admin_user.name,
            role_label="Partner Administrator",
        )

    return await _build_partner_response(organization)


@router.get("/partners", response_model=List[PartnerResponse])
async def list_partners(
    user: UserModel = Depends(get_admin_user),
) -> List[PartnerResponse]:
    """List Partner Organizations with user count."""
    from api.enums import OrganizationType, UserRole
    orgs = await db_client.get_all_organizations()
    result = []
    for org in orgs:
        if org.org_type != OrganizationType.PARTNER.value:
            continue
        if not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value:
            if org.id != user.selected_organization_id and org.created_by_user_id != user.id:
                continue
        res = await _build_partner_response(org)
        result.append(res)
    return result


@router.get("/partners/{partner_id}", response_model=PartnerDetailResponse)
async def get_partner_detail(
    partner_id: int,
    user: UserModel = Depends(get_admin_user),
) -> PartnerDetailResponse:
    """Get details of a specific Partner Organization and list all its client users."""
    from api.enums import UserRole

    org = await db_client.get_organization_by_id(partner_id)
    if not org:
        raise HTTPException(status_code=404, detail="Partner Organization not found")

    if not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value:
        if org.id != user.selected_organization_id and org.created_by_user_id != user.id:
            raise HTTPException(status_code=403, detail="Access denied to other partner organizations")

    partner_res = await _build_partner_response(org)

    # Clients: users of orgs linked to this partner (plus legacy members)
    clients = []
    for u, client_org in await db_client.get_partner_clients(org.id):
        clients.append(
            UserDetailResponse(
                id=u.id,
                email=u.email,
                first_name=getattr(u, "first_name", None),
                last_name=getattr(u, "last_name", None),
                name=getattr(u, "full_name", None) or getattr(u, "name", None),
                provider_id=u.provider_id,
                role=getattr(u, "role", None) or UserRole.NORMAL_USER.value,
                organization_id=client_org.id,
                organization_name=client_org.provider_id,
                is_superuser=u.is_superuser or False,
                is_active=getattr(u, "is_active", True) is not False,
                created_at=u.created_at,
            )
        )

    return PartnerDetailResponse(partner=partner_res, clients=clients)


class AdminAgentSummary(BaseModel):
    id: int
    name: str
    status: str
    organization_id: Optional[int] = None
    partner_label: Optional[str] = None
    owner_user_id: Optional[int] = None
    owner_email: Optional[str] = None
    created_at: Optional[datetime] = None
    total_runs: int = 0
    last_run_at: Optional[datetime] = None


class AdminAgentListResponse(BaseModel):
    total: int
    agents: List[AdminAgentSummary]


@router.get("/agents", response_model=AdminAgentListResponse)
async def list_all_agents(
    q: Optional[str] = Query(None, max_length=100, description="Agent name, id, owner or partner"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: UserModel = Depends(get_superuser),
) -> AdminAgentListResponse:
    """Every agent on the platform (super admin only). Open one at /workflow/{id} to edit it."""
    data = await db_client.list_agents_for_superadmin(search=q, limit=limit, offset=offset)
    return AdminAgentListResponse(
        total=data["total"],
        agents=[AdminAgentSummary(**a) for a in data["agents"]],
    )


class PartnerStats(BaseModel):
    agents_total: int = 0
    agents_active: int = 0
    calls_total: int = 0
    calls_completed: int = 0
    calls_7d: int = 0
    calls_30d: int = 0
    campaigns_total: int = 0
    campaigns_running: int = 0
    phone_numbers_total: int = 0
    telephony_configs_total: int = 0
    total_duration_seconds: int = 0
    tokens_used: float = 0
    amount_used_usd: float = 0
    last_activity_at: Optional[datetime] = None


class PartnerAgentSummary(BaseModel):
    id: int
    name: str
    status: str
    owner_user_id: Optional[int] = None
    owner_email: Optional[str] = None
    created_at: Optional[datetime] = None
    total_runs: int = 0
    completed_runs: int = 0
    last_run_at: Optional[datetime] = None


class PartnerRunSummary(BaseModel):
    id: int
    name: str
    workflow_id: int
    workflow_name: Optional[str] = None
    mode: str
    state: str
    is_completed: bool
    created_at: Optional[datetime] = None


class PartnerCampaignSummary(BaseModel):
    id: int
    name: str
    state: str
    agent_name: Optional[str] = None
    total_rows: Optional[int] = None
    processed_rows: int = 0
    failed_rows: int = 0


class PartnerPhoneNumberSummary(BaseModel):
    id: int
    address: str
    label: Optional[str] = None
    provider: Optional[str] = None
    is_active: bool = True
    inbound_agent_name: Optional[str] = None


class PartnerClientUsage(BaseModel):
    user_id: int
    agents: int = 0
    runs: int = 0


class PartnerOverviewResponse(BaseModel):
    stats: PartnerStats
    agents: List[PartnerAgentSummary]
    recent_runs: List[PartnerRunSummary]
    campaigns: List[PartnerCampaignSummary]
    phone_numbers: List[PartnerPhoneNumberSummary]
    client_usage: List[PartnerClientUsage]


@router.get("/partners/{partner_id}/overview", response_model=PartnerOverviewResponse)
async def get_partner_overview(
    partner_id: int,
    user: UserModel = Depends(get_admin_user),
) -> PartnerOverviewResponse:
    """Everything a partner organization owns: agents, calls, campaigns, numbers, usage."""
    from api.enums import UserRole

    org = await db_client.get_organization_by_id(partner_id)
    if not org:
        raise HTTPException(status_code=404, detail="Partner Organization not found")

    # Same access rule as the partner detail endpoint.
    if not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value:
        if org.id != user.selected_organization_id and org.created_by_user_id != user.id:
            raise HTTPException(status_code=403, detail="Access denied to other partner organizations")

    data = await db_client.get_organization_overview(org.id)
    return PartnerOverviewResponse(
        stats=PartnerStats(**data["stats"]),
        agents=[PartnerAgentSummary(**a) for a in data["agents"]],
        recent_runs=[PartnerRunSummary(**r) for r in data["recent_runs"]],
        campaigns=[PartnerCampaignSummary(**c) for c in data["campaigns"]],
        phone_numbers=[PartnerPhoneNumberSummary(**n) for n in data["phone_numbers"]],
        client_usage=[
            PartnerClientUsage(user_id=uid, **counts)
            for uid, counts in data["per_user"].items()
        ],
    )


@router.put("/partners/{partner_id}", response_model=PartnerResponse)
async def update_partner(
    partner_id: int,
    request: UpdatePartnerRequest,
    user: UserModel = Depends(get_admin_user),
    http_request: Request = None,
) -> PartnerResponse:
    """Update a Partner Organization and/or its Partner Admin details."""
    from api.enums import UserRole
    org = await db_client.get_organization_by_id(partner_id)
    if not org:
        raise HTTPException(status_code=404, detail="Partner Organization not found")

    if not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value:
        if org.id != user.selected_organization_id and org.created_by_user_id != user.id:
            raise HTTPException(status_code=403, detail="Access denied to update other partner organizations")

    # Find partner admin user
    partner_admin = None
    if org.created_by_user_id:
        partner_admin = await db_client.get_user_by_id(org.created_by_user_id)

    if (
        partner_admin
        and getattr(partner_admin, "is_developer", False)
        and partner_admin.id != user.id
    ):
        # Changing a developer's email is a takeover path (reset link).
        partner_admin = None

    if (
        partner_admin
        and request.admin_email
        and request.admin_email.strip().lower() != (partner_admin.email or "").lower()
    ):
        _require_developer_for_super_admin_target(partner_admin, user, "email")

    if partner_admin and (request.admin_email or request.admin_name or request.first_name or request.last_name or request.admin_first_name or request.admin_last_name):
        values = {}
        if request.admin_email:
            values["email"] = request.admin_email.strip()
        first = request.admin_first_name or request.first_name
        if first is not None:
            values["first_name"] = first.strip()
        last = request.admin_last_name or request.last_name
        if last is not None:
            values["last_name"] = last.strip()
        if request.admin_name:
            values["name"] = request.admin_name.strip()

        first_val = values.get("first_name", partner_admin.first_name)
        last_val = values.get("last_name", partner_admin.last_name)
        parts = [p for p in [first_val, last_val] if p and p.strip()]
        if parts and "name" not in values:
            values["name"] = " ".join(parts).strip()

        email_changed = (
            "email" in values and values["email"].lower() != (partner_admin.email or "").lower()
        )
        await db_client.update_user_fields(
            partner_admin.id,
            audit=_audit(
                user,
                "user.email_changed",
                http_request,
                before={"email": partner_admin.email},
                after={"email": values["email"]},
            )
            if email_changed
            else None,
            **values,
        )
        if email_changed:
            from api.services.auth.user_sessions import revoke_everything

            await revoke_everything(partner_admin.id)

    return await _build_partner_response(org)


@router.put("/partners/{partner_id}/status", response_model=PartnerResponse)
async def set_partner_status(
    partner_id: int,
    request: SetActiveRequest,
    user: UserModel = Depends(get_superuser),
):
    """Disable or re-enable a Partner Organization (blocks all its users)."""
    org = await db_client.get_organization_by_id(partner_id)
    if not org:
        raise HTTPException(status_code=404, detail="Partner Organization not found")

    current = await _build_partner_response(org)
    if current.is_superuser or org.id == 1:
        raise HTTPException(
            status_code=403,
            detail="Superuser partner organization cannot be disabled",
        )
    if not request.is_active and user.selected_organization_id == partner_id:
        raise HTTPException(
            status_code=400,
            detail="You cannot disable the organization you are currently signed in to",
        )

    await db_client.set_organization_active(partner_id, request.is_active)
    org = await db_client.get_organization_by_id(partner_id)
    return await _build_partner_response(org)


@router.delete("/partners/{partner_id}")
async def delete_partner(
    partner_id: int,
    user: UserModel = Depends(get_superuser),
):
    """Delete a Partner Organization."""
    org = await db_client.get_organization_by_id(partner_id)
    if not org:
        raise HTTPException(status_code=404, detail="Partner Organization not found")

    partner_res = await _build_partner_response(org)
    if partner_res.is_superuser or org.id == 1:
        raise HTTPException(
            status_code=403,
            detail="Superuser partner organization cannot be deleted"
        )

    if user.selected_organization_id == partner_id:
        raise HTTPException(
            status_code=400,
            detail="You cannot delete the organization you are currently signed in to",
        )

    if await db_client.count_partner_client_orgs(partner_id):
        raise _conflict(
            "partner_has_clients",
            "Partner still has clients; move or remove them first.",
        )

    try:
        await db_client.delete_organization_account(partner_id, reassign_to=user.id)
    except Exception as exc:
        logger.exception(f"Failed to delete partner organization {partner_id}: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Could not delete this partner. Nothing was changed.",
        )

    return {"success": True, "message": f"Partner #{partner_id} deleted successfully"}


@router.put("/users/{user_id}/status")
async def set_user_status(
    user_id: int,
    request: SetActiveRequest,
    current_user: UserModel = Depends(get_admin_user),
):
    """Disable or re-enable a user account. Data is kept."""
    # Partner admins can only reach users in their own organization.
    target = await _get_manageable_user(user_id, current_user)
    _refuse_partner_client_takeover(current_user)
    if target.is_superuser:
        raise HTTPException(
            status_code=403, detail="Superuser accounts cannot be disabled"
        )
    if target.id == current_user.id:
        raise HTTPException(
            status_code=400, detail="You cannot disable your own account"
        )
    from api.enums import UserRole

    if (
        not current_user.is_superuser
        and target.role == UserRole.PARTNER_ADMIN.value
    ):
        raise HTTPException(
            status_code=403,
            detail="Only a super admin can disable a partner admin",
        )

    await db_client.set_user_active(user_id, request.is_active)
    return {
        "success": True,
        "is_active": request.is_active,
        "message": f"User #{user_id} {'enabled' if request.is_active else 'disabled'}",
    }


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    current_user: UserModel = Depends(get_superuser),
):
    """Permanently delete a user account. Super admin only.

    Partner admins can disable users (PUT /users/{id}/status) but not delete them.
    Superuser accounts cannot be deleted.
    """
    target_user = await db_client.get_user_by_id(user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    if target_user.is_superuser:
        raise HTTPException(
            status_code=403,
            detail="Superuser accounts cannot be deleted"
        )

    if target_user.id == current_user.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    try:
        await db_client.delete_user_account(user_id, reassign_to=current_user.id)
    except Exception as exc:
        logger.exception(f"Failed to delete user {user_id}: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Could not delete this user. Nothing was changed.",
        )

    return {"success": True, "message": f"User #{user_id} deleted successfully"}


class AdminSetPasswordRequest(BaseModel):
    # Leave empty to have a secure temporary password generated.
    password: Optional[str] = None

    @field_validator("password")
    @classmethod
    def password_rules(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return None
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes")
        return v


class AdminSetPasswordResponse(BaseModel):
    success: bool
    email_sent: bool
    message: str
    # Only returned when the email could not be sent, so the admin can pass it on.
    temporary_password: Optional[str] = None


def _require_developer_for_super_admin_target(target, current_user, what: str) -> None:
    """Only a developer may reset the password or change the email of a super admin."""
    if getattr(target, "is_superuser", False) and not getattr(
        current_user, "is_developer", False
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Only a developer can change a super admin's {what}",
        )


def _audit(
    actor: UserModel, action: str, http_request: Optional[Request], before=None, after=None
) -> dict:
    """admin_audit_log columns for a user-account change (never any secret)."""
    if getattr(actor, "is_developer", False):
        role = "developer"
    elif getattr(actor, "is_superuser", False):
        role = "super_admin"
    else:
        role = getattr(actor, "role", None)
    client = http_request.client if http_request is not None else None
    headers = http_request.headers if http_request is not None else {}
    return {
        "actor_user_id": actor.id,
        "actor_role": role,
        "action": action,
        "before": before,
        "after": after,
        "ip": client.host if client else None,
        "user_agent": headers.get("user-agent"),
        "request_id": headers.get("x-request-id"),
    }


@router.post("/users/{user_id}/password", response_model=AdminSetPasswordResponse)
async def admin_set_user_password(
    user_id: int,
    request: AdminSetPasswordRequest,
    current_user: UserModel = Depends(get_superuser),
    http_request: Request = None,
) -> AdminSetPasswordResponse:
    """Set a new password for any other user and email it to them (super admin only).

    The user must choose their own password at the next sign-in.
    """
    from api.services.email import send_admin_password_change_email
    from api.utils.auth import generate_temporary_password, hash_password

    target = await db_client.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    _require_developer_for_super_admin_target(target, current_user, "password")
    if target.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Use Profile & Security to change your own password",
        )
    if getattr(target, "is_developer", False):
        # Setting a developer's password would be a way to become one.
        raise HTTPException(
            status_code=403, detail="A developer's password cannot be set here"
        )
    if not target.email:
        raise HTTPException(
            status_code=400,
            detail="This user has no email address, so the new password cannot be sent to them",
        )

    password = request.password or generate_temporary_password()
    await db_client.set_user_password(
        target.id,
        hash_password(password),
        must_change_password=True,
        audit=_audit(
            current_user, "user.password_reset", http_request, after={"reset": True}
        ),
    )
    from api.services.auth.user_sessions import revoke_everything

    await revoke_everything(target.id)

    sent = await send_admin_password_change_email(
        to_email=target.email,
        new_password=password,
        recipient_name=getattr(target, "full_name", None),
    )
    logger.info(
        f"Super admin {current_user.id} changed the password of user {target.id} "
        f"(email {'sent' if sent else 'NOT sent'})"
    )
    if sent:
        return AdminSetPasswordResponse(
            success=True,
            email_sent=True,
            message=f"Password changed. The new password was emailed to {target.email}.",
        )
    return AdminSetPasswordResponse(
        success=True,
        email_sent=False,
        message="Password changed, but the email could not be sent. Share the password below with the user.",
        temporary_password=password,
    )


class UpdateUserRequest(BaseModel):
    email: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None


class UserWorkflowSummary(BaseModel):
    id: int
    name: str
    status: str
    created_at: Optional[datetime] = None
    total_runs: int = 0


class UserRunSummary(BaseModel):
    id: int
    name: str
    workflow_id: int
    workflow_name: Optional[str] = None
    mode: str
    state: str
    is_completed: bool
    created_at: Optional[datetime] = None


class UserCalendarConnection(BaseModel):
    provider: str
    account_email: Optional[str] = None
    calendar_name: Optional[str] = None
    status: str


class UserHistoryResponse(BaseModel):
    user: UserDetailResponse
    total_workflows: int
    total_runs: int
    workflows: List[UserWorkflowSummary]
    runs: List[UserRunSummary]
    completed_runs: int = 0
    last_run_at: Optional[datetime] = None
    campaigns_total: int = 0
    appointments_total: int = 0
    calendar_connections: List[UserCalendarConnection] = []


def _refuse_partner_client_takeover(current_user: UserModel) -> None:
    """Partners never manage a client's login, status or billing (partner-design D4)."""
    from api.enums import UserRole

    if not current_user.is_superuser and current_user.role == UserRole.PARTNER_ADMIN.value:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "partner_cannot_manage_client_account",
                "message": "Only a super admin can change a client's email or status.",
            },
        )


async def _get_manageable_user(user_id: int, current_user: UserModel):
    """Fetch a client user, enforcing partner-admin org scoping."""
    from api.enums import UserRole

    target = await db_client.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not current_user.is_superuser and current_user.role == UserRole.PARTNER_ADMIN.value:
        # The partner's own legacy org, or a client org linked to this partner.
        if not await db_client.is_partner_client_user(
            current_user.selected_organization_id, target.id
        ):
            raise HTTPException(
                status_code=403,
                detail="Partner admins can only access users in their own organization",
            )
    return target


async def _build_user_detail(u) -> UserDetailResponse:
    from api.enums import UserRole

    org_name = None
    if u.selected_organization_id:
        org = await db_client.get_organization_by_id(u.selected_organization_id)
        if org:
            org_name = org.provider_id
    return UserDetailResponse(
        id=u.id,
        email=u.email,
        first_name=getattr(u, "first_name", None),
        last_name=getattr(u, "last_name", None),
        name=getattr(u, "full_name", None) or getattr(u, "name", None),
        provider_id=u.provider_id,
        role=getattr(u, "role", None) or UserRole.NORMAL_USER.value,
        organization_id=u.selected_organization_id,
        organization_name=org_name,
        is_superuser=u.is_superuser or False,
        is_active=getattr(u, "is_active", True) is not False,
        created_at=u.created_at,
    )


@router.get("/users/{user_id}/history", response_model=UserHistoryResponse)
async def get_user_history(
    user_id: int,
    current_user: UserModel = Depends(get_admin_user),
) -> UserHistoryResponse:
    """Full profile and activity history (workflows and runs) of a user."""
    target = await _get_manageable_user(user_id, current_user)
    history = await db_client.get_user_activity_history(user_id)
    return UserHistoryResponse(
        user=await _build_user_detail(target),
        total_workflows=len(history["workflows"]),
        total_runs=history["total_runs"],
        workflows=[UserWorkflowSummary(**w) for w in history["workflows"]],
        runs=[UserRunSummary(**r) for r in history["runs"]],
        completed_runs=history["completed_runs"],
        last_run_at=history["last_run_at"],
        campaigns_total=history["campaigns_total"],
        appointments_total=history["appointments_total"],
        calendar_connections=[
            UserCalendarConnection(**c) for c in history["calendar_connections"]
        ],
    )


@router.put("/users/{user_id}", response_model=UserDetailResponse)
async def update_user(
    user_id: int,
    request: UpdateUserRequest,
    current_user: UserModel = Depends(get_admin_user),
    http_request: Request = None,
) -> UserDetailResponse:
    """Update a client user's email and name."""
    target = await _get_manageable_user(user_id, current_user)
    if target.is_superuser:
        if request.email:
            _require_developer_for_super_admin_target(target, current_user, "email")
        if not getattr(current_user, "is_developer", False) or getattr(
            target, "is_developer", False
        ):
            raise HTTPException(status_code=403, detail="Superuser accounts cannot be edited here")

    if request.email:
        _refuse_partner_client_takeover(current_user)
        existing = await db_client.get_user_by_email(request.email)
        if existing and existing.id != user_id:
            raise HTTPException(status_code=409, detail="Email already registered")

    email_changed = bool(
        request.email and request.email.strip().lower() != (target.email or "").lower()
    )
    updated = await db_client.update_user_profile(
        user_id,
        email=request.email or None,
        first_name=request.first_name,
        last_name=request.last_name,
        audit=_audit(
            current_user,
            "user.email_changed",
            http_request,
            before={"email": target.email},
            after={"email": request.email.strip().lower()} if email_changed else None,
        )
        if email_changed
        else None,
    )
    if email_changed:
        from api.services.auth.user_sessions import revoke_everything

        await revoke_everything(user_id)
    return await _build_user_detail(updated)


class PartnerChangeRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v


def _conflict(code: str, message: str) -> HTTPException:
    # Same {"code", "message"} detail shape as routes/public_embed_chat.py.
    return HTTPException(status_code=409, detail={"code": code, "message": message})


async def _change_partner_status(
    user_id: int,
    body: PartnerChangeRequest,
    http_request: Request,
    actor: UserModel,
    *,
    to_partner: bool,
) -> UserDetailResponse:
    from api.db.organization_client import PartnerStatusConflict

    if not await db_client.get_user_by_id(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    try:
        updated = await db_client.set_user_partner_status(
            user_id,
            to_partner=to_partner,
            actor_user_id=actor.id,
            actor_role=actor.role,
            reason=body.reason,
            ip=http_request.client.host if http_request.client else None,
            user_agent=http_request.headers.get("user-agent"),
            request_id=http_request.headers.get("x-request-id"),
        )
    except PartnerStatusConflict as exc:
        raise _conflict(exc.code, exc.message) from exc
    return await _build_user_detail(updated)


@router.post("/users/{user_id}/promote-to-partner", response_model=UserDetailResponse)
async def promote_to_partner(
    user_id: int,
    body: PartnerChangeRequest,
    http_request: Request,
    current_user: UserModel = Depends(get_superuser),
) -> UserDetailResponse:
    """Promote a client who owns their own customer org to partner admin."""
    return await _change_partner_status(
        user_id, body, http_request, current_user, to_partner=True
    )


@router.post("/users/{user_id}/demote-to-client", response_model=UserDetailResponse)
async def demote_to_client(
    user_id: int,
    body: PartnerChangeRequest,
    http_request: Request,
    current_user: UserModel = Depends(get_superuser),
) -> UserDetailResponse:
    """Demote a partner admin with no clients back to a client."""
    return await _change_partner_status(
        user_id, body, http_request, current_user, to_partner=False
    )


@router.post("/users", response_model=UserDetailResponse)
async def create_normal_user_by_superadmin(
    request: CreateUserRequest,
    user: UserModel = Depends(get_admin_user),
) -> UserDetailResponse:
    """Create a Normal User (Client) attached to a Partner Organization."""
    from api.enums import UserRole
    from api.services.accounts import PartnerClientError, create_partner_client_account
    from api.services.email import send_welcome_credentials_email
    from api.utils.auth import generate_temporary_password, hash_password

    partner_org_id = request.partner_organization_id
    if not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value:
        if not partner_org_id or partner_org_id != user.selected_organization_id:
            partner_org_id = user.selected_organization_id

    # Validate mandatory partner_organization_id
    if not partner_org_id:
        raise HTTPException(
            status_code=400,
            detail="partner_organization_id is mandatory when creating a client user",
        )

    raw_password = request.password
    must_change_password = False
    # A partner never picks a client's password (takeover risk).
    if not raw_password or (not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value):
        raw_password = generate_temporary_password()
        must_change_password = True

    if await db_client.get_user_by_email(request.email):
        raise HTTPException(status_code=409, detail="Email already registered")

    try:
        normal_user, target_org, _ = await create_partner_client_account(
            partner_org_id=partner_org_id,
            email=request.email,
            password_hash=hash_password(raw_password),
            first_name=request.first_name,
            last_name=request.last_name,
            name=request.name,
            must_change_password=must_change_password,
        )
    except PartnerClientError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc

    if must_change_password:
        await send_welcome_credentials_email(
            to_email=request.email,
            temporary_password=raw_password,
            recipient_name=normal_user.full_name or normal_user.name,
            role_label="Client",
        )

    return UserDetailResponse(
        id=normal_user.id,
        email=normal_user.email,
        first_name=normal_user.first_name,
        last_name=normal_user.last_name,
        name=normal_user.full_name,
        provider_id=normal_user.provider_id,
        role=normal_user.role or UserRole.NORMAL_USER.value,
        organization_id=target_org.id,
        organization_name=target_org.provider_id,
        is_superuser=normal_user.is_superuser or False,
        is_active=getattr(normal_user, "is_active", True) is not False,
        created_at=normal_user.created_at,
    )


@router.get("/users", response_model=List[UserDetailResponse])
async def list_all_users(
    user: UserModel = Depends(get_admin_user),
) -> List[UserDetailResponse]:
    """List normal users (clients) exclusively.
    Superadmins see all clients across partners. Partner admins see clients attached to their org.
    """
    from api.enums import UserRole

    all_users = await db_client.get_all_users()
    client_org_ids = None
    if not user.is_superuser and user.role == UserRole.PARTNER_ADMIN.value:
        client_org_ids = {
            o.id for _, o in await db_client.get_partner_clients(user.selected_organization_id)
        }
    result = []
    for u in all_users:
        # Strictly filter out superadmins and partner admins (Clients tab is ONLY for normal_user clients)
        if u.is_superuser or (u.role and u.role != UserRole.NORMAL_USER.value):
            continue

        # If requesting user is a Partner Admin, filter to clients in their org
        if client_org_ids is not None and u.selected_organization_id not in client_org_ids:
            continue

        org_name = None
        if u.selected_organization_id:
            org = await db_client.get_organization_by_id(u.selected_organization_id)
            if org:
                org_name = org.provider_id

        result.append(
            UserDetailResponse(
                id=u.id,
                email=u.email,
                first_name=getattr(u, "first_name", None),
                last_name=getattr(u, "last_name", None),
                name=getattr(u, "full_name", None) or getattr(u, "name", None),
                provider_id=u.provider_id,
                role=getattr(u, "role", None) or UserRole.NORMAL_USER.value,
                organization_id=u.selected_organization_id,
                organization_name=org_name,
                is_superuser=u.is_superuser or False,
                is_active=getattr(u, "is_active", True) is not False,
                created_at=u.created_at,
            )
        )
    return result


