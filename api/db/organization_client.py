import ipaddress
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import exists, func, or_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.future import select

from api.db.base_client import BaseDBClient
from api.db.models import (
    AdminAuditLogModel,
    APIKeyModel,
    OrganizationModel,
    TrialGrantModel,
    UserModel,
    organization_users_association,
)
from api.enums import OrganizationType, UserRole
from api.utils.api_key import generate_api_key


class PartnerStatusConflict(Exception):
    """A promote/demote precondition failed; the route maps it to HTTP 409."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class OrganizationClient(BaseDBClient):
    async def get_organization_by_id(
        self, organization_id: int
    ) -> Optional[OrganizationModel]:
        """Get an organization by its ID."""
        async with self.async_session() as session:
            result = await session.execute(
                select(OrganizationModel).where(OrganizationModel.id == organization_id)
            )
            return result.scalars().first()

    async def set_organization_active(
        self, organization_id: int, is_active: bool
    ) -> None:
        """Enable or disable a partner organization (and so all its users)."""
        async with self.async_session() as session:
            await session.execute(
                update(OrganizationModel)
                .where(OrganizationModel.id == organization_id)
                .values(is_active=is_active)
            )
            await session.commit()

    async def set_organization_partner_attributes(
        self, organization_id: int, created_by_user_id: int
    ) -> None:
        """Mark an organization as a PARTNER created by the given user."""
        async with self.async_session() as session:
            await session.execute(
                update(OrganizationModel)
                .where(OrganizationModel.id == organization_id)
                .values(
                    org_type=OrganizationType.PARTNER.value,
                    created_by_user_id=created_by_user_id,
                )
            )
            await session.commit()

    async def get_organization_users(self, organization_id: int) -> list[UserModel]:
        """Get all users linked to an organization (many-to-many)."""
        async with self.async_session() as session:
            result = await session.execute(
                select(UserModel)
                .join(
                    organization_users_association,
                    organization_users_association.c.user_id == UserModel.id,
                )
                .where(
                    organization_users_association.c.organization_id == organization_id
                )
                .order_by(UserModel.id)
            )
            return list(result.scalars().all())

    async def get_partner_clients(
        self, partner_org_id: int
    ) -> list[tuple[UserModel, OrganizationModel]]:
        """Client users of a partner with their org: users of orgs linked by
        partner_org_id, plus legacy clients still inside the partner org itself."""
        async with self.async_session() as session:
            rows = await session.execute(
                select(UserModel, OrganizationModel)
                .join(
                    OrganizationModel,
                    OrganizationModel.id == UserModel.selected_organization_id,
                )
                .where(
                    or_(
                        OrganizationModel.partner_org_id == partner_org_id,
                        OrganizationModel.id == partner_org_id,
                    ),
                    UserModel.role == UserRole.NORMAL_USER.value,
                    UserModel.is_superuser.is_not(True),
                )
                .order_by(UserModel.id)
            )
            return [(u, o) for u, o in rows.all()]

    async def is_partner_client_user(self, partner_org_id: int, user_id: int) -> bool:
        """True if the user's selected org is the partner's own (legacy layout)
        or a client org linked to this partner."""
        async with self.async_session() as session:
            row = await session.execute(
                select(OrganizationModel.id)
                .join(
                    UserModel,
                    UserModel.selected_organization_id == OrganizationModel.id,
                )
                .where(
                    UserModel.id == user_id,
                    or_(
                        OrganizationModel.partner_org_id == partner_org_id,
                        OrganizationModel.id == partner_org_id,
                    ),
                )
            )
            return row.first() is not None

    async def count_partner_client_orgs(self, partner_org_id: int) -> int:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(func.count())
                    .select_from(OrganizationModel)
                    .where(OrganizationModel.partner_org_id == partner_org_id)
                )
            ).scalar() or 0

    async def count_partner_trials_since(
        self, partner_org_id: int, since: datetime
    ) -> int:
        """Trials granted to this partner's client orgs since `since` (D2 cap)."""
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(func.count())
                    .select_from(TrialGrantModel)
                    .join(
                        OrganizationModel,
                        OrganizationModel.id == TrialGrantModel.organization_id,
                    )
                    .where(
                        OrganizationModel.partner_org_id == partner_org_id,
                        TrialGrantModel.granted_at >= since,
                    )
                )
            ).scalar() or 0

    async def get_or_create_organization_by_provider_id(
        self,
        org_provider_id: str,
        user_id: int,
        org_type: str = OrganizationType.CUSTOMER.value,
        partner_org_id: Optional[int] = None,
    ) -> tuple[OrganizationModel, bool]:
        """Get an existing organization by provider_id or create a new one.

        Returns:
            A tuple of (organization, was_created) where was_created is True if the organization
            was created in this call, False if it already existed.
        """
        async with self.async_session() as session:
            # First try to get existing organization
            result = await session.execute(
                select(OrganizationModel).where(
                    OrganizationModel.provider_id == org_provider_id
                )
            )
            organization = result.scalars().first()

            if organization is None:
                # Use PostgreSQL's INSERT ... ON CONFLICT DO NOTHING
                # This is atomic and handles race conditions at the database level

                stmt = insert(OrganizationModel.__table__).values(
                    provider_id=org_provider_id,
                    created_at=datetime.now(timezone.utc),
                    org_type=org_type,
                    partner_org_id=partner_org_id,
                    # The creating user owns a customer org (billing admin, billing emails);
                    # a partner org's admin is set by promotion instead.
                    created_by_user_id=(
                        user_id if org_type == OrganizationType.CUSTOMER.value else None
                    ),
                    partner_linked_at=(
                        datetime.now(timezone.utc) if partner_org_id else None
                    ),
                )
                # ON CONFLICT DO NOTHING - if another request already inserted, this becomes a no-op
                stmt = stmt.on_conflict_do_nothing(index_elements=["provider_id"])

                result = await session.execute(stmt)
                await session.commit()

                # Check if we actually inserted (rowcount > 0) or if there was a conflict (rowcount == 0)
                was_created = result.rowcount > 0

                # Now fetch the organization (either the one we just created or the one that existed)
                result = await session.execute(
                    select(OrganizationModel).where(
                        OrganizationModel.provider_id == org_provider_id
                    )
                )
                organization = result.scalars().first()

                if organization is None:
                    # This should never happen, but handle it just in case
                    error_msg = f"Failed to create or fetch organization with provider_id {org_provider_id}"
                    raise ValueError(error_msg)

                # Only create API key if we actually created the organization
                if was_created:
                    # Create a default API key for the new organization
                    _, key_hash, key_prefix = generate_api_key()

                    api_key = APIKeyModel(
                        organization_id=organization.id,
                        name="Default API Key",
                        key_hash=key_hash,
                        key_prefix=key_prefix,
                        is_active=True,
                        created_by=user_id,
                    )
                    session.add(api_key)
                    await session.commit()

                await session.refresh(organization)
                return organization, was_created
            return organization, False

    async def is_user_member_of_organization(
        self, user_id: int, organization_id: int
    ) -> bool:
        """Return True if the user belongs to the given organization."""
        async with self.async_session() as session:
            result = await session.execute(
                select(
                    exists().where(
                        (organization_users_association.c.user_id == user_id)
                        & (
                            organization_users_association.c.organization_id
                            == organization_id
                        )
                    )
                )
            )
            return bool(result.scalar())

    async def add_user_to_organization(
        self, user_id: int, organization_id: int
    ) -> None:
        """Ensure that a user is linked to an organization (many-to-many).

        The association is created only if it does not already exist.
        Uses INSERT ... ON CONFLICT DO NOTHING to handle race conditions.
        """
        async with self.async_session() as session:
            # Use PostgreSQL's INSERT ... ON CONFLICT DO NOTHING
            # This handles race conditions at the database level

            stmt = insert(organization_users_association).values(
                user_id=user_id, organization_id=organization_id
            )
            # ON CONFLICT DO NOTHING - if another request already inserted, this becomes a no-op
            # The primary key constraint on (user_id, organization_id) will trigger the conflict
            stmt = stmt.on_conflict_do_nothing()

            await session.execute(stmt)
            await session.commit()

    async def get_all_organizations(self) -> list[OrganizationModel]:
        """Fetch all organizations ordered by ID."""
        async with self.async_session() as session:
            result = await session.execute(
                select(OrganizationModel).order_by(OrganizationModel.id.desc())
            )
            return list(result.scalars().all())

    async def get_all_users(self) -> list[UserModel]:
        """Fetch all users ordered by ID."""
        async with self.async_session() as session:
            result = await session.execute(
                select(UserModel).order_by(UserModel.id.desc())
            )
            return list(result.scalars().all())

    async def set_user_partner_status(
        self,
        user_id: int,
        *,
        to_partner: bool,
        actor_user_id: int,
        actor_role: Optional[str],
        reason: str,
        ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> UserModel:
        """Promote a client to partner admin (or demote back) in ONE transaction.

        Preconditions are checked after the row locks are taken, so concurrent
        requests cannot double-promote or double-audit. Raises
        PartnerStatusConflict when a precondition fails.
        """
        try:
            ip = str(ipaddress.ip_address(ip)) if ip else None
        except ValueError:
            ip = None

        assoc = organization_users_association

        async def _count_members(session, org_id: int, exclude_user_id=None) -> int:
            q = select(func.count()).select_from(assoc).where(
                assoc.c.organization_id == org_id
            )
            if exclude_user_id is not None:
                q = q.where(assoc.c.user_id != exclude_user_id)
            return (await session.execute(q)).scalar() or 0

        def _snapshot(u: UserModel, o: OrganizationModel) -> dict:
            return {
                "role": u.role,
                "org_type": o.org_type,
                "created_by_user_id": o.created_by_user_id,
            }

        async with self.async_session() as session:
            user = (
                await session.execute(
                    select(UserModel).where(UserModel.id == user_id).with_for_update()
                )
            ).scalars().first()
            if user is None:
                raise PartnerStatusConflict("user_not_found", "User not found.")
            org = None
            if user.selected_organization_id is not None:
                org = (
                    await session.execute(
                        select(OrganizationModel)
                        .where(OrganizationModel.id == user.selected_organization_id)
                        .with_for_update()
                    )
                ).scalars().first()

            if to_partner:
                if user.is_superuser or user.role == UserRole.SUPERADMIN.value:
                    raise PartnerStatusConflict(
                        "user_is_superuser", "Superusers cannot be promoted."
                    )
                if user.role == UserRole.PARTNER_ADMIN.value:
                    raise PartnerStatusConflict(
                        "already_partner", "User is already a partner admin."
                    )
                if user.role != UserRole.NORMAL_USER.value:
                    raise PartnerStatusConflict(
                        "not_a_client", "Only a client can be promoted."
                    )
                if org is None:
                    raise PartnerStatusConflict(
                        "no_selected_org", "User has no selected organization."
                    )
                if org.partner_org_id is not None:
                    raise PartnerStatusConflict(
                        "client_of_partner",
                        "This client belongs to a partner; unlink it first.",
                    )
                own_org_count = (
                    await session.execute(
                        select(func.count())
                        .select_from(assoc)
                        .where(assoc.c.user_id == user.id)
                    )
                ).scalar() or 0
                if (
                    org.org_type != OrganizationType.CUSTOMER.value
                    or own_org_count != 1
                    or await _count_members(session, org.id, user.id) != 0
                ):
                    raise PartnerStatusConflict(
                        "client_not_in_own_org",
                        "Only a client who is the sole member of their own customer organization can be promoted.",
                    )
                before = _snapshot(user, org)
                user.role = UserRole.PARTNER_ADMIN.value
                org.org_type = OrganizationType.PARTNER.value
                org.created_by_user_id = user.id
                after = _snapshot(user, org)
            else:
                if user.role != UserRole.PARTNER_ADMIN.value:
                    raise PartnerStatusConflict(
                        "not_partner", "User is not a partner admin."
                    )
                if org is None:
                    raise PartnerStatusConflict(
                        "no_selected_org", "User has no selected organization."
                    )
                if (
                    org.org_type != OrganizationType.PARTNER.value
                    or org.created_by_user_id != user.id
                ):
                    raise PartnerStatusConflict(
                        "partner_org_mismatch",
                        "Selected organization is not a partner organization created by this user.",
                    )
                created_ids = list(
                    (
                        await session.execute(
                            select(OrganizationModel.id).where(
                                OrganizationModel.created_by_user_id == user.id
                            )
                        )
                    ).scalars()
                )
                # Clients are members of the partner's org (or of any org this
                # user created); the partner's own membership does not count.
                client_count = await _count_members(session, org.id, user.id)
                for other_id in created_ids:
                    if other_id != org.id:
                        client_count += await _count_members(session, other_id)
                client_count += (
                    await session.execute(
                        select(func.count())
                        .select_from(OrganizationModel)
                        .where(OrganizationModel.partner_org_id == org.id)
                    )
                ).scalar() or 0
                if client_count:
                    raise PartnerStatusConflict(
                        "partner_has_clients",
                        "Partner still has clients; move or remove them first.",
                    )
                before = _snapshot(user, org)
                user.role = UserRole.NORMAL_USER.value
                org.org_type = OrganizationType.CUSTOMER.value
                await session.execute(
                    update(OrganizationModel)
                    .where(OrganizationModel.id.in_(created_ids))
                    .values(created_by_user_id=None)
                )
                org.created_by_user_id = None
                after = _snapshot(user, org)
                after["released_org_ids"] = created_ids

            session.add(
                AdminAuditLogModel(
                    actor_user_id=actor_user_id,
                    actor_role=actor_role,
                    action=(
                        "user.promoted_to_partner"
                        if to_partner
                        else "user.demoted_to_client"
                    ),
                    target_type="user",
                    target_id=user.id,
                    organization_id=org.id,
                    before=before,
                    after=after,
                    reason=reason,
                    ip=ip,
                    user_agent=user_agent,
                    request_id=request_id,
                )
            )
            await session.commit()
            await session.refresh(user)
            return user
