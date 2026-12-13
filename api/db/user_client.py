import uuid
from datetime import datetime, timezone

from loguru import logger
from pydantic import ValidationError
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.future import select

from api.db.base_client import BaseDBClient
from api.db.models import AdminAuditLogModel, UserConfigurationModel, UserModel
from api.db.outbox import add_outbox_event
from api.enums import UserConfigurationKey
from api.schemas.ai_model_configuration import EffectiveAIModelConfiguration


class DuplicateEmailError(Exception):
    """Another user already has this email (unique index on lower(email))."""


def _audit_row(user_id: int, organization_id, audit: dict) -> AdminAuditLogModel:
    """admin_audit_log row for a change to user ``user_id`` (same transaction)."""
    return AdminAuditLogModel(
        target_type="user",
        target_id=user_id,
        organization_id=organization_id,
        **audit,
    )


class UserClient(BaseDBClient):
    async def get_or_create_user_by_provider_id(
        self, provider_id: str
    ) -> tuple[UserModel, bool]:
        """Return (user, was_created) tuple."""
        async with self.async_session() as session:
            # First try to get existing user
            result = await session.execute(
                select(UserModel).where(UserModel.provider_id == provider_id)
            )
            user = result.scalars().first()

            if user is not None:
                return user, False

            # Use PostgreSQL's INSERT ... ON CONFLICT DO NOTHING
            # This is atomic and handles race conditions at the database level
            stmt = insert(UserModel.__table__).values(
                provider_id=provider_id,
                created_at=datetime.now(timezone.utc),
                selected_organization_id=None,  # Will be set later
                is_superuser=False,  # Default value
            )
            # ON CONFLICT DO NOTHING - if another request already inserted, this becomes a no-op
            stmt = stmt.on_conflict_do_nothing(index_elements=["provider_id"])

            result = await session.execute(stmt)
            await session.commit()
            was_created = result.rowcount > 0

            # Now fetch the user (either the one we just created or the one that existed)
            result = await session.execute(
                select(UserModel).where(UserModel.provider_id == provider_id)
            )
            user = result.scalars().first()

            if user is None:
                # This should never happen, but handle it just in case
                error_msg = (
                    f"Failed to create or fetch user with provider_id {provider_id}"
                )
                raise ValueError(error_msg)
        return user, was_created

    async def get_user_by_id(self, user_id: int) -> UserModel | None:
        """Fetch a user by their internal ID."""
        async with self.async_session() as session:
            result = await session.execute(
                select(UserModel).where(UserModel.id == user_id)
            )
            return result.scalars().first()

    async def _get_user_configuration_row(
        self, session, user_id: int, key: str
    ) -> UserConfigurationModel | None:
        result = await session.execute(
            select(UserConfigurationModel).where(
                UserConfigurationModel.user_id == user_id,
                UserConfigurationModel.key == key,
            )
        )
        return result.scalars().first()

    async def get_user_configuration_value(self, user_id: int, key: str) -> dict | None:
        """Get the JSON value stored for a user under `key`, or None."""
        async with self.async_session() as session:
            row = await self._get_user_configuration_row(session, user_id, key)
            return row.configuration if row else None

    async def upsert_user_configuration_value(
        self, user_id: int, key: str, value: dict
    ) -> dict:
        """Create or update the JSON value stored for a user under `key`."""
        async with self.async_session() as session:
            stmt = insert(UserConfigurationModel.__table__).values(
                user_id=user_id,
                key=key,
                configuration=value,
            )
            stmt = stmt.on_conflict_do_update(
                constraint="_user_configuration_key_uc",
                set_={"configuration": stmt.excluded.configuration},
            ).returning(UserConfigurationModel.configuration)
            try:
                result = await session.execute(stmt)
                await session.commit()
            except Exception as e:
                await session.rollback()
                raise e
            return result.scalar_one()

    async def get_user_configurations(
        self, user_id: int
    ) -> EffectiveAIModelConfiguration:
        async with self.async_session() as session:
            configuration_obj = await self._get_user_configuration_row(
                session, user_id, UserConfigurationKey.MODEL_CONFIGURATION.value
            )
            if not configuration_obj:
                return EffectiveAIModelConfiguration()

            try:
                return EffectiveAIModelConfiguration.model_validate(
                    {
                        **configuration_obj.configuration,
                        "last_validated_at": configuration_obj.last_validated_at,
                    }
                )
            except ValidationError as e:
                # If configuration contains an unsupported provider,
                # return a default configuration without failing
                logger.warning(
                    f"Failed to validate user configuration for user {user_id}: {e}. "
                    "Returning default configuration."
                )
                return EffectiveAIModelConfiguration()

    async def update_user_configuration(
        self, user_id: int, configuration: EffectiveAIModelConfiguration
    ) -> EffectiveAIModelConfiguration:
        value = await self.upsert_user_configuration_value(
            user_id,
            UserConfigurationKey.MODEL_CONFIGURATION.value,
            configuration.model_dump(),
        )
        return EffectiveAIModelConfiguration.model_validate(value)

    async def update_user_configuration_last_validated_at(self, user_id: int) -> None:
        async with self.async_session() as session:
            configuration_obj = await self._get_user_configuration_row(
                session, user_id, UserConfigurationKey.MODEL_CONFIGURATION.value
            )
            if not configuration_obj:
                raise ValueError(f"User configuration with ID {user_id} not found")
            configuration_obj.last_validated_at = datetime.now()
            try:
                await session.commit()
            except Exception as e:
                await session.rollback()
                raise e
            await session.refresh(configuration_obj)

    async def update_user_selected_organization(
        self, user_id: int, organization_id: int
    ) -> None:
        """Update the user's selected organization ID."""
        async with self.async_session() as session:
            from sqlalchemy import update

            # Use a direct UPDATE statement to avoid race conditions
            # This is atomic at the database level
            stmt = (
                update(UserModel)
                .where(UserModel.id == user_id)
                .values(selected_organization_id=organization_id)
            )

            result = await session.execute(stmt)

            if result.rowcount == 0:
                raise ValueError(f"User with ID {user_id} not found")

            await session.commit()

    async def update_user_email(self, user_id: int, email: str) -> None:
        """Update the user's email address."""
        async with self.async_session() as session:
            from sqlalchemy import update

            stmt = (
                update(UserModel)
                .where(UserModel.id == user_id)
                .values(email=email.lower())
            )
            await session.execute(stmt)
            await session.commit()

    async def update_user_profile(
        self,
        user_id: int,
        email: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        audit: dict | None = None,
    ) -> UserModel | None:
        """Update a user's email / first / last name and recompute display name.

        ``audit`` (admin_audit_log columns) is written in the same transaction.
        """
        async with self.async_session() as session:
            user = (
                await session.execute(select(UserModel).where(UserModel.id == user_id))
            ).scalars().first()
            if user is None:
                return None
            if email is not None:
                user.email = email.strip().lower()
            if first_name is not None:
                user.first_name = first_name.strip() or None
            if last_name is not None:
                user.last_name = last_name.strip() or None
            parts = [p for p in [user.first_name, user.last_name] if p and p.strip()]
            if parts:
                user.name = " ".join(parts)
            if audit:
                session.add(_audit_row(user.id, user.selected_organization_id, audit))
            try:
                await session.commit()
            except Exception as e:
                await session.rollback()
                raise e
            await session.refresh(user)
            return user

    async def update_user_fields(
        self, user_id: int, *, audit: dict | None = None, **values
    ) -> None:
        """Set the given UserModel columns in one transaction (no-op if empty).

        ``audit`` (admin_audit_log columns) is written in the same transaction.
        """
        if not values:
            return
        async with self.async_session() as session:
            await session.execute(
                update(UserModel).where(UserModel.id == user_id).values(**values)
            )
            if audit:
                org_id = (
                    await session.execute(
                        select(UserModel.selected_organization_id).where(
                            UserModel.id == user_id
                        )
                    )
                ).scalar()
                session.add(_audit_row(user_id, org_id, audit))
            await session.commit()

    async def get_first_superuser(self) -> UserModel | None:
        """Lowest-id user with is_superuser set."""
        async with self.async_session() as session:
            res = await session.execute(
                select(UserModel)
                .where(UserModel.is_superuser == True)  # noqa: E712
                .order_by(UserModel.id.asc())
                .limit(1)
            )
            return res.scalar_one_or_none()

    async def get_superadmin_selected_organization_id(self) -> int | None:
        """selected_organization_id of the first superuser/SUPERADMIN-role user."""
        from api.enums import UserRole

        async with self.async_session() as session:
            stmt = (
                select(UserModel.selected_organization_id)
                .where(
                    (UserModel.is_superuser == True)  # noqa: E712
                    | (UserModel.role == UserRole.SUPERADMIN.value)
                )
                .order_by(UserModel.id.asc())
                .limit(1)
            )
            return (await session.execute(stmt)).scalar_one_or_none()

    async def get_user_activity_history(self, user_id: int) -> dict:
        """Workflows owned by the user plus their runs, with aggregate totals."""
        from api.db.models import (
            AppointmentModel,
            CalendarConnectionModel,
            CampaignModel,
            WorkflowModel,
            WorkflowRunModel,
        )

        async with self.async_session() as session:
            workflows = (
                (
                    await session.execute(
                        select(WorkflowModel)
                        .where(WorkflowModel.user_id == user_id)
                        .order_by(WorkflowModel.created_at.desc())
                    )
                )
                .scalars()
                .all()
            )
            workflow_names = {w.id: w.name for w in workflows}
            run_counts = dict(
                (
                    await session.execute(
                        select(WorkflowRunModel.workflow_id, func.count(WorkflowRunModel.id))
                        .where(WorkflowRunModel.workflow_id.in_(workflow_names.keys()))
                        .group_by(WorkflowRunModel.workflow_id)
                    )
                ).all()
            ) if workflow_names else {}
            runs = (
                (
                    await session.execute(
                        select(WorkflowRunModel)
                        .where(WorkflowRunModel.workflow_id.in_(workflow_names.keys()))
                        .order_by(WorkflowRunModel.created_at.desc())
                        .limit(200)
                    )
                )
                .scalars()
                .all()
            ) if workflow_names else []

            completed_runs = 0
            last_run_at = None
            if workflow_names:
                completed_runs = int(
                    (
                        await session.execute(
                            select(func.count(WorkflowRunModel.id)).where(
                                WorkflowRunModel.workflow_id.in_(workflow_names.keys()),
                                WorkflowRunModel.is_completed.is_(True),
                            )
                        )
                    ).scalar_one()
                    or 0
                )
                last_run_at = (
                    await session.execute(
                        select(func.max(WorkflowRunModel.created_at)).where(
                            WorkflowRunModel.workflow_id.in_(workflow_names.keys())
                        )
                    )
                ).scalar_one()
            campaigns_total = int(
                (
                    await session.execute(
                        select(func.count(CampaignModel.id)).where(
                            CampaignModel.created_by == user_id
                        )
                    )
                ).scalar_one()
                or 0
            )
            appointments_total = int(
                (
                    await session.execute(
                        select(func.count(AppointmentModel.id)).where(
                            AppointmentModel.user_id == user_id
                        )
                    )
                ).scalar_one()
                or 0
            )
            connections = (
                (
                    await session.execute(
                        select(CalendarConnectionModel)
                        .where(CalendarConnectionModel.user_id == user_id)
                        .order_by(CalendarConnectionModel.provider)
                    )
                )
                .scalars()
                .all()
            )

            return {
                "completed_runs": completed_runs,
                "last_run_at": last_run_at,
                "campaigns_total": campaigns_total,
                "appointments_total": appointments_total,
                # Never includes tokens: only who is connected and whether it works.
                "calendar_connections": [
                    {
                        "provider": c.provider,
                        "account_email": c.account_email,
                        "calendar_name": c.calendar_name,
                        "status": c.status,
                    }
                    for c in connections
                ],
                "workflows": [
                    {
                        "id": w.id,
                        "name": w.name,
                        "status": str(w.status),
                        "created_at": w.created_at,
                        "total_runs": run_counts.get(w.id, 0),
                    }
                    for w in workflows
                ],
                "runs": [
                    {
                        "id": r.id,
                        "name": r.name,
                        "workflow_id": r.workflow_id,
                        "workflow_name": workflow_names.get(r.workflow_id),
                        "mode": r.mode,
                        "state": str(r.state),
                        "is_completed": bool(r.is_completed),
                        "created_at": r.created_at,
                    }
                    for r in runs
                ],
                "total_runs": sum(run_counts.values()),
            }

    async def set_user_active(self, user_id: int, is_active: bool) -> None:
        """Enable or disable a user account."""
        async with self.async_session() as session:
            await session.execute(
                update(UserModel)
                .where(UserModel.id == user_id)
                .values(is_active=is_active)
            )
            await session.commit()

    async def set_user_password(
        self,
        user_id: int,
        password_hash: str,
        must_change_password: bool = False,
        audit: dict | None = None,
    ) -> None:
        """Replace a user's password hash.

        By default the forced-change flag is cleared (the user chose this
        password). An admin-set password passes ``must_change_password=True``
        so the user picks their own at the next sign-in.
        """
        async with self.async_session() as session:
            await session.execute(
                update(UserModel)
                .where(UserModel.id == user_id)
                .values(
                    password_hash=password_hash,
                    must_change_password=must_change_password,
                )
            )
            if audit:
                org_id = (
                    await session.execute(
                        select(UserModel.selected_organization_id).where(
                            UserModel.id == user_id
                        )
                    )
                ).scalar()
                session.add(_audit_row(user_id, org_id, audit))
            await session.commit()

    async def get_user_by_email(self, email: str) -> UserModel | None:
        """Fetch a user by their email address (case-insensitive).

        Email addresses are case-insensitive in practice, so a user who
        signed up as "User@example.com" must still be found when they later
        log in as "user@example.com". Compare on lower(email) so lookups are
        robust to capitalization differences across sign-in flows.
        """
        normalized_email = email.lower()
        async with self.async_session() as session:
            result = await session.execute(
                select(UserModel).where(func.lower(UserModel.email) == normalized_email)
            )
            return result.scalars().first()

    async def create_user_with_email(
        self,
        email: str,
        password_hash: str | None,
        first_name: str | None = None,
        last_name: str | None = None,
        name: str | None = None,
        role: str = "normal_user",
        must_change_password: bool = False,
        email_verified_at: datetime | None = None,
        emit_signed_up: bool = False,
    ) -> UserModel:
        """Create a new user with email and password hash (None = no password).

        `emit_signed_up` writes a user.signed_up outbox row in the same commit
        (public self-signup only)."""
        computed_name = name
        if not computed_name:
            parts = [p for p in [first_name, last_name] if p and p.strip()]
            if parts:
                computed_name = " ".join(parts).strip()

        async with self.async_session() as session:
            user = UserModel(
                provider_id=f"oss_{int(datetime.now(timezone.utc).timestamp())}_{uuid.uuid4()}",
                email=email.lower(),
                password_hash=password_hash,
                first_name=first_name.strip() if first_name else None,
                last_name=last_name.strip() if last_name else None,
                name=computed_name.strip() if computed_name else None,
                role=role,
                must_change_password=must_change_password,
                email_verified_at=email_verified_at,
            )
            session.add(user)
            try:
                if emit_signed_up:
                    await session.flush()  # assigns user.id
                    await add_outbox_event(
                        session,
                        event_type="user.signed_up",
                        aggregate_type="user",
                        aggregate_id=user.id,
                        source="api/auth",
                        data={
                            "user_id": user.id,
                            "provider_id": user.provider_id,
                            "role": role,
                        },
                    )
                await session.commit()
            except IntegrityError as e:
                raise DuplicateEmailError(email) from e
            await session.refresh(user)
            return user

