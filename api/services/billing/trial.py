"""Free trial (billing slice 7): abuse checks, one-time grant, status cache sync."""

import hashlib
from datetime import UTC, datetime, timedelta

from api.db import db_client
from api.db.platform_client import platform_client

TRIAL_KEY = "billing.trial"
DEFAULT_TRIAL = {
    "enabled": True,
    "days": 14,
    "minutes": 30,
    "max_per_ip_per_day": 3,
    "blocked_email_domains": [],
}


async def get_trial_config() -> dict:
    """Read on every call, so a super-admin edit applies to the next signup."""
    stored = await platform_client.get_platform_config_value(TRIAL_KEY) or {}
    return {**DEFAULT_TRIAL, **stored}


def normalize_email(email: str) -> str:
    """Lower case, drop +tag; drop dots for gmail."""
    local, _, domain = email.strip().lower().partition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def email_hash(email: str) -> str:
    return hashlib.sha256(normalize_email(email).encode()).hexdigest()


def device_hash(token: str | None) -> str | None:
    return hashlib.sha256(token.encode()).hexdigest() if token else None


async def start_trial(
    organization_id: int,
    email: str,
    *,
    user_id: int | None = None,
    device_token: str | None = None,
    ip: str | None = None,
) -> dict:
    """Grant the trial or mark the org read_only with a denial reason.

    Idempotent: a repeat call for the same org never grants twice.
    Returns {"granted": bool, "reason": str | None}.
    """
    cfg = await get_trial_config()
    await db_client.ensure_billing_account(organization_id)
    ehash, dhash = email_hash(email), device_hash(device_token)

    existing = await db_client.get_trial_grant(organization_id)
    reason = None
    if existing is None:
        domain = normalize_email(email).rpartition("@")[2]
        if not cfg["enabled"]:
            reason = "disabled"
        elif domain in {d.lower() for d in cfg["blocked_email_domains"]}:
            reason = "disposable_domain"
        else:
            sig = await db_client.find_trial_abuse_signals(
                email_hash=ehash,
                device_hash=dhash,
                ip=ip,
                ip_since=datetime.now(UTC) - timedelta(days=1),
            )
            if sig["email"]:
                reason = "email_used"
            elif sig["device"]:
                reason = "device_used"
            elif sig["ip"] >= cfg["max_per_ip_per_day"]:
                reason = "ip_limit"
        if reason is None:
            existing = await db_client.create_trial_grant(
                organization_id,
                email_hash=ehash,
                days=cfg["days"],
                minutes=cfg["minutes"],
                user_id=user_id,
                device_hash=dhash,
                ip=ip,
            )
            if existing is None:  # lost a race on the unique email hash
                reason = "email_used"

    if reason:
        await db_client.update_billing_account(
            organization_id,
            status="read_only",
            status_changed_at=datetime.now(UTC),
            trial_denied_reason=reason,
        )
        return {"granted": False, "reason": reason}

    # The lot terms come from the stored grant, so a replay keeps the original.
    ends_at = existing.granted_at + timedelta(days=existing.days)
    await db_client.grant_minutes(
        organization_id,
        existing.minutes,
        "trial",
        f"grant:trial:{organization_id}",
        ends_at,
        memo="Free trial",
    )
    await db_client.update_billing_account(
        organization_id,
        status="trialing",
        status_changed_at=datetime.now(UTC),
        trial_ends_at=ends_at,
    )
    return {"granted": True, "reason": None}


async def sync_status(organization_id: int, cached: str | None = None) -> bool:
    """Refresh the cached billing_accounts.status from the derived state.

    Returns True if it changed.
    """
    state = await db_client.get_billing_state(organization_id)
    if state["status"] == cached:
        return False
    await db_client.update_billing_account(
        organization_id,
        status=state["status"],
        status_changed_at=datetime.now(UTC),
    )
    return True
