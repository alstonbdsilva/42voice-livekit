import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from loguru import logger

from api.constants import BILLING_DEVICE_COOKIE_SECRET
from api.db import db_client
from api.enums import OrganizationType, PostHogEvent, UserRole
from api.services.billing.trial import start_trial
from api.services.organization_bootstrap import ensure_organization_bootstrapped
from api.services.posthog_client import capture_event

DEVICE_COOKIE = "v42_tid"
DEVICE_COOKIE_MAX_AGE = 365 * 24 * 3600
_warned_no_secret = False


def _device_sig(device_id: str) -> str:
    return hmac.new(
        BILLING_DEVICE_COOKIE_SECRET.encode(), device_id.encode(), hashlib.sha256
    ).hexdigest()


def read_device_cookie(cookie: str | None) -> str | None:
    """The device id from a signed v42_tid cookie; None if absent or tampered."""
    if not BILLING_DEVICE_COOKIE_SECRET:
        return None
    device_id, _, sig = (cookie or "").partition(".")
    if device_id and hmac.compare_digest(sig, _device_sig(device_id)):
        return device_id
    return None


def device_cookie(cookie: str | None) -> tuple[str | None, str | None]:
    """(device id for start_trial, new cookie value to set or None).

    With no secret configured there is no device token (logged once).
    """
    global _warned_no_secret
    if not BILLING_DEVICE_COOKIE_SECRET:
        if not _warned_no_secret:
            _warned_no_secret = True
            logger.warning("BILLING_DEVICE_COOKIE_SECRET unset: trial device check off")
        return None, None
    device_id = read_device_cookie(cookie)
    if device_id:
        return device_id, None
    device_id = secrets.token_hex(16)
    return device_id, f"{device_id}.{_device_sig(device_id)}"


async def create_self_signup_account(
    *,
    email: str,
    password_hash: str | None,
    name: str | None,
    ip: str | None = None,
    device_token: str | None = None,
):
    """Create a public self-signup account. The only place one is created.

    Role and org type are server constants: a self-signup is never a partner.
    Callers must already have proved the email (code or OAuth), so the user is
    stored as verified. password_hash=None means a passwordless account.
    Returns (user, organization).
    """
    user = await db_client.create_user_with_email(
        email=email,
        password_hash=password_hash,
        name=name,
        role=UserRole.NORMAL_USER.value,
        email_verified_at=datetime.now(UTC),
        emit_signed_up=True,
    )

    # Create organization for the user
    organization, _ = await db_client.get_or_create_organization_by_provider_id(
        org_provider_id=f"org_{user.provider_id}",
        user_id=user.id,
        org_type=OrganizationType.CUSTOMER.value,
    )

    # Link user to organization
    await db_client.add_user_to_organization(user.id, organization.id)
    await db_client.update_user_selected_organization(user.id, organization.id)

    # Create default service configuration.
    await ensure_organization_bootstrapped(
        organization.id,
        created_by=user.provider_id,
    )

    await start_trial(
        organization.id, email, user_id=user.id, device_token=device_token, ip=ip
    )

    capture_event(
        distinct_id=str(user.provider_id),
        event=PostHogEvent.SIGNED_UP,
        properties={
            "organization_id": organization.id,
            "auth_provider": "local",
        },
    )
    return user, organization


DEFAULT_PARTNER_TRIAL_CAP_30D = 5


class PartnerClientError(Exception):
    """Creation refused; carries a machine code for the route to map."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


async def create_partner_client_account(
    *,
    partner_org_id: int,
    email: str,
    password_hash: str | None,
    name: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    must_change_password: bool = False,
):
    """Create a client user with their OWN customer org linked to a partner.

    The client is the org's created_by_user_id (so its billing admin) and its
    only member; nobody but partner admins is ever added to a partner org here.
    The trial is the standard one, capped per partner (D2): over the cap the
    org is created with no trial (trial_denied_reason='partner_cap').
    No ip/device is passed to start_trial: the request comes from the partner,
    so those signals would be the partner's, not the client's.
    Returns (user, organization, trial_result).
    """
    partner = await db_client.get_organization_by_id(partner_org_id)
    if partner is None or partner.org_type != OrganizationType.PARTNER.value:
        raise PartnerClientError("partner_not_found", "Partner organization not found.")

    user = await db_client.create_user_with_email(
        email=email,
        password_hash=password_hash,
        name=name,
        first_name=first_name,
        last_name=last_name,
        role=UserRole.NORMAL_USER.value,
        must_change_password=must_change_password,
    )
    organization, _ = await db_client.get_or_create_organization_by_provider_id(
        org_provider_id=f"org_{user.provider_id}",
        user_id=user.id,
        org_type=OrganizationType.CUSTOMER.value,
        partner_org_id=partner_org_id,
    )
    await db_client.add_user_to_organization(user.id, organization.id)
    await db_client.update_user_selected_organization(user.id, organization.id)
    await ensure_organization_bootstrapped(organization.id, created_by=user.provider_id)

    setting = await db_client.get_billing_setting("partner.trial_cap_per_30d")
    cap = (setting or {}).get("value", DEFAULT_PARTNER_TRIAL_CAP_30D)
    # shortcut: count-then-grant is not atomic, concurrent creates can exceed the cap by a few.
    granted = await db_client.count_partner_trials_since(
        partner_org_id, datetime.now(UTC) - timedelta(days=30)
    )
    if granted >= cap:
        await db_client.ensure_billing_account(organization.id)
        await db_client.update_billing_account(
            organization.id,
            status="read_only",
            status_changed_at=datetime.now(UTC),
            trial_denied_reason="partner_cap",
        )
        trial = {"granted": False, "reason": "partner_cap"}
    else:
        trial = await start_trial(organization.id, email, user_id=user.id)
    return user, organization, trial
