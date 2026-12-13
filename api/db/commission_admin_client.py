"""DB steps for the super-admin commission routes (partner-design.md 5.6, 6.2).

Tiers are a LIST in `plan_settings`, so they are read/written here rather than
through `get_billing_setting` (which calls dict()). The manual-fee ledger posting
reuses the billing mixin's `_lock_account` / `_post_money` (DBClient composes both).
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api.db.base_client import BaseDBClient
from api.db.commission_client import CommissionError
from api.db.models import (
    CommissionAccrualModel,
    OrganizationModel,
    PaymentModel,
    PlanSettingModel,
)

TIERS_KEY = "commission.tiers"
TRIAL_CAP_KEY = "partner.trial_cap_per_30d"


def _payment_dict(p: PaymentModel) -> dict[str, Any]:
    return {
        "id": str(p.id), "organization_id": p.organization_id, "provider": p.provider,
        "kind": p.kind, "status": p.status, "amount_minor": p.amount_minor,
        "tax_minor": p.tax_minor, "currency": p.currency, "paid_at": p.paid_at,
        "description": p.payment_method_summary, "idempotency_key": p.provider_payment_id,
    }


class CommissionAdminClient(BaseDBClient):
    async def _put_setting(self, key: str, value: Any) -> None:
        async with self.async_session() as s:
            row = await s.get(PlanSettingModel, key)
            if row:
                row.value = value
            else:
                s.add(PlanSettingModel(key=key, value=value))
            await s.commit()

    async def get_commission_tiers(self) -> list[dict]:
        async with self.async_session() as s:
            row = await s.get(PlanSettingModel, TIERS_KEY)
            return list(row.value) if row and row.value else []

    async def set_commission_tiers(self, tiers: list[dict]) -> None:
        await self._put_setting(TIERS_KEY, tiers)

    async def get_partner_trial_cap(self, default: int) -> int:
        async with self.async_session() as s:
            row = await s.get(PlanSettingModel, TRIAL_CAP_KEY)
            return int((row.value or {}).get("value", default)) if row else default

    async def set_partner_trial_cap(self, value: int) -> None:
        await self._put_setting(TRIAL_CAP_KEY, {"value": value})

    # --------------------------------------------------------------- overrides
    async def get_partner_commission_override(self, partner_org_id: int) -> Optional[dict]:
        """None if the org is not a partner org."""
        async with self.async_session() as s:
            org = await s.get(OrganizationModel, partner_org_id)
            if org is None or org.org_type != "partner":
                return None
            return {
                "partner_org_id": org.id,
                "package_bps": org.commission_package_bps_override,
                "topup_bps": org.commission_topup_bps_override,
            }

    async def set_partner_commission_override(
        self, partner_org_id: int, package_bps: Optional[int], topup_bps: Optional[int]
    ) -> Optional[tuple[dict, dict]]:
        """(before, after), or None if the org is not a partner org."""
        async with self.async_session() as s:
            org = (
                await s.execute(
                    select(OrganizationModel)
                    .where(OrganizationModel.id == partner_org_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if org is None or org.org_type != "partner":
                return None
            before = {
                "partner_org_id": org.id,
                "package_bps": org.commission_package_bps_override,
                "topup_bps": org.commission_topup_bps_override,
            }
            org.commission_package_bps_override = package_bps
            org.commission_topup_bps_override = topup_bps
            await s.commit()
            return before, {"partner_org_id": partner_org_id, "package_bps": package_bps, "topup_bps": topup_bps}

    # -------------------------------------------------------------- manual fee
    async def create_manual_fee(
        self,
        *,
        client_org_id: int,
        amount_minor: int,
        tax_minor: int,
        currency: str,
        paid_at: datetime,
        description: str,
        idempotency_key: str,
    ) -> tuple[dict, bool]:
        """5.6: (payment, created). Exactly-once on (provider='manual', key); a replay
        with different details is a 409. Money ledger entries post in the same transaction."""
        currency = currency.upper()
        async with self.async_session() as s:
            org = await s.get(OrganizationModel, client_org_id)
            if org is None or org.org_type != "customer":
                raise CommissionError(404, "client_org_not_found", "Client organization not found")

            async def existing() -> Optional[PaymentModel]:
                return await s.scalar(
                    select(PaymentModel).where(
                        PaymentModel.provider == "manual",
                        PaymentModel.provider_payment_id == idempotency_key,
                    )
                )

            p = await existing()
            if p is None:
                p = PaymentModel(
                    id=uuid.uuid4(), organization_id=client_org_id, provider="manual",
                    livemode=True, kind="setup", status="succeeded", amount_minor=amount_minor,
                    tax_minor=tax_minor, currency=currency, paid_at=paid_at,
                    provider_payment_id=idempotency_key, payment_method_summary=description,
                )
                s.add(p)
                try:
                    await s.flush()
                except IntegrityError:  # lost a race on the unique key
                    await s.rollback()
                    p = await existing()
                else:
                    await self._lock_account(s, client_org_id)
                    await self._post_money(s, p)
                    out = _payment_dict(p)
                    await s.commit()
                    return out, True
            if (p.organization_id, p.amount_minor, p.tax_minor, p.currency.upper()) != (
                client_org_id, amount_minor, tax_minor, currency,
            ):
                raise CommissionError(
                    409, "idempotency_key_conflict", "That key was used for a different manual fee"
                )
            return _payment_dict(p), False

    # -------------------------------------------------------------- adjustment
    async def add_commission_adjustment(
        self,
        *,
        partner_org_id: int,
        currency: str,
        amount_minor: int,
        category: str,
        reason: str,
        period: str,
    ) -> dict:
        """5.4: an unstatemented `adjustment` row (lands on the next close)."""
        async with self.async_session() as s:
            org = await s.get(OrganizationModel, partner_org_id)
            if org is None or org.org_type != "partner":
                raise CommissionError(404, "partner_not_found", "Partner organization not found")
            row = CommissionAccrualModel(
                partner_org_id=partner_org_id, client_org_id=partner_org_id, kind="adjustment",
                category=category, period=period, currency=currency.upper(), net_minor=0,
                commission_minor=amount_minor, memo=reason, idempotency_key=f"adj:{uuid.uuid4()}",
            )
            s.add(row)
            await s.flush()
            out = {
                "id": row.id, "partner_org_id": partner_org_id, "kind": "adjustment",
                "category": category, "period": period, "currency": row.currency,
                "commission_minor": amount_minor, "memo": reason,
            }
            await s.commit()
            return out

    # ----------------------------------------------------------------- re-link
    async def get_client_partner_link(self, org_id: int) -> Optional[dict]:
        """None if the org does not exist or is not a customer org."""
        async with self.async_session() as s:
            org = await s.get(OrganizationModel, org_id)
            if org is None or org.org_type != "customer":
                return None
            return {"partner_org_id": org.partner_org_id, "partner_linked_at": org.partner_linked_at}

    async def relink_client_org(self, org_id: int, partner_org_id: Optional[int]) -> tuple[dict, dict]:
        """Link, move or unlink (partner_org_id None). A new link starts earning from now."""
        async with self.async_session() as s:
            org = (
                await s.execute(
                    select(OrganizationModel).where(OrganizationModel.id == org_id).with_for_update()
                )
            ).scalar_one_or_none()
            if org is None or org.org_type != "customer":
                raise CommissionError(404, "client_org_not_found", "Client organization not found")
            if partner_org_id is not None:
                partner = await s.get(OrganizationModel, partner_org_id)
                if partner is None or partner.org_type != "partner":
                    raise CommissionError(404, "partner_not_found", "Partner organization not found")
            before = {"partner_org_id": org.partner_org_id, "partner_linked_at": org.partner_linked_at}
            if org.partner_org_id != partner_org_id:
                org.partner_org_id = partner_org_id
                org.partner_linked_at = datetime.now(UTC) if partner_org_id is not None else None
            after = {"partner_org_id": org.partner_org_id, "partner_linked_at": org.partner_linked_at}
            await s.commit()
            return before, after
