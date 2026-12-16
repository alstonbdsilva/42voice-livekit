"""Client payment orchestration: checkout, setup checkout, subscription and
payment-method changes (billing-design.md 6.1). Routes stay HTTP-only."""

import uuid
from typing import Optional

from fastapi import Request
from loguru import logger

from api.constants import UI_APP_URL
from api.db import db_client
from api.db.models import UserModel
from api.services.auth.session import auth_error
from api.services.billing import geo
from api.services.billing.flags import ledger_reads_enabled
from api.services.billing.providers.base import ReturnUrls, get_provider
from api.services.call_concurrency.rate_limiter import rate_limiter

CHECKOUTS_PER_HOUR = 20


async def _regions() -> dict:
    return await db_client.get_billing_setting("billing.regions") or geo.DEFAULT_REGIONS


def _return_urls(order_id) -> ReturnUrls:
    base = f"{UI_APP_URL.rstrip('/')}/billing"
    return ReturnUrls(
        success_url=f"{base}?checkout=success&order_id={order_id}",
        cancel_url=f"{base}?checkout=cancelled&order_id={order_id}",
    )


async def _account_and_provider(request: Request, org_id: int):
    """The org's billing account and its region's gateway.

    422 until a billing country is chosen; 409 region_mismatch/country_unverified
    while unbound and the IP does not allow the chosen country; 503 if not configured.
    """
    await db_client.ensure_billing_account(org_id)
    account = await db_client.get_billing_account(org_id)
    if not account.country or not account.currency:
        raise auth_error(422, "billing_country_required", "Choose a billing country first.")
    if account.bound_at is None:
        geo.enforce_binding(request, account.country)
    code = geo.entity_for_country(account.country)[1]
    provider = get_provider(code)
    if provider is None:
        raise auth_error(503, "provider_not_configured", "Payments are not available yet.")
    return account, provider


async def _customer(provider, account, user: UserModel) -> str:
    cid = await provider.ensure_customer(
        account=account, email=user.email or "", name=account.billing_name
    )
    if (cid, provider.livemode) != (account.provider_customer_id, account.livemode):
        await db_client.update_billing_account(
            account.organization_id, provider_customer_id=cid, livemode=provider.livemode
        )
    return cid


def _unsupported(exc: NotImplementedError):
    """Adapters (Razorpay v1) raise NotImplementedError(.code) for what they lack."""
    return auth_error(
        409, getattr(exc, "code", "not_supported"), "This is not supported in your region yet."
    )


async def _hosted_session(org_id: int, payment, call):
    """Run the provider's checkout call; a failure fails the order (502)."""
    try:
        session = await call
    except NotImplementedError as e:
        await db_client.update_payment(org_id, payment.id, status="failed", failure_code="not_supported")
        raise _unsupported(e)
    except Exception:
        logger.exception("billing checkout failed for order {}", payment.id)
        await db_client.update_payment(org_id, payment.id, status="failed", failure_code="provider_error")
        raise auth_error(502, "provider_error", "The payment provider is unavailable. Try again.")
    await db_client.update_payment(org_id, payment.id, provider_checkout_id=session.provider_checkout_id)
    return {"order_id": str(payment.id), "checkout_url": session.url}


async def _rate_limit(org_id: int) -> None:
    if not await rate_limiter.acquire_token(
        0, CHECKOUTS_PER_HOUR, scope_key=f"billing:checkout:{org_id}", window_seconds=3600
    ):
        raise auth_error(429, "rate_limited", "Too many checkout attempts. Try again later.", retry_after=60)


