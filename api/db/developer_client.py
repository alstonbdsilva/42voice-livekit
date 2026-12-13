"""DB access for the platform developer role (migration v42_022).

Every change here writes its ``admin_audit_log`` row in the same transaction
as the change itself, so there is no developer action without an audit row.
"""

import ipaddress
from typing import Any, Optional

from sqlalchemy import func, or_
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from api.db.base_client import BaseDBClient
from api.db.models import AdminAuditLogModel, PlatformConfigModel, UserModel
from api.enums import UserRole

DEVELOPER_ROLE = "developer"
# Audit actor_role for changes made from the server shell (no signed-in actor).
CLI_ROLE = "cli"


class PlatformRoleConflict(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _snapshot(u: UserModel) -> dict:
    return {
        "is_superuser": bool(u.is_superuser),
        "is_developer": bool(u.is_developer),
        "is_active": u.is_active is not False,
        "role": u.role,
    }


def _clean_ip(ip: Optional[str]) -> Optional[str]:
    try:
        return str(ipaddress.ip_address(ip)) if ip else None
    except ValueError:
        return None


class DeveloperClient(BaseDBClient):
    async def change_platform_role(
        self,
        user_id: int,
        *,
        change: str,  # "superuser" | "developer" | "active"
        value: bool,
        actor_user_id: Optional[int],  # None = server shell (CLI)
        reason: str,
        ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> UserModel:
        """Grant/revoke super admin or developer, or disable/enable a super
        admin, in ONE transaction with its audit row.

        The actor, the target and every developer row are locked (in id order)
        before any rule is checked, so two concurrent requests cannot both
        remove "the other" last developer, and a developer who was demoted a
        moment ago cannot finish a request that was already in flight.
        Raises PlatformRoleConflict when a rule fails.
        """
        if change not in ("superuser", "developer", "active"):
            raise ValueError(change)

        async with self.async_session() as session:
            ids = [user_id] if actor_user_id is None else [user_id, actor_user_id]
            locked = (
                await session.execute(
                    select(UserModel)
                    .where(
                        or_(UserModel.id.in_(ids), UserModel.is_developer.is_(True))
                    )
                    .order_by(UserModel.id)
                    .with_for_update()
                )
            ).scalars().all()
            by_id = {u.id: u for u in locked}

            if actor_user_id is not None:
                actor = by_id.get(actor_user_id)
                if actor is None or not actor.is_developer:
                    raise PlatformRoleConflict(
                        "not_developer", "Developer privileges required."
                    )
            user = by_id.get(user_id)
            if user is None:
                raise PlatformRoleConflict("user_not_found", "User not found.")

            before = _snapshot(user)
            if change == "superuser":
                if value:
                    if user.is_superuser:
                        raise PlatformRoleConflict(
                            "already_superuser", "User is already a super admin."
                        )
                    user.is_superuser = True
                else:
                    if not user.is_superuser:
                        raise PlatformRoleConflict(
                            "not_superuser", "User is not a super admin."
                        )
                    if user.is_developer:
                        raise PlatformRoleConflict(
                            "user_is_developer",
                            "This user is a developer; remove the developer role first.",
                        )
                    user.is_superuser = False
                    # The legacy role string also grants admin views
                    # (dashboard scope, organization routes): drop it too.
                    if user.role == UserRole.SUPERADMIN.value:
                        user.role = UserRole.NORMAL_USER.value
            elif change == "developer":
                if value:
                    if user.is_developer:
                        raise PlatformRoleConflict(
                            "already_developer", "User is already a developer."
                        )
                    if user.is_active is False:
                        raise PlatformRoleConflict(
                            "user_disabled", "A disabled account cannot be a developer."
                        )
                    user.is_developer = True
                    user.is_superuser = True
                else:
                    if not user.is_developer:
                        raise PlatformRoleConflict(
                            "not_developer_target", "User is not a developer."
                        )
                    developers = [u for u in locked if u.is_developer]
                    if len(developers) <= 1:
                        raise PlatformRoleConflict(
                            "last_developer",
                            "This is the last developer; add another developer first.",
                        )
                    user.is_developer = False
            else:  # active
                if user.is_developer:
                    raise PlatformRoleConflict(
                        "user_is_developer", "A developer account cannot be disabled."
                    )
                if not user.is_superuser:
                    raise PlatformRoleConflict(
                        "not_superuser",
                        "Only super admin accounts are managed here.",
                    )
                if (user.is_active is not False) == value:
                    raise PlatformRoleConflict(
                        "no_change",
                        f"Account is already {'enabled' if value else 'disabled'}.",
                    )
                user.is_active = value

            verb = (
                ("enable" if value else "disable")
                if change == "active"
                else ("grant" if value else "revoke")
            )
            session.add(
                AdminAuditLogModel(
                    actor_user_id=actor_user_id if actor_user_id is not None else user.id,
                    actor_role=DEVELOPER_ROLE if actor_user_id is not None else CLI_ROLE,
                    action=f"developer.{change}.{verb}",
                    target_type="user",
                    target_id=user.id,
                    organization_id=user.selected_organization_id,
                    before=before,
                    after=_snapshot(user),
                    reason=reason,
                    ip=_clean_ip(ip),
                    user_agent=user_agent,
                    request_id=request_id,
                )
            )
            await session.commit()
            await session.refresh(user)
            return user

    async def get_user_by_provider_id(self, provider_id: str) -> Optional[UserModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(UserModel).where(UserModel.provider_id == provider_id)
                )
            ).scalar_one_or_none()

    async def list_platform_users(self, q: Optional[str] = None) -> list[UserModel]:
        """Without ``q``: every super admin and developer. With ``q``: any user
        whose email or name matches (first 25)."""
        async with self.async_session() as session:
            stmt = select(UserModel)
            if q:
                like = f"%{q.strip().lower()}%"
                stmt = stmt.where(
                    or_(
                        func.lower(UserModel.email).like(like),
                        func.lower(UserModel.name).like(like),
                    )
                ).limit(25)
            else:
                stmt = stmt.where(
                    or_(
                        UserModel.is_superuser.is_(True),
                        UserModel.is_developer.is_(True),
                    )
                )
            stmt = stmt.order_by(
                UserModel.is_developer.desc(), UserModel.is_superuser.desc(), UserModel.id
            )
            return list((await session.execute(stmt)).scalars().all())

    async def get_maintenance_config(self, key: str) -> Optional[dict]:
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(PlatformConfigModel).where(PlatformConfigModel.key == key)
                )
            ).scalar_one_or_none()
            return row.value if row and row.value else None

    async def set_maintenance_config(
        self,
        key: str,
        value: dict,
        *,
        actor_user_id: int,
        reason: Optional[str] = None,
        ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> dict:
        """Store the maintenance / feature switches and audit the change."""
        async with self.async_session() as session:
            actor = (
                await session.execute(
                    select(UserModel).where(UserModel.id == actor_user_id).with_for_update()
                )
            ).scalar_one_or_none()
            if actor is None or not actor.is_developer:
                raise PlatformRoleConflict(
                    "not_developer", "Developer privileges required."
                )
            row = (
                await session.execute(
                    select(PlatformConfigModel)
                    .where(PlatformConfigModel.key == key)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            before = dict(row.value) if row and row.value else None
            if row:
                row.value = value
            else:
                session.add(PlatformConfigModel(key=key, value=value))
            session.add(
                AdminAuditLogModel(
                    actor_user_id=actor_user_id,
                    actor_role=DEVELOPER_ROLE,
                    action="developer.maintenance.update",
                    target_type="platform",
                    target_id=0,
                    before=before,
                    after=value,
                    reason=reason,
                    ip=_clean_ip(ip),
                    user_agent=user_agent,
                    request_id=request_id,
                )
            )
            await session.commit()
            return value

    async def list_admin_audit(
        self, *, limit: int = 50, offset: int = 0, action: Optional[str] = None
    ) -> tuple[list[dict[str, Any]], int]:
        """Newest first. ``action`` is a prefix, e.g. ``developer.``."""
        actor = aliased(UserModel)
        target = aliased(UserModel)
        async with self.async_session() as session:
            where = []
            if action:
                where.append(AdminAuditLogModel.action.startswith(action, autoescape=True))
            total = (
                await session.execute(
                    select(func.count()).select_from(AdminAuditLogModel).where(*where)
                )
            ).scalar() or 0
            rows = (
                await session.execute(
                    select(AdminAuditLogModel, actor.email, target.email)
                    .outerjoin(actor, actor.id == AdminAuditLogModel.actor_user_id)
                    .outerjoin(
                        target,
                        (AdminAuditLogModel.target_type == "user")
                        & (target.id == AdminAuditLogModel.target_id),
                    )
                    .where(*where)
                    .order_by(AdminAuditLogModel.occurred_at.desc(), AdminAuditLogModel.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            items = [
                {
                    "id": a.id,
                    "occurred_at": a.occurred_at,
                    "actor_user_id": a.actor_user_id,
                    "actor_email": actor_email,
                    "actor_role": a.actor_role,
                    "action": a.action,
                    "target_type": a.target_type,
                    "target_id": a.target_id,
                    "target_email": target_email,
                    "before": a.before,
                    "after": a.after,
                    "reason": a.reason,
                    "ip": str(a.ip) if a.ip is not None else None,
                }
                for a, actor_email, target_email in rows
            ]
            return items, total
