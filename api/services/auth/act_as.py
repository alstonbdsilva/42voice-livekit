"""Partner "act as client org" resolver (partner-design.md 3.2-3.4, 3.6).

A partner admin sends ``X-Act-As-Org: <client org id>`` (WebSocket: query
``act_as_org``). ``get_user``/``get_user_ws`` hand every authenticated request
to ``act_as_from_connection``; this is the only place the header is honoured.
Every check fails closed.
"""

import ipaddress

from starlette.requests import HTTPConnection

from api.db import db_client
from api.enums import OrganizationType, UserRole
from api.services.auth.depends import ActingInOrganization, ensure_account_active
from api.services.auth.session import auth_error

ACT_AS_HEADER = "X-Act-As-Org"
ACT_AS_WS_QUERY = "act_as_org"
WS = "WS"  # method key for WebSocket routes

# Route templates are matched without this prefix (api/app.py API_PREFIX).
_API_PREFIX = "/api/v1"

# Identity routes: the header is ignored there (the partner stays itself).
_IGNORED_PREFIXES = ("/auth/",)
_IGNORED_EXACT = {"/user/auth/user"}

_ALL = ("GET", "POST", "PUT", "PATCH", "DELETE")


def _routes(methods, *paths):
    return {(m, p) for p in paths for m in methods}


# Explicit allowlist of (method, route template). Anything not listed is
# denied, so a new route is never act-as enabled by accident. Campaign writes
# are allowed (owner decision D4, 2026-12-09) and spend the client's minutes.
# Never add: /billing, /plans, /user (keys, config), /organizations writes,
# calendar connections, integrations, /superuser, /partner, /email.
ACT_AS_ROUTES: frozenset[tuple[str, str]] = frozenset(
    # Agent builder: workflows, test chat, test runs, embed tokens.
    _routes(("POST",), "/workflow/create/definition", "/workflow/create/template",
            "/workflow/templates/duplicate", "/workflow/ambient-noise/upload-url")
    | _routes(("GET",), "/workflow/count", "/workflow/fetch", "/workflow/summary",
              "/workflow/fetch/{workflow_id}", "/workflow/{workflow_id}/versions",
              "/workflow/{workflow_id}/runs", "/workflow/{workflow_id}/runs/{run_id}",
              "/workflow/{workflow_id}/analytics", "/workflow/{workflow_id}/latency",
              "/workflow/{workflow_id}/report")
    | _routes(("POST",), "/workflow/{workflow_id}/validate", "/workflow/{workflow_id}/publish",
              "/workflow/{workflow_id}/create-draft", "/workflow/{workflow_id}/duplicate",
              "/workflow/{workflow_id}/runs")
    | _routes(("PUT",), "/workflow/{workflow_id}", "/workflow/{workflow_id}/status",
              "/workflow/{workflow_id}/folder")
    | _routes(("POST",), "/workflow/{workflow_id}/text-chat/sessions",
              "/workflow/{workflow_id}/text-chat/sessions/{run_id}/messages",
              "/workflow/{workflow_id}/text-chat/sessions/{run_id}/end",
              "/workflow/{workflow_id}/text-chat/sessions/{run_id}/rewind")
    | _routes(("GET",), "/workflow/{workflow_id}/text-chat/sessions/{run_id}")
    | _routes(("GET", "POST", "DELETE"), "/workflow/{workflow_id}/embed-token")
    # Tools, credentials, knowledge base, folders, recordings.
    | _routes(("GET", "POST"), "/tools/", "/credentials/", "/folder/",
              "/workflow-recordings/")
    | _routes(("GET", "PUT", "DELETE"), "/tools/{tool_uuid}", "/credentials/{credential_uuid}")
    | _routes(("POST",), "/tools/{tool_uuid}/mcp/refresh", "/tools/{tool_uuid}/test",
              "/tools/{tool_uuid}/unarchive")
    | _routes(("PUT", "DELETE"), "/folder/{folder_id}")
    | _routes(("POST",), "/knowledge-base/upload-url", "/knowledge-base/process-document",
              "/knowledge-base/search")
    | _routes(("GET",), "/knowledge-base/documents")
    | _routes(("GET", "DELETE"), "/knowledge-base/documents/{document_uuid}")
    | _routes(("POST",), "/workflow-recordings/upload-url", "/workflow-recordings/transcribe")
    | _routes(("DELETE",), "/workflow-recordings/{recording_id}")
    | _routes(("PATCH",), "/workflow-recordings/{id}")
    # Telephony: configs, trunks, numbers, test call.
    | _routes(("GET",), "/organizations/telephony-providers/metadata",
              "/organizations/telephony-config-warnings")
    | _routes(("GET", "POST"), "/organizations/telephony-configs",
              "/organizations/telephony-configs/{config_id}/trunks",
              "/organizations/telephony-configs/{config_id}/phone-numbers")
    | _routes(("GET", "PUT", "DELETE"), "/organizations/telephony-configs/{config_id}",
              "/organizations/telephony-configs/{config_id}/phone-numbers/{phone_number_id}")
    | _routes(("PUT", "DELETE"), "/organizations/telephony-configs/{config_id}/trunks/{trunk_id}")
    | _routes(("POST",), "/organizations/telephony-configs/{config_id}/set-default-outbound",
              "/organizations/telephony-configs/{config_id}/reactivate",
              "/organizations/telephony-configs/{config_id}/phone-numbers/{phone_number_id}/set-default-caller",
              "/telephony/initiate-call")
    # Uploads, playback, test calls in the browser.
    | _routes(("GET",), "/s3/signed-url", "/s3/file-metadata", "/turn/credentials",
              "/node-types", "/node-types/{name}")
    | _routes(("POST",), "/s3/presigned-upload-url")
    | {(WS, "/ws/signaling/{workflow_id}/{workflow_run_id}")}
    # Campaigns: full control (D4).
    | _routes(("GET",), "/campaign/", "/campaign/{campaign_id}",
              "/campaign/{campaign_id}/runs", "/campaign/{campaign_id}/progress",
              "/campaign/{campaign_id}/source-download-url", "/campaign/{campaign_id}/report",
              "/campaign/{campaign_id}/leads", "/campaign/{campaign_id}/analytics")
    | _routes(("POST",), "/campaign/create", "/campaign/{campaign_id}/start",
              "/campaign/{campaign_id}/pause", "/campaign/{campaign_id}/resume",
              "/campaign/{campaign_id}/redial", "/campaign/{campaign_id}/restart",
              "/campaign/{campaign_id}/leads", "/campaign/{campaign_id}/stop")
    | _routes(("PATCH",), "/campaign/{campaign_id}")
    # Read only: reports, dashboard, usage, model configuration, calendar.
    | _routes(("GET",), "/organizations/context", "/organizations/disposition-codes",
              "/organizations/preferences", "/organizations/campaign-defaults",
              "/organizations/model-configurations/v2",
              "/organizations/model-configurations/v2/defaults",
              "/organizations/model-configurations/v2/pricing",
              "/organizations/model-configurations/preferences",
              "/organizations/concurrent-calls", "/organizations/usage/current-period",
              "/organizations/usage/runs", "/organizations/usage/runs/report",
              "/organizations/usage/daily-breakdown", "/organizations/reports/daily",
              "/organizations/reports/workflows", "/organizations/reports/daily/runs",
              "/dashboard/overview", "/calendar/appointments",
              "/user/configurations/agent-voices", "/user/configurations/voices/{provider}")
)


