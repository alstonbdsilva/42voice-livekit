"""Read-only queries that feed the role dashboards.

Every method takes an explicit scope (``organization_id`` / ``user_id``). With
neither set the query is platform-wide, which only the route layer may request
(super admins). Heavy JSON fields are extracted in SQL so large blobs are never
loaded.
"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, or_
from sqlalchemy.future import select

from api.db.base_client import BaseDBClient
from api.db.models import (
    OrganizationModel,
    PlanModel,
    SubscriptionModel,
    UserModel,
    WorkflowModel,
    WorkflowRunModel,
)
from api.enums import OrganizationType, UserRole

MAX_DASHBOARD_RUN_ROWS = 50000


class DashboardClient(BaseDBClient):
    async def get_dashboard_run_rows(
        self,
        since: datetime,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
        limit: int = MAX_DASHBOARD_RUN_ROWS,
    ) -> list[dict[str, Any]]:
        """Light run rows (newest first) for the scope, from ``since`` on."""
        phone = func.coalesce(
            WorkflowRunModel.gathered_context["customer_phone_number"].as_string(),
            WorkflowRunModel.initial_context["phone_number"].as_string(),
        )
        query = (
            select(
                WorkflowRunModel.id,
                WorkflowRunModel.name,
                WorkflowRunModel.workflow_id,
                WorkflowRunModel.created_at,
                WorkflowRunModel.call_type,
                WorkflowRunModel.mode,
                WorkflowRunModel.state,
                WorkflowRunModel.is_completed,
                WorkflowRunModel.usage_info["call_duration_seconds"]
                .as_float()
                .label("duration"),
                WorkflowRunModel.cost_info["charge_usd"].as_float().label("charge_usd"),
                WorkflowRunModel.gathered_context["mapped_call_disposition"]
                .as_string()
                .label("disposition"),
                phone.label("phone_number"),
                WorkflowModel.user_id.label("owner_user_id"),
                WorkflowModel.organization_id.label("owner_org_id"),
            )
            .join(WorkflowModel, WorkflowRunModel.workflow_id == WorkflowModel.id)
            .where(WorkflowRunModel.created_at >= since)
        )
        if organization_id is not None:
            query = query.where(WorkflowModel.organization_id == organization_id)
        if user_id is not None:
            query = query.where(WorkflowModel.user_id == user_id)

        async with self.async_session() as session:
            result = await session.execute(
                query.order_by(WorkflowRunModel.created_at.desc()).limit(limit)
            )
            return [
                {
                    "id": r.id,
                    "name": r.name,
                    "workflow_id": r.workflow_id,
                    "created_at": r.created_at,
                    "call_type": getattr(r.call_type, "value", r.call_type),
                    "mode": r.mode,
                    "state": getattr(r.state, "value", r.state),
                    "is_completed": bool(r.is_completed),
                    "duration": r.duration,
                    "charge_usd": r.charge_usd,
                    "disposition": r.disposition,
                    "phone_number": r.phone_number,
                    "owner_user_id": r.owner_user_id,
                    "owner_org_id": r.owner_org_id,
                }
                for r in result.all()
            ]

    async def get_dashboard_workflows(
        self,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        query = select(
            WorkflowModel.id,
            WorkflowModel.name,
            WorkflowModel.status,
            WorkflowModel.user_id,
            WorkflowModel.organization_id,
        )
        if organization_id is not None:
            query = query.where(WorkflowModel.organization_id == organization_id)
        if user_id is not None:
            query = query.where(WorkflowModel.user_id == user_id)
        async with self.async_session() as session:
            result = await session.execute(query)
            return [
                {
                    "id": r.id,
                    "name": r.name,
                    "status": str(getattr(r.status, "value", r.status)),
                    "user_id": r.user_id,
                    "organization_id": r.organization_id,
                }
                for r in result.all()
            ]

    async def get_dashboard_clients(
        self, organization_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        """Client (normal_user) accounts, optionally limited to one partner org."""
        query = select(
            UserModel.id,
            UserModel.email,
            UserModel.first_name,
            UserModel.last_name,
            UserModel.name,
            UserModel.selected_organization_id,
            UserModel.created_at,
        ).where(
            UserModel.is_superuser.is_not(True),
            UserModel.role == UserRole.NORMAL_USER.value,
        )
        if organization_id is not None:
            # Linked client orgs, plus legacy clients still inside the partner org.
            query = query.join(
                OrganizationModel,
                OrganizationModel.id == UserModel.selected_organization_id,
            ).where(
                or_(
                    OrganizationModel.partner_org_id == organization_id,
                    OrganizationModel.id == organization_id,
                )
            )
        async with self.async_session() as session:
            result = await session.execute(query.order_by(UserModel.created_at.desc()))
            clients = []
            for r in result.all():
                parts = [p for p in (r.first_name, r.last_name) if p and p.strip()]
                clients.append(
                    {
                        "id": r.id,
                        "email": r.email,
                        "name": " ".join(parts) or r.name or (r.email or "").split("@")[0],
                        "organization_id": r.selected_organization_id,
                        "created_at": r.created_at,
                    }
                )
            return clients

    async def get_dashboard_partners(self) -> list[dict[str, Any]]:
        """Partner organizations with their admin's display name / email."""
        query = (
            select(
                OrganizationModel.id,
                OrganizationModel.provider_id,
                OrganizationModel.created_at,
                UserModel.email,
                UserModel.first_name,
                UserModel.last_name,
                UserModel.name,
            )
            .outerjoin(UserModel, OrganizationModel.created_by_user_id == UserModel.id)
            .where(OrganizationModel.org_type == OrganizationType.PARTNER.value)
            .order_by(OrganizationModel.created_at.desc())
        )
        async with self.async_session() as session:
            result = await session.execute(query)
            partners = []
            for r in result.all():
                parts = [p for p in (r.first_name, r.last_name) if p and p.strip()]
                display = " ".join(parts) or r.name or r.email or r.provider_id
                partners.append(
                    {
                        "id": r.id,
                        "name": display,
                        "email": r.email,
                        "created_at": r.created_at,
                    }
                )
            return partners

    async def get_dashboard_subscription(
        self, organization_id: int
    ) -> Optional[dict[str, Any]]:
        async with self.async_session() as session:
            result = await session.execute(
                select(SubscriptionModel, PlanModel)
                .join(PlanModel, PlanModel.id == SubscriptionModel.plan_id)
                .where(
                    SubscriptionModel.organization_id == organization_id,
                    SubscriptionModel.status.in_(("active", "past_due")),
                )
            )
            row = result.first()
            if not row:
                return None
            sub, plan = row
            return {
                "plan_name": plan.name,
                "status": sub.status,
                "included_minutes": plan.minutes,
                "period_start": sub.current_period_start,
                "period_end": sub.current_period_end,
            }

    async def sum_dashboard_run_minutes(
        self,
        since: datetime,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> float:
        query = (
            select(
                func.coalesce(
                    func.sum(
                        WorkflowRunModel.usage_info["call_duration_seconds"].as_float()
                    ),
                    0.0,
                )
            )
            .join(WorkflowModel, WorkflowRunModel.workflow_id == WorkflowModel.id)
            .where(WorkflowRunModel.created_at >= since)
        )
        if organization_id is not None:
            query = query.where(WorkflowModel.organization_id == organization_id)
        if user_id is not None:
            query = query.where(WorkflowModel.user_id == user_id)
        async with self.async_session() as session:
            seconds = (await session.execute(query)).scalar() or 0.0
            return round(float(seconds) / 60, 1)
