from datetime import datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from pydantic import BaseModel

from api.db import db_client
from api.db.models import UserModel
from api.routes.workflow import (
    AnalyticsDailyPoint,
    AnalyticsDispositionPoint,
    AnalyticsKpisResponse,
)
from api.services.auth.depends import get_user
from api.services.call_concurrency import call_concurrency
from api.services.dashboard.overview import build_overview
from api.services.dashboard.scope import DashboardScopeError, resolve_dashboard_scope

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardHourlyPoint(BaseModel):
    hour: str
    calls: int
    answered: int


class DashboardActiveCalls(BaseModel):
    current: Optional[int] = None
    capacity: Optional[int] = None


class DashboardLeader(BaseModel):
    id: int
    name: str
    subtitle: Optional[str] = None
    calls: int
    minutes: float
    success_rate: float
    avg_duration_seconds: float
    # Only the fields that apply to the leader kind are set.
    status: Optional[str] = None
    agents: Optional[int] = None
    clients: Optional[int] = None


class DashboardPlan(BaseModel):
    name: str
    status: str
    included_minutes: int
    used_minutes: float
    period_end: Optional[datetime] = None


class DashboardMeeting(BaseModel):
    id: int
    title: str
    who: str
    phone: str
    time: str
    minutes: Optional[int] = None
    duration_min: int
    agent: str
    status: str
    source: str


class DashboardWeekDay(BaseModel):
    date: str
    count: int


class DashboardAgenda(BaseModel):
    today: List[DashboardMeeting]
    week: List[DashboardWeekDay]


class DashboardActivityItem(BaseModel):
    id: str
    text: str
    detail: str
    time: datetime
    tone: Literal["success", "warning", "danger", "info"]


class DashboardOverviewResponse(BaseModel):
    role: Literal["superadmin", "partner", "client"]
    days: int
    generated_at: datetime
    kpis: AnalyticsKpisResponse
    previous: AnalyticsKpisResponse
    daily: List[AnalyticsDailyPoint]
    hourly_today: List[DashboardHourlyPoint]
    dispositions: List[AnalyticsDispositionPoint]
    active_calls: DashboardActiveCalls
    counts: dict[str, int]
    leaders_kind: Literal["agent", "client", "partner"]
    leaders: List[DashboardLeader]
    plan: Optional[DashboardPlan] = None
    agenda: DashboardAgenda
    activity: List[DashboardActivityItem]


async def _live_capacity(
    role: str, organization_id: Optional[int]
) -> tuple[Optional[int], Optional[int]]:
    """Active calls / capacity from the call limiter; (None, None) if unavailable."""
    try:
        if role == "superadmin":
            return await call_concurrency.get_fleet_active_calls(), None
        if role == "partner" and organization_id is not None:
            return (
                await call_concurrency.get_org_active_calls(organization_id),
                await call_concurrency.get_org_concurrent_limit(organization_id),
            )
    except Exception as exc:  # Redis down must not take the dashboard down
        logger.warning(f"Dashboard live call count unavailable: {exc}")
    return None, None


@router.get("/overview", response_model=DashboardOverviewResponse)
async def get_dashboard_overview(
    days: int = Query(14, ge=1, le=90, description="Reporting window in days"),
    tz_offset_minutes: int = Query(
        0, ge=-840, le=840, description="Viewer's offset from UTC (minutes, east +)"
    ),
    user: UserModel = Depends(get_user),
) -> DashboardOverviewResponse:
    """Role-scoped Overview data for the signed-in user."""
    try:
        role, organization_id, user_id = resolve_dashboard_scope(user)
    except DashboardScopeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = datetime.now(timezone.utc)
    local_today = (now + timedelta(minutes=tz_offset_minutes)).date()

    rows = await db_client.get_dashboard_run_rows(
        since=now - timedelta(days=days * 2),
        organization_id=organization_id,
        user_id=user_id,
    )

    workflows: list = []
    clients: list = []
    partners: list = []
    if role == "client":
        workflows = await db_client.get_dashboard_workflows(
            organization_id=organization_id, user_id=user_id
        )
    elif role == "partner":
        workflows = await db_client.get_dashboard_workflows(
            organization_id=organization_id
        )
        clients = await db_client.get_dashboard_clients(organization_id=organization_id)
    else:
        clients = await db_client.get_dashboard_clients()
        partners = await db_client.get_dashboard_partners()

    appointments = await db_client.list_appointments_for_scope(
        date_from=local_today.isoformat(),
        date_to=(local_today + timedelta(days=6)).isoformat(),
        organization_id=organization_id,
        user_id=user_id,
        all_owners=role == "superadmin",
    )

    plan = None
    plan_used = None
    if role != "superadmin" and organization_id is not None:
        plan = await db_client.get_dashboard_subscription(organization_id)
        if plan:
            period_start = plan["period_start"] or now.replace(
                day=1, hour=0, minute=0, second=0, microsecond=0
            )
            plan_used = await db_client.sum_dashboard_run_minutes(
                since=period_start, organization_id=organization_id, user_id=user_id
            )

    active_calls, capacity = await _live_capacity(role, organization_id)

    overview = build_overview(
        role=role,  # type: ignore[arg-type]
        rows=rows,
        workflows=workflows,
        clients=clients,
        partners=partners,
        appointments=appointments,
        days=days,
        now=now,
        tz_offset_minutes=tz_offset_minutes,
        active_calls=active_calls,
        capacity=capacity,
        plan=plan,
        plan_used_minutes=plan_used,
    )
    return DashboardOverviewResponse(**overview)
