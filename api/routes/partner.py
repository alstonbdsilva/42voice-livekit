from typing import List, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from api.db import db_client
from api.db.models import UserModel
from api.enums import UserRole
from api.services.auth.depends import get_user
from api.services.email import send_welcome_credentials_email
from api.utils.auth import generate_temporary_password, hash_password

router = APIRouter(prefix="/partner", tags=["partner"])


class CreatePartnerUserRequest(BaseModel):
    email: str
    password: Optional[str] = None
    name: Optional[str] = None


class PartnerUserResponse(BaseModel):
    id: int
    email: Optional[str]
    provider_id: str
    role: str
    organization_id: int
    created_at: datetime


@router.post("/users", response_model=PartnerUserResponse)
async def create_user_by_partner(
    request: CreatePartnerUserRequest,
    current_user: UserModel = Depends(get_user),
) -> PartnerUserResponse:
    """Partner Flow: Create a Normal User automatically linked to the logged-in Partner's Organization."""
    if not current_user.selected_organization_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No organization associated with current partner user.",
        )

    # Check if email is registered
    existing = await db_client.get_user_by_email(request.email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    raw_password = request.password
    must_change_password = False
    if not raw_password:
        raw_password = generate_temporary_password()
        must_change_password = True

    # Create normal user
    hashed = hash_password(raw_password)
    new_user = await db_client.create_user_with_email(
        email=request.email,
        password_hash=hashed,
        name=request.name,
        role=UserRole.NORMAL_USER.value,
        must_change_password=must_change_password,
    )

    # Link user to logged-in partner's organization
    org_id = current_user.selected_organization_id
    await db_client.add_user_to_organization(new_user.id, org_id)
    await db_client.update_user_selected_organization(new_user.id, org_id)

    if must_change_password:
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
    current_user: UserModel = Depends(get_user),
) -> List[PartnerUserResponse]:
    """List all users belonging to the logged-in Partner's Organization."""
    if not current_user.selected_organization_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No organization associated with current partner user.",
        )

    org_id = current_user.selected_organization_id
    users = await db_client.get_organization_users(org_id)

    return [
        PartnerUserResponse(
            id=u.id,
            email=u.email,
            provider_id=u.provider_id,
            role=getattr(u, "role", None) or UserRole.NORMAL_USER.value,
            organization_id=org_id,
            created_at=u.created_at,
        )
        for u in users
    ]
