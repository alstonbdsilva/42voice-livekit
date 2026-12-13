"""Auto top-up (billing-design.md slice 12): charge the saved card when minutes
run low. Exactly-once comes from the DB step: it re-checks everything under the
org's billing_accounts lock and inserts the pending payment before any charge,
so concurrent jobs see it in flight. Minutes are granted by the webhook
(`payment.succeeded`), never here."""

from loguru import logger

from api.db import db_client
from api.services.auth.session import auth_error
from api.services.billing import emails, geo
from api.services.billing.providers.base import get_provider


async def run_auto_topup(org_id: int) -> str:
    """Returns the outcome: charged | action_required | failed | skip reason."""
    account = await db_client.get_billing_account(org_id)
    if account is None:
        return "off"
    provider = get_provider(geo.entity_for_country(account.country)[1]) if account.country else None
    if provider is None or not provider.supports_off_session:
        await _low_balance(org_id, account)
        return "unsupported"
    res = await db_client.reserve_auto_topup_payment(org_id, provider.code, provider.livemode)
    if "skip" in res:
        if res["skip"] in ("off", "incomplete"):
            await _low_balance(org_id, account)
        return res["skip"]
    payment = res["payment"]
    try:
        out = await provider.charge_off_session(
            payment=payment,
            plan_price=res["price"],
            customer_id=res["customer_id"],
            provider_pm_id=res["provider_pm_id"],
        )
    except NotImplementedError:
        await db_client.record_auto_topup_charge(org_id, payment.id, "failed", failure_code="not_supported")
        return "failed"
    except Exception:
        # The charge may have gone through: leave it pending; the webhook decides.
        logger.exception(f"auto top-up charge errored for org {org_id}, payment {payment.id}")
        return "error"
    refs = {"provider_invoice_id": out.provider_invoice_id, "provider_payment_id": out.provider_payment_id}
    if out.status == "requires_action":
        changed = await db_client.record_auto_topup_charge(
            org_id, payment.id, "requires_action", invoice_url=out.action_url, **refs
        )
        if changed:
            await emails.send_action_required(org_id, out.action_url)
        return "action_required"
    if out.status == "failed":
        await db_client.record_auto_topup_charge(
            org_id, payment.id, "failed", failure_code=out.failure_code, **refs
        )
        return "failed"
    await db_client.record_auto_topup_charge(org_id, payment.id, "pending", **refs)
    return "charged"


async def _low_balance(org_id: int, account) -> None:
    org = await db_client.get_organization_by_id(org_id)
    if org is None or org.org_type != "customer":
        return
    available = (await db_client.get_billing_state(org_id))["available"]
    if 0 <= available < emails.LOW_BALANCE_MINUTES and account.status != "read_only":
        await emails.send_low_balance(org_id, available)


async def configure_auto_topup(
    org_id: int, *, enabled: bool, threshold_minutes, plan_price_id, monthly_cap
) -> None:
    """Validate and save the settings for PUT /billing/auto-topup."""
    await db_client.ensure_billing_account(org_id)
    if not enabled:
        await db_client.update_billing_account(org_id, auto_topup_enabled=False)
        return
    account = await db_client.get_billing_account(org_id)
    code = geo.entity_for_country(account.country)[1] if account.country else None
    provider = get_provider(code) if code else None
    if code == "razorpay" or (provider is not None and not provider.supports_off_session):
        raise auth_error(409, "not_supported", "Auto top-up is not available in your region yet.")
    if account.default_payment_method_id is None:
        raise auth_error(409, "no_default_payment_method", "Save a payment method first.")
    pair = next(
        (
            1
            for plan, price in await db_client.list_active_plan_prices(currency=account.currency)
            if price.id == plan_price_id and plan.kind == "pack"
        ),
        None,
    )
    if pair is None:
        raise auth_error(422, "invalid_plan_price", "Choose an active pack in your currency.")
    if threshold_minutes is None or threshold_minutes <= 0:
        raise auth_error(422, "invalid_threshold", "The threshold must be above zero.")
    if monthly_cap is not None and monthly_cap < 1:
        raise auth_error(422, "invalid_monthly_cap", "The monthly cap must be at least 1.")
    await db_client.update_billing_account(
        org_id,
        auto_topup_enabled=True,
        auto_topup_threshold_minutes=threshold_minutes,
        auto_topup_plan_price_id=plan_price_id,
        auto_topup_monthly_cap=monthly_cap,
        auto_topup_failures=0,
    )
