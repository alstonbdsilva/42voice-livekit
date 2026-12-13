"""Partner-facing commission routes (partner-design.md 5, 6.1)."""

import csv
import io
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from api.db import db_client
from api.db.commission_client import CommissionError
from api.enums import OrganizationType, UserRole
from api.services.auth.depends import ActingInOrganization, get_user
from api.services.commission import engine

router = APIRouter(prefix="/partner/commission", tags=["partner-commission"])


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


class PartnerAdmin:
    """The signed-in partner admin plus the partner org every query is scoped to."""

    def __init__(self, user, partner_org_id: int):
        self.user, self.partner_org_id = user, partner_org_id


async def get_partner_admin(user=Depends(get_user)) -> PartnerAdmin:
    """partner_admin, home org is a partner org, user is its admin, not acting as a client."""
    denied = _err(403, "partner_admin_required", "Partner admin access required.")
    if isinstance(user, ActingInOrganization) or getattr(user, "is_acting", False):
        raise denied
    if getattr(user, "is_superuser", False) or user.role != UserRole.PARTNER_ADMIN.value:
        raise denied
    org_id = user.selected_organization_id
    org = await db_client.get_organization_by_id(org_id) if org_id else None
    if (
        org is None
        or org.org_type != OrganizationType.PARTNER.value
        or org.created_by_user_id != user.id
    ):
        raise denied
    return PartnerAdmin(user, org.id)


def _statement(st) -> dict[str, Any]:
    return {
        "id": st.id,
        "period": st.period,
        "status": st.status,
        "tier_name": st.tier_name,
        "revenue_gbp_minor": st.revenue_gbp_minor,
        "package_rate_bps": st.package_rate_bps,
        "topup_rate_bps": st.topup_rate_bps,
        "override_applied": st.override_applied,
        "totals": st.totals,
        "closed_at": st.closed_at.isoformat() if st.closed_at else None,
        "paid_at": st.paid_at.isoformat() if st.paid_at else None,
        "paid_reference": st.paid_reference,
    }


def _line(a) -> dict[str, Any]:
    return {
        "id": a.id,
        "kind": a.kind,
        "category": a.category,
        "client_org_id": a.client_org_id,
        "period": a.period,
        "paid_at": a.paid_at.isoformat() if a.paid_at else None,
        "currency": a.currency,
        "net_minor": a.net_minor,
        "gbp_minor": a.gbp_minor,
        "rate_bps": a.rate_bps,
        "commission_minor": a.commission_minor,
        "memo": a.memo,
    }


async def _own_statement(statement_id: int, ctx: PartnerAdmin):
    st = await db_client.get_commission_statement(statement_id, partner_org_id=ctx.partner_org_id)
    if st is None:
        raise _err(404, "statement_not_found", "Statement not found.")
    return st


@router.get("/summary")
async def commission_summary(
    period: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$"),
    ctx: PartnerAdmin = Depends(get_partner_admin),
) -> dict[str, Any]:
    """Provisional commission for `period` (default: this month): what closing it would produce."""
    try:
        return await engine.preview(ctx.partner_org_id, period)
    except CommissionError as e:
        raise _err(e.status, e.code, e.message)


@router.get("/statements")
async def list_statements(ctx: PartnerAdmin = Depends(get_partner_admin)) -> dict[str, Any]:
    rows = await db_client.list_commission_statements(partner_org_id=ctx.partner_org_id)
    return {"statements": [_statement(s) for s in rows]}


@router.get("/statements/{statement_id}")
async def get_statement(
    statement_id: int, ctx: PartnerAdmin = Depends(get_partner_admin)
) -> dict[str, Any]:
    st = await _own_statement(statement_id, ctx)
    lines = await db_client.list_commission_statement_lines(st.id)
    return {**_statement(st), "lines": [_line(a) for a in lines]}


@router.get("/statements/{statement_id}/export.csv")
async def export_statement_csv(
    statement_id: int, ctx: PartnerAdmin = Depends(get_partner_admin)
) -> Response:
    st = await _own_statement(statement_id, ctx)
    cols = ["paid_at", "client_org_id", "kind", "category", "currency", "net_minor",
            "rate_bps", "commission_minor", "memo"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for a in await db_client.list_commission_statement_lines(st.id):
        row = _line(a)
        memo = row["memo"] or ""
        # Neutralise spreadsheet formula injection in the free-text memo.
        row["memo"] = "'" + memo if memo[:1] in ("=", "+", "-", "@", "\t", "\r") else memo
        w.writerow(["" if row[c] is None else row[c] for c in cols])
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="commission-{st.period}.csv"'},
    )
