"""Which rows of their organization a signed-in user may see (design D15).

Every query is still filtered by ``user.selected_organization_id``; this only
decides whether it is *also* narrowed to the user's own ``user_id``.
"""

from typing import Any, Optional

from api.db import db_client
from api.enums import OrganizationType, UserRole
from api.services.auth.depends import ActingInOrganization


async def user_id_scope(user: Any) -> Optional[int]:
    """``user.id`` to narrow to own rows, or ``None`` for the whole org.

    Narrowed only for a normal user whose selected org is a partner org (the
    legacy layout where clients shared their partner's org) or cannot be
    found. A normal user in their own customer org sees all of it, including
    agents a partner built there. Super admins, partner admins and anyone
    acting in an org (``ActingInOrganization``) see the whole selected org.
    """
    if isinstance(user, ActingInOrganization) or getattr(user, "is_superuser", False):
        return None
    if getattr(user, "role", None) != UserRole.NORMAL_USER.value:
        return None
    org_id = getattr(user, "selected_organization_id", None)
    org = await db_client.get_organization_by_id(org_id) if org_id else None
    if org is None or org.org_type == OrganizationType.PARTNER.value:
        return user.id
    return None