async def start_checkout(request: Request, user: UserModel, plan_price_id: int) -> dict:
    # Purchases grant ledger minutes; with the flag off the call gate reads the
    # old tables, so the buyer would pay for minutes that cannot be used.
    if not await ledger_reads_enabled():
        raise auth_error(503, "billing_not_enabled", "Purchases are not available yet.")
    org_id = user.selected_organization_id
    account, provider = await _account_and_provider(request, org_id)
    price = await db_client.get_plan_price(plan_price_id)
    pairs = (
        await db_client.list_active_plan_prices(currency=price.currency, plan_id=price.plan_id)
        if price
        else []
    )
    pair = next(((p, pr) for p, pr in pairs if pr.id == plan_price_id), None)
    if pair is None:
        raise auth_error(404, "plan_not_found", "Plan not found.")
    plan, price = pair
    # Stripe orgs may buy the USD price when their own currency has none.
    if price.currency != account.currency and not (
        provider.code == "stripe" and price.currency == "USD"
    ):
        raise auth_error(409, "currency_mismatch", "This plan is not priced in your currency.")
    is_sub = plan.kind == "subscription"
    if is_sub and provider.code == "razorpay":
        raise auth_error(409, "not_supported", "Subscriptions are not available in your region yet.")
    if is_sub and await db_client.get_live_subscription(org_id):
        raise auth_error(409, "subscription_exists", "You already have a subscription.")
    if is_sub and await db_client.has_open_subscription_checkout(org_id):
        raise auth_error(
            409, "subscription_checkout_pending",
            "A subscription checkout is already in progress. Finish it or wait for it to expire.",
        )
    await _rate_limit(org_id)

    if price.provider_price_id is None or price.provider_livemode != provider.livemode:
        ref = await provider.ensure_price(plan=plan, plan_price=price)
        await db_client.set_plan_price_provider_ref(price.id, ref, provider.livemode)
        price = await db_client.get_plan_price(price.id)
    customer_id = await _customer(provider, account, user)
    payment = await db_client.create_payment(
        org_id,
        user_id=user.id,
        provider=provider.code,
        livemode=provider.livemode,
        kind="subscription_initial" if is_sub else "pack",
        plan_id=plan.id,
        plan_price_id=price.id,
        amount_minor=price.amount_minor,
        currency=price.currency,
    )
    create = provider.create_subscription_checkout if is_sub else provider.create_checkout
    return await _hosted_session(
        org_id,
        payment,
        create(
            payment=payment, plan=plan, plan_price=price, customer_id=customer_id,
            return_urls=_return_urls(payment.id),
        ),
    )


async def start_setup_checkout(request: Request, user: UserModel) -> dict:
    org_id = user.selected_organization_id
    account, provider = await _account_and_provider(request, org_id)
    if not provider.supports_off_session:
        raise auth_error(409, "not_supported", "Saving a payment method is not supported in your region.")
    await _rate_limit(org_id)
    customer_id = await _customer(provider, account, user)
    payment = await db_client.create_payment(
        org_id, user_id=user.id, provider=provider.code, livemode=provider.livemode,
        kind="setup", amount_minor=0, currency=account.currency,
    )
    return await _hosted_session(
        org_id,
        payment,
        provider.create_setup_checkout(
            payment=payment, customer_id=customer_id, currency=account.currency,
            return_urls=_return_urls(payment.id),
        ),
    )


async def get_order(org_id: int, order_id: str) -> dict:
    try:
        oid = uuid.UUID(order_id)
    except ValueError:
        oid = None
    payment = await db_client.get_payment(org_id, oid) if oid else None
    if payment is None:
        raise auth_error(404, "order_not_found", "Order not found.")
    granted = 0
    if payment.status == "succeeded" and payment.plan_id:
        plan = await db_client.get_plan(payment.plan_id)
        granted = plan["minutes"] if plan else 0
    return {
        "order_id": str(payment.id),
        "status": payment.status,
        "kind": payment.kind,
        "minutes_granted": granted,
        "invoice_url": payment.invoice_url,
    }


async def subscription_view(org_id: int) -> Optional[dict]:
    sub = await db_client.get_latest_subscription(org_id)
    if sub is None:
        return None
    plan = await db_client.get_plan(sub.plan_id)
    price = await db_client.get_plan_price(sub.plan_price_id)
    return {
        "status": sub.status,
        "plan": {"id": sub.plan_id, "name": plan["name"] if plan else None},
        "price": {"amount_minor": price.amount_minor, "currency": price.currency} if price else None,
        "current_period_end": sub.current_period_end,
        "cancel_at_period_end": sub.cancel_at_period_end,
        "provider": sub.provider,
    }


