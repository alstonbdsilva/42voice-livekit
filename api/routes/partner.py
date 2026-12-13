from typing import List, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from api.db import db_client
from api.enums import UserRole
from api.routes.partner_commission import PartnerAdmin, get_partner_admin
from api.services.accounts import PartnerClientError, create_partner_client_account
from api.services.email import send_welcome_credentials_email
from api.utils.auth import generate_temporary_password, hash_password

router = APIRouter(prefix="/partner", tags=["partner"])


class CreatePartnerUserRequest(BaseModel):
    email: str
    name: Optional[str] = None


class PartnerUserResponse(BaseModel):
    id: int
    email: Optional[str]
    provider_id: str
    role: str
    organization_id: int
    created_at: datetime


async def get_partner_admin_session(
    request: Request, ctx: PartnerAdmin = Depends(get_partner_admin)
) -> PartnerAdmin:
    """Partner admin signed in with a session; API keys are refused (client-account management)."""
    if request.headers.get("X-API-Key"):
        raise HTTPException(
            status_code=403,
            detail={"code": "partner_admin_required", "message": "Partner admin access required."},
        )
    return ctx


@router.post("/users", response_model=PartnerUserResponse)
async def create_user_by_partner(
    request: CreatePartnerUserRequest,
    ctx: PartnerAdmin = Depends(get_partner_admin_session),
) -> PartnerUserResponse:
    """Partner Flow: Create a Normal User automatically linked to the logged-in Partner's Organization."""
    # Check if email is registered
    existing = await db_client.get_user_by_email(request.email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    # Partners never choose a client's password (takeover risk): always a temp password emailed to the client.
    raw_password = generate_temporary_password()

    # The client gets its own customer org linked to this partner (not a seat in it).
    try:
        new_user, client_org, _ = await create_partner_client_account(
            partner_org_id=ctx.partner_org_id,
            email=request.email,
            password_hash=hash_password(raw_password),
            name=request.name,
            must_change_password=True,
        )
    except PartnerClientError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc
    org_id = client_org.id

    await send_welcome_credentials_email(
        to_email=request.email,
        temporary_password=raw_password,
        recipient_name=new_user.full_name or new_user.name,
        role_label="Client",
    )

    return PartnerUserResponse(
        id=new_user.id,
        email=new_user.email,
        provider_id=new_user.provider_id,
        role=new_user.role or UserRole.NORMAL_USER.value,
        organization_id=org_id,
        created_at=new_user.created_at,
    )


@router.get("/users", response_model=List[PartnerUserResponse])
async def list_partner_users(
    ctx: PartnerAdmin = Depends(get_partner_admin_session),
) -> List[PartnerUserResponse]:
    """List the logged-in Partner's client users (each in their own org)."""
    clients = await db_client.get_partner_clients(ctx.partner_org_id)
    return [
        PartnerUserResponse(
            id=u.id,
            email=u.email,
            provider_id=u.provider_id,
            role=getattr(u, "role", None) or UserRole.NORMAL_USER.value,
            organization_id=o.id,
            created_at=u.created_at,
        )
        for u, o in clients
    ]
