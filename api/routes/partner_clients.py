"""Partner-facing client routes (partner-design.md 6.1). Every route 404s for a client
not linked to the caller's partner org; the SQL filters by partner_org_id."""

import ipaddress
from datetime import UTC, date, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.db import db_client
from api.routes.partner_commission import PartnerAdmin, get_partner_admin
from api.schemas.partner import (
    ActAsStart,
    PartnerClientDetail,
    PartnerClientList,
    PartnerClientUsage,
)
from api.services.auth.act_as import ACT_AS_HEADER

router = APIRouter(prefix="/partner", tags=["partner-clients"])

_MAX_DAYS = 366


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "client_not_found", "message": "Client not found."},
    )


def _display_name(row: dict[str, Any]) -> str:
    full = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
    return row.get("name") or full or row.get("email") or f"Client {row['id']}"


def _summary(row: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    return {
        "org_id": row["id"],
        "user_id": row["user_id"],
        "name": _display_name(row),
        "email": row["email"],
        "is_active": row["is_active"],
        "created_at": row["created_at"],
        "billing_status": state["status"],
        "minutes_available": float(state["available"]),
        "trial_ends_at": row["trial_ends_at"],
        "agent_count": row["agent_count"],
        "minutes_used_30d": float(row["minutes_used_30d"]),
    }


async def _own_client(client_org_id: int, ctx: PartnerAdmin) -> dict[str, Any]:
    rows = await db_client.list_partner_client_rows(ctx.partner_org_id, client_org_id)
    if not rows:
        raise _not_found()
    return rows[0]


def _ip(request: Request) -> Optional[str]:
    try:
        return str(ipaddress.ip_address(request.client.host)) if request.client else None
    except ValueError:  # e.g. "testclient"; the column is INET
        return None


@router.get("/clients", response_model=PartnerClientList)
async def list_my_clients(ctx: PartnerAdmin = Depends(get_partner_admin)):
    rows = await db_client.list_partner_client_rows(ctx.partner_org_id)
    # shortcut: one billing-state query per client; batch if partners reach thousands.
    return {"clients": [_summary(r, await db_client.get_billing_state(r["id"])) for r in rows]}


@router.get("/clients/{client_org_id}", response_model=PartnerClientDetail)
async def get_my_client(client_org_id: int, ctx: PartnerAdmin = Depends(get_partner_admin)):
    row = await _own_client(client_org_id, ctx)
    state = await db_client.get_billing_state(client_org_id)
    return {
        **_summary(row, state),
        "partner_linked_at": row["partner_linked_at"],
        "minutes_held": float(state["held"]),
        "next_expiry": state["next_expiry"],
        "plan_name": await db_client.get_partner_client_plan_name(client_org_id),
    }


@router.get("/clients/{client_org_id}/usage", response_model=PartnerClientUsage)
async def get_my_client_usage(
    client_org_id: int,
    start: Optional[date] = Query(None, alias="from"),
    end: Optional[date] = Query(None, alias="to"),
    ctx: PartnerAdmin = Depends(get_partner_admin),
):
    """Minutes used per UTC day in [from, to] inclusive (default: last 30 days), from the ledger."""
    await _own_client(client_org_id, ctx)
    end = end or datetime.now(UTC).date()
    start = start or end - timedelta(days=29)
    if start > end or (end - start).days >= _MAX_DAYS:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_period", "message": "Invalid or too long date range."},
        )
    lo = datetime(start.year, start.month, start.day, tzinfo=UTC)
    hi = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
    rows = await db_client.get_client_usage_by_day(client_org_id, lo, hi)
    state = await db_client.get_billing_state(client_org_id)
    return {
        "org_id": client_org_id,
        "start": start,
        "end": end,
        "total_minutes_used": float(sum(r["minutes"] for r in rows)),
        "total_runs": sum(r["runs"] for r in rows),
        "days": [
            {"date": r["day"], "minutes_used": float(r["minutes"]), "runs": r["runs"]}
            for r in rows
        ],
        "balance_minutes": float(state["available"]),
        "next_expiry": state["next_expiry"],
        "billing_status": state["status"],
        "plan_name": await db_client.get_partner_client_plan_name(client_org_id),
    }


@router.post("/clients/{client_org_id}/act-as/start", response_model=ActAsStart)
async def start_act_as(
    client_org_id: int, request: Request, ctx: PartnerAdmin = Depends(get_partner_admin)
):
    """Validate the link and audit entering the workspace (logged even if the partner only reads)."""
    row = await _own_client(client_org_id, ctx)
    if row["is_active"] is False:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "organization_disabled",
                "message": "This client's organization is disabled.",
            },
        )
    state = await db_client.get_billing_state(client_org_id)
    await db_client.write_admin_audit(
        actor_user_id=ctx.user.id,
        actor_role="partner_admin",
        action="partner.act_as.start",
        target_type="organization",
        target_id=client_org_id,
        organization_id=client_org_id,
        ip=_ip(request),
        user_agent=request.headers.get("user-agent"),
        request_id=request.headers.get("x-request-id"),
    )
    return {
        "client_org_id": client_org_id,
        "display_name": _display_name(row),
        "billing_status": state["status"],
        "header": ACT_AS_HEADER,
    }
