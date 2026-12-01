from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from api.db.base_client import BaseDBClient
from api.db.models import (
    CampaignModel,
    OrganizationModel,
    OrganizationUsageCycleModel,
    TelephonyConfigurationModel,
    TelephonyPhoneNumberModel,
    UserModel,
    WorkflowModel,
    WorkflowRunModel,
)

_RECENT_LIMIT = 10
_LIST_LIMIT = 50


class OrganizationOverviewClient(BaseDBClient):
    """Read-only roll-ups for admin pages (one organization, or every agent)."""

    async def list_agents_for_superadmin(
        self, search: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """Every agent on the platform with its partner, owner and call counts.

        Deliberately NOT organization-scoped: only super admin routes may call it.
        """
        owner = aliased(UserModel)
        creator = aliased(UserModel)
        conditions = []
        term = (search or "").strip()
        if term:
            like = f"%{term}%"
            matches = [
                WorkflowModel.name.ilike(like),
                owner.email.ilike(like),
                creator.email.ilike(like),
                OrganizationModel.provider_id.ilike(like),
            ]
            if term.isdigit():
                matches.append(WorkflowModel.id == int(term))
            conditions.append(or_(*matches))

        base = (
            select(
                WorkflowModel.id,
                WorkflowModel.name,
                WorkflowModel.status,
                WorkflowModel.organization_id,
                WorkflowModel.created_at,
                owner.id.label("owner_user_id"),
                owner.email.label("owner_email"),
                OrganizationModel.provider_id.label("org_provider_id"),
                creator.email.label("partner_email"),
                creator.first_name.label("partner_first"),
                creator.last_name.label("partner_last"),
                creator.name.label("partner_name"),
            )
            .select_from(WorkflowModel)
            .outerjoin(owner, owner.id == WorkflowModel.user_id)
            .outerjoin(
                OrganizationModel, OrganizationModel.id == WorkflowModel.organization_id
            )
            .outerjoin(creator, creator.id == OrganizationModel.created_by_user_id)
        )
        async with self.async_session() as session:
            total = (
                await session.execute(
                    select(func.count())
                    .select_from(base.where(*conditions).subquery())
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    base.where(*conditions)
                    .order_by(WorkflowModel.created_at.desc(), WorkflowModel.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            ids = [r.id for r in rows]
            stats: dict[int, tuple[int, datetime | None]] = {}
            if ids:
                stat_rows = await session.execute(
                    select(
                        WorkflowRunModel.workflow_id,
                        func.count(WorkflowRunModel.id),
                        func.max(WorkflowRunModel.created_at),
                    )
                    .where(WorkflowRunModel.workflow_id.in_(ids))
                    .group_by(WorkflowRunModel.workflow_id)
                )
                stats = {wf: (int(c or 0), last) for wf, c, last in stat_rows.all()}

        agents = []
        for r in rows:
            full = " ".join(p.strip() for p in (r.partner_first, r.partner_last) if p and p.strip())
            total_runs, last_run = stats.get(r.id, (0, None))
            agents.append(
                {
                    "id": r.id,
                    "name": r.name,
                    "status": str(r.status),
                    "organization_id": r.organization_id,
                    "partner_label": full or r.partner_name or r.partner_email or None,
                    "owner_user_id": r.owner_user_id,
                    "owner_email": r.owner_email,
                    "created_at": r.created_at,
                    "total_runs": total_runs,
                    "last_run_at": last_run,
                }
            )
        return {"total": int(total or 0), "agents": agents}

    async def get_organization_overview(self, organization_id: int) -> dict[str, Any]:
        """Agents, calls, campaigns, phone numbers and usage of one organization.

        Everything is scoped by ``organization_id`` (runs through their agent).
        """
        now = datetime.now(UTC)
        async with self.async_session() as session:
            workflows = (
                await session.execute(
                    select(WorkflowModel)
                    .where(WorkflowModel.organization_id == organization_id)
                    .order_by(WorkflowModel.created_at.desc())
                )
            ).scalars().all()
            workflow_ids = [w.id for w in workflows]

            run_stats: dict[int, tuple[int, int, datetime | None]] = {}
            runs_7d = runs_30d = 0
            if workflow_ids:
                rows = await session.execute(
                    select(
                        WorkflowRunModel.workflow_id,
                        func.count(WorkflowRunModel.id),
                        func.sum(case((WorkflowRunModel.is_completed.is_(True), 1), else_=0)),
                        func.max(WorkflowRunModel.created_at),
                    )
                    .where(WorkflowRunModel.workflow_id.in_(workflow_ids))
                    .group_by(WorkflowRunModel.workflow_id)
                )
                for wf_id, total, completed, last_at in rows.all():
                    run_stats[wf_id] = (int(total or 0), int(completed or 0), last_at)
                for days in (7, 30):
                    count = (
                        await session.execute(
                            select(func.count(WorkflowRunModel.id)).where(
                                WorkflowRunModel.workflow_id.in_(workflow_ids),
                                WorkflowRunModel.created_at >= now - timedelta(days=days),
                            )
                        )
                    ).scalar_one()
                    if days == 7:
                        runs_7d = int(count or 0)
                    else:
                        runs_30d = int(count or 0)

            owner_ids = {w.user_id for w in workflows if w.user_id}
            owners: dict[int, Any] = {}
            if owner_ids:
                owners = {
                    u.id: u
                    for u in (
                        await session.execute(
                            select(UserModel).where(UserModel.id.in_(owner_ids))
                        )
                    ).scalars()
                }

            agents = []
            per_user: dict[int, dict[str, int]] = {}
            for w in workflows:
                total, completed, last_at = run_stats.get(w.id, (0, 0, None))
                owner = owners.get(w.user_id)
                agents.append(
                    {
                        "id": w.id,
                        "name": w.name,
                        "status": str(w.status),
                        "owner_user_id": w.user_id,
                        "owner_email": owner.email if owner else None,
                        "created_at": w.created_at,
                        "total_runs": total,
                        "completed_runs": completed,
                        "last_run_at": last_at,
                    }
                )
                if w.user_id:
                    entry = per_user.setdefault(w.user_id, {"agents": 0, "runs": 0})
                    entry["agents"] += 1
                    entry["runs"] += total

            recent_runs = []
            if workflow_ids:
                run_rows = await session.execute(
                    select(WorkflowRunModel, WorkflowModel.name)
                    .join(WorkflowModel, WorkflowModel.id == WorkflowRunModel.workflow_id)
                    .where(WorkflowRunModel.workflow_id.in_(workflow_ids))
                    .order_by(WorkflowRunModel.created_at.desc())
                    .limit(_RECENT_LIMIT)
                )
                for run, workflow_name in run_rows.all():
                    recent_runs.append(
                        {
                            "id": run.id,
                            "name": run.name,
                            "workflow_id": run.workflow_id,
                            "workflow_name": workflow_name,
                            "mode": run.mode,
                            "state": str(run.state),
                            "is_completed": bool(run.is_completed),
                            "created_at": run.created_at,
                        }
                    )

            campaign_state_rows = await session.execute(
                select(CampaignModel.state, func.count(CampaignModel.id))
                .where(CampaignModel.organization_id == organization_id)
                .group_by(CampaignModel.state)
            )
            campaign_states = {str(s): int(c) for s, c in campaign_state_rows.all()}
            campaign_rows = (
                await session.execute(
                    select(CampaignModel, WorkflowModel.name)
                    .join(WorkflowModel, WorkflowModel.id == CampaignModel.workflow_id)
                    .where(CampaignModel.organization_id == organization_id)
                    .order_by(CampaignModel.id.desc())
                    .limit(_LIST_LIMIT)
                )
            ).all()
            campaigns = [
                {
                    "id": c.id,
                    "name": c.name,
                    "state": str(c.state),
                    "agent_name": workflow_name,
                    "total_rows": c.total_rows,
                    "processed_rows": c.processed_rows or 0,
                    "failed_rows": c.failed_rows or 0,
                }
                for c, workflow_name in campaign_rows
            ]

            configs = (
                await session.execute(
                    select(TelephonyConfigurationModel).where(
                        TelephonyConfigurationModel.organization_id == organization_id
                    )
                )
            ).scalars().all()
            provider_by_config = {c.id: c.provider for c in configs}
            workflow_names = {w.id: w.name for w in workflows}
            numbers = (
                await session.execute(
                    select(TelephonyPhoneNumberModel)
                    .where(TelephonyPhoneNumberModel.organization_id == organization_id)
                    .order_by(TelephonyPhoneNumberModel.id)
                    .limit(_LIST_LIMIT)
                )
            ).scalars().all()
            phone_numbers = [
                {
                    "id": n.id,
                    "address": n.address,
                    "label": n.label,
                    "provider": provider_by_config.get(n.telephony_configuration_id),
                    "is_active": bool(n.is_active),
                    "inbound_agent_name": workflow_names.get(n.inbound_workflow_id),
                }
                for n in numbers
            ]

            usage = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(OrganizationUsageCycleModel.total_duration_seconds), 0),
                        func.coalesce(func.sum(OrganizationUsageCycleModel.used_voice42_tokens), 0),
                        func.coalesce(func.sum(OrganizationUsageCycleModel.used_amount_usd), 0),
                    ).where(OrganizationUsageCycleModel.organization_id == organization_id)
                )
            ).one()

        total_runs = sum(t for t, _, _ in run_stats.values())
        last_activity = max(
            (last for _, _, last in run_stats.values() if last is not None), default=None
        )
        return {
            "stats": {
                "agents_total": len(workflows),
                "agents_active": sum(1 for a in agents if a["status"] == "active"),
                "calls_total": total_runs,
                "calls_completed": sum(c for _, c, _ in run_stats.values()),
                "calls_7d": runs_7d,
                "calls_30d": runs_30d,
                "campaigns_total": sum(campaign_states.values()),
                "campaigns_running": campaign_states.get("running", 0),
                "phone_numbers_total": len(phone_numbers),
                "telephony_configs_total": len(configs),
                "total_duration_seconds": int(usage[0] or 0),
                "tokens_used": float(usage[1] or 0),
                "amount_used_usd": float(usage[2] or 0),
                "last_activity_at": last_activity,
            },
            "agents": agents,
            "recent_runs": recent_runs,
            "campaigns": campaigns,
            "phone_numbers": phone_numbers,
            "per_user": per_user,
        }
