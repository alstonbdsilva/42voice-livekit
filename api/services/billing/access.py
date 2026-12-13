"""Who may pay and change billing settings (billing-design.md 6, owner Q3).

The read-only write gate (require_billing_write) lives here too.
"""

from fastapi import Depends

from api.db import db_client
from api.db.models import UserModel
from api.services.auth.depends import get_user
from api.services.auth.session import auth_error
from api.services.billing.flags import read_only_enforced


async def require_billing_admin(user: UserModel = Depends(get_user)) -> UserModel:
    """Super admin, or the creator of the selected org (its admin).

    Every org pays for itself, so this applies to client orgs too. A role
    alone (partner_admin) does not grant access to a different org.
    """
    org_id = user.selected_organization_id
    if user.is_superuser:
        return user
    if org_id:
        org = await db_client.get_organization_by_id(org_id)
        if org is not None and org.created_by_user_id == user.id:
            return user
    raise auth_error(
        403, "not_billing_admin", "Only a billing admin can do this."
    )


async def require_billing_write(user: UserModel = Depends(get_user)) -> UserModel:
    """Read-only write gate (billing-design.md 5.3).

    Blocks create/edit for customer orgs whose derived status is read_only
    (trial over, never paid). Off unless the read_only_enforced flag is on;
    super admins and partner orgs are never blocked.
    """
    org_id = user.selected_organization_id
    if not await read_only_enforced() or user.is_superuser or not org_id:
        return user
    org = await db_client.get_organization_by_id(org_id)
    if org is None or org.org_type != "customer":
        return user
    if (await db_client.get_billing_state(org_id))["status"] == "read_only":
        raise auth_error(
            402,
            "billing_read_only",
            "Your trial has ended. Choose a plan to create or edit.",
            upgrade_url="/billing",
        )
    return user