def route_template(conn: HTTPConnection) -> str | None:
    """Matched route template without the API prefix, or None if unknown."""
    route = conn.scope.get("route")
    path = getattr(route, "path", None)
    if not isinstance(path, str):
        return None
    return path[len(_API_PREFIX):] if path.startswith(_API_PREFIX + "/") else path


def _not_allowed(message: str = "Acting as a client is not allowed here."):
    return auth_error(403, "act_as_not_allowed", message)


def _ip(conn: HTTPConnection | None) -> str | None:
    host = conn.client.host if conn is not None and conn.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:  # e.g. "testclient"; the column is INET
        return None


async def resolve_act_as(
    user,
    target_org_id: str,
    method: str,
    route_path: str | None,
    *,
    via_api_key: bool,
    conn: HTTPConnection | None = None,
):
    """Checks 1-6 of partner-design.md 3.2. Returns ActingInOrganization."""
    # 1. API keys (and MCP) stay bound to their own org.
    if via_api_key:
        raise _not_allowed("API keys cannot act as another organization.")

    # 2. An active partner admin whose home org is a partner org.
    if getattr(user, "is_superuser", False) or user.role != UserRole.PARTNER_ADMIN.value:
        raise _not_allowed("Only partner admins can act as a client.")
    await ensure_account_active(user)
    home_id = user.selected_organization_id
    home = await db_client.get_organization_by_id(home_id) if home_id else None
    if home is None or home.org_type != OrganizationType.PARTNER.value:
        raise _not_allowed("Only partner admins can act as a client.")

    # 3. Explicit allowlist.
    if route_path is None or (method, route_path) not in ACT_AS_ROUTES:
        raise _not_allowed()

    # 4. Target must be a customer org linked to this partner; anything else
    #    is indistinguishable from a missing org.
    try:
        target_id = int(target_org_id)
    except (TypeError, ValueError):
        target_id = None
    target = await db_client.get_organization_by_id(target_id) if target_id else None
    if (
        target is None
        or target.partner_org_id is None
        or target.partner_org_id != home.id
        or target.org_type != OrganizationType.CUSTOMER.value
    ):
        raise auth_error(404, "organization_not_found", "Organization not found.")
    if getattr(target, "is_active", True) is False:
        raise auth_error(403, "organization_disabled", "This client's organization is disabled.")

    # 5. Audit every mutating request before the handler runs (no bodies).
    if method != "GET":
        await db_client.write_admin_audit(
            actor_user_id=user.id,
            actor_role=UserRole.PARTNER_ADMIN.value,
            action="partner.act_as",
            target_type="organization",
            target_id=target.id,
            organization_id=target.id,
            after={
                "method": method,
                "route": route_path,
                "path": conn.url.path if conn is not None else None,
            },
            ip=_ip(conn),
            user_agent=conn.headers.get("user-agent") if conn is not None else None,
            request_id=conn.headers.get("x-request-id") if conn is not None else None,
        )

    # 6. Same user, scoped to the client org.
    acting = ActingInOrganization(user, target.id)
    acting.acting_partner_org_id = home.id
    acting.is_acting = True
    return acting


async def act_as_from_connection(user, conn: HTTPConnection, method: str, *, via_api_key: bool):
    """Apply act-as if the request asks for it; otherwise return ``user``."""
    if method == WS:
        raw = conn.query_params.get(ACT_AS_WS_QUERY)
    else:
        raw = conn.headers.get(ACT_AS_HEADER)
    if raw is None:
        return user
    path = route_template(conn)
    if path is not None and (path in _IGNORED_EXACT or path.startswith(_IGNORED_PREFIXES)):
        return user
    return await resolve_act_as(user, raw, method, path, via_api_key=via_api_key, conn=conn)
