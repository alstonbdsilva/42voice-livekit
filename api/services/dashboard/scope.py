"""Which data each login may see on the dashboards.

One function decides it for every dashboard endpoint so the rules can't drift
between pages. It only reads four attributes from the user, so it is easy to
test for each of the three logins.
"""

from typing import Any, Literal, NamedTuple, Optional

from api.enums import UserRole

DashboardRole = Literal["superadmin", "partner", "client"]


class DashboardScope(NamedTuple):
    role: DashboardRole
    organization_id: Optional[int]
    user_id: Optional[int]


class DashboardScopeError(ValueError):
    """The user can't be mapped to a usable scope (e.g. partner without org)."""


def resolve_dashboard_scope(user: Any, *, own_rows_only: bool = True) -> DashboardScope:
    """Map the signed-in user to (role, organization_id, user_id) filters.

    - Super admin: platform-wide (no filters).
    - Partner admin: everything in their own organization.
    - Anyone else is a client, pinned to their organization when they have
      one, and to the agents/calls they own unless ``own_rows_only`` is False
      (decided by ``get_dashboard_scope``; the default fails closed).
    """
    role = getattr(user, "role", None)
    if getattr(user, "is_superuser", False) or role == UserRole.SUPERADMIN.value:
        return DashboardScope("superadmin", None, None)
    if role == UserRole.PARTNER_ADMIN.value:
        organization_id = getattr(user, "selected_organization_id", None)
        if not organization_id:
            raise DashboardScopeError("No organization selected")
        return DashboardScope("partner", organization_id, None)
    return DashboardScope(
        "client",
        getattr(user, "selected_organization_id", None),
        user.id if own_rows_only else None,
    )


async def get_dashboard_scope(user: Any) -> DashboardScope:
    """``resolve_dashboard_scope`` with the D15 rule: a client in its own
    customer org sees the whole org; one left in a partner org only its own."""
    # lazy: keeps this module importable without the auth/db stack
    from api.services.auth.scope import user_id_scope

    own_rows_only = (
        getattr(user, "role", None) != UserRole.NORMAL_USER.value
        or await user_id_scope(user) is not None
    )
    return resolve_dashboard_scope(user, own_rows_only=own_rows_only)