async def _set_cancel(org_id: int, cancel: bool, *, resume: bool) -> dict:
    sub = await db_client.get_latest_subscription(org_id)
    if sub is None:
        raise auth_error(404, "no_subscription", "No subscription.")
    if sub.status == "canceled":
        if resume:
            raise auth_error(409, "already_ended", "The subscription has already ended.")
        raise auth_error(404, "no_subscription", "No subscription.")
    provider = get_provider(sub.provider)
    if provider is None:
        raise auth_error(503, "provider_not_configured", "Payments are not available yet.")
    if resume and sub.provider != "stripe":
        raise auth_error(409, "not_supported", "Resuming is not supported for this subscription.")
    try:
        await provider.set_cancel_at_period_end(sub.provider_subscription_id, cancel)
    except NotImplementedError as e:
        raise _unsupported(e)
    except Exception:
        logger.exception("subscription cancel/resume failed for sub {}", sub.id)
        raise auth_error(502, "provider_error", "The payment provider is unavailable. Try again.")
    await db_client.update_subscription(org_id, sub.id, cancel_at_period_end=cancel)
    return await subscription_view(org_id)


async def cancel_subscription(org_id: int) -> dict:
    return await _set_cancel(org_id, True, resume=False)


async def resume_subscription(org_id: int) -> dict:
    return await _set_cancel(org_id, False, resume=True)


async def list_methods(org_id: int) -> list[dict]:
    account = await db_client.get_billing_account(org_id)
    default_id = account.default_payment_method_id if account else None
    return [
        {
            "id": m.id, "type": m.type, "brand": m.brand, "last4": m.last4,
            "exp_month": m.exp_month, "exp_year": m.exp_year, "is_default": m.id == default_id,
        }
        for m in await db_client.list_payment_methods(org_id)
    ]


async def _method(org_id: int, method_id: int):
    pm = await db_client.get_payment_method(org_id, method_id)
    if pm is None or pm.status != "active":
        raise auth_error(404, "payment_method_not_found", "Payment method not found.")
    provider = get_provider(pm.provider)
    if provider is None:
        raise auth_error(503, "provider_not_configured", "Payments are not available yet.")
    return pm, provider


async def set_default_method(org_id: int, method_id: int) -> list[dict]:
    pm, provider = await _method(org_id, method_id)
    account = await db_client.get_billing_account(org_id)
    sub = await db_client.get_live_subscription(org_id)
    try:
        await provider.set_default_payment_method(
            customer_id=account.provider_customer_id,
            provider_pm_id=pm.provider_pm_id,
            provider_subscription_id=sub.provider_subscription_id if sub and sub.provider == pm.provider else None,
        )
    except NotImplementedError as e:
        raise _unsupported(e)
    except Exception:
        logger.exception("set default payment method failed for org {}", org_id)
        raise auth_error(502, "provider_error", "The payment provider is unavailable. Try again.")
    await db_client.set_default_payment_method(org_id, pm.id)
    return await list_methods(org_id)


async def detach_method(org_id: int, method_id: int) -> None:
    pm, provider = await _method(org_id, method_id)
    account = await db_client.get_billing_account(org_id)
    if account.default_payment_method_id == pm.id and (
        await db_client.get_live_subscription(org_id) or account.auto_topup_enabled
    ):
        raise auth_error(
            409, "method_in_use",
            "This is the default method for a live subscription or auto top-up.",
        )
    try:
        await provider.detach_payment_method(pm.provider_pm_id)
    except NotImplementedError as e:
        raise _unsupported(e)
    except Exception:
        logger.exception("detach payment method failed for org {}", org_id)
        raise auth_error(502, "provider_error", "The payment provider is unavailable. Try again.")
    await db_client.detach_payment_method(org_id, pm.id)
