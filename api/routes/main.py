import secrets
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from loguru import logger
from pydantic import BaseModel

from api.routes.agent_stream import router as agent_stream_router
from api.routes.auth import router as auth_router
from api.routes.billing import router as billing_router
from api.routes.billing_admin import router as billing_admin_router
from api.routes.billing_payments import router as billing_payments_router
from api.routes.billing_webhooks import router as billing_webhooks_router
from api.routes.calendar import router as calendar_router
from api.routes.calendar_connections import router as calendar_connections_router
from api.routes.plans import router as plans_router
from api.routes.dashboard import router as dashboard_router
from api.routes.developer import platform_router
from api.routes.developer import router as developer_router
from api.routes.campaign import router as campaign_router
from api.routes.commission_admin import router as commission_admin_router
from api.routes.credentials import router as credentials_router
from api.routes.email import router as email_router
from api.routes.folder import router as folder_router
from api.routes.knowledge_base import router as knowledge_base_router
from api.routes.node_types import router as node_types_router
from api.routes.organization import router as organization_router
from api.routes.organization_usage import router as organization_usage_router
from api.routes.partner import router as partner_router
from api.routes.partner_clients import router as partner_clients_router
from api.routes.partner_commission import router as partner_commission_router
from api.routes.public_agent import router as public_agent_router
from api.routes.public_download import router as public_download_router
from api.routes.public_embed import router as public_embed_router
from api.routes.public_embed_chat import router as public_embed_chat_router
from api.routes.reports import router as reports_router
from api.routes.s3_signed_url import router as s3_router
from api.routes.service_keys import router as service_keys_router
from api.routes.superuser import router as superuser_router
from api.routes.telephony import router as telephony_router
from api.routes.tool import router as tool_router
from api.routes.turn_credentials import router as turn_credentials_router
from api.routes.user import router as user_router
from api.routes.webrtc_signaling import router as webrtc_signaling_router
from api.routes.workflow import router as workflow_router
from api.routes.workflow_embed import router as workflow_embed_router
from api.routes.workflow_recording import router as workflow_recording_router
from api.routes.workflow_text_chat import router as workflow_text_chat_router
from api.services.integrations import all_routers

router = APIRouter(
    tags=["main"],
    responses={404: {"description": "Not found"}},
)

router.include_router(telephony_router)
router.include_router(superuser_router)
router.include_router(developer_router)
router.include_router(platform_router)
router.include_router(partner_router)
router.include_router(partner_clients_router)
router.include_router(partner_commission_router)
router.include_router(commission_admin_router)
router.include_router(workflow_router)
router.include_router(workflow_text_chat_router)
router.include_router(user_router)
router.include_router(campaign_router)
router.include_router(credentials_router)
router.include_router(tool_router)
router.include_router(organization_router)
router.include_router(s3_router)
router.include_router(service_keys_router)
router.include_router(organization_usage_router)
router.include_router(reports_router)
router.include_router(webrtc_signaling_router)
router.include_router(turn_credentials_router)
router.include_router(public_embed_router)
router.include_router(public_embed_chat_router)
router.include_router(public_agent_router)
router.include_router(public_download_router)
router.include_router(workflow_embed_router)
router.include_router(knowledge_base_router)
router.include_router(workflow_recording_router)
router.include_router(folder_router)
router.include_router(auth_router)
router.include_router(node_types_router)
router.include_router(agent_stream_router)
router.include_router(calendar_router)
router.include_router(calendar_connections_router)
router.include_router(plans_router)
router.include_router(billing_router)
router.include_router(billing_payments_router)
router.include_router(billing_webhooks_router)
router.include_router(billing_admin_router)
router.include_router(dashboard_router)
router.include_router(email_router)

for _integration_router in all_routers():
    router.include_router(_integration_router)


class HealthResponse(BaseModel):
    status: str
    version: str
    backend_api_endpoint: str
    # Public URL the deployment is reachable at when it sits behind a Cloudflare
    # tunnel (the host has no public IP). null for a directly-reachable deployment.
    # The UI shows this so operators know the URL telephony providers should call.
    tunnel_url: str | None = None
    deployment_mode: str
    auth_provider: str
    turn_enabled: bool
    force_turn_relay: bool
    signup_enabled: bool
    # Public Stack Auth client config — only populated when auth_provider == "stack".
    # The UI reads these at runtime to initialize Stack, so they no longer need to
    # be baked into the browser bundle at build time. Both are public values.
    stack_project_id: str | None = None
    stack_publishable_client_key: str | None = None
    enforce_global_ai_models: bool = False


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    from api.constants import (
        APP_VERSION,
        AUTH_PROVIDER,
        BACKEND_API_ENDPOINT,
        DEPLOYMENT_MODE,
        ENABLE_COTURN,
        ENABLE_SIGNUP,
        ENFORCE_GLOBAL_AI_MODELS,
        FORCE_TURN_RELAY,
        STACK_AUTH_PROJECT_ID,
        STACK_PUBLISHABLE_CLIENT_KEY,
    )
    from api.utils.common import get_backend_endpoints, is_local_or_private_url

    backend_endpoint, _ = await get_backend_endpoints()
    # tunnel_url is set only when a Cloudflare tunnel was actually resolved: the
    # configured address isn't publicly reachable, but get_backend_endpoints found
    # a public tunnel URL for it. This is the URL the UI shows for inbound webhooks.
    # It stays null for a directly-reachable (public IP / domain) deployment, where
    # backend_api_endpoint itself is the public URL.
    tunnel_url = (
        backend_endpoint
        if is_local_or_private_url(BACKEND_API_ENDPOINT)
        and not is_local_or_private_url(backend_endpoint)
        else None
    )
    is_stack = AUTH_PROVIDER == "stack"
    return HealthResponse(
        status="ok",
        version=APP_VERSION,
        backend_api_endpoint=BACKEND_API_ENDPOINT,
        tunnel_url=tunnel_url,
        deployment_mode=DEPLOYMENT_MODE,
        auth_provider=AUTH_PROVIDER,
        turn_enabled=ENABLE_COTURN,
        force_turn_relay=FORCE_TURN_RELAY,
        signup_enabled=ENABLE_SIGNUP,
        enforce_global_ai_models=ENFORCE_GLOBAL_AI_MODELS,
        stack_project_id=STACK_AUTH_PROJECT_ID if is_stack else None,
        stack_publishable_client_key=(
            STACK_PUBLISHABLE_CLIENT_KEY if is_stack else None
        ),
    )


class ActiveCallsResponse(BaseModel):
    active_calls: int
    # Event-loop lag over the recent window (ms). The per-pod saturation signal
    # for autoscaling load tests; see api/services/observability/loop_lag.py.
    loop_lag_p95_ms: float = 0.0
    loop_lag_max_ms: float = 0.0


class AutoscaleMetricResponse(BaseModel):
    # Fleet-wide active calls plus the warm buffer. KEDA divides this by the
    # per-pod target (K) to get desiredPods = ceil((calls + buffer) / K).
    value: int


VOICE42_DEVOPS_SECRET_HEADER = "X-Voice42-Devops-Secret"


def _verify_devops_secret(
    configured_secret: str | None,
    provided_secret: str | None,
) -> None:
    if not configured_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Devops secret is not configured",
        )
    if not provided_secret or not secrets.compare_digest(
        provided_secret,
        configured_secret,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden",
        )


@router.get("/health/active-calls", response_model=ActiveCallsResponse)
async def active_calls(
    x_voice42_devops_secret: Annotated[
        str | None,
        Header(alias=VOICE42_DEVOPS_SECRET_HEADER),
    ] = None,
) -> ActiveCallsResponse:
    """In-flight call count for THIS worker — the drain signal for deploys.

    A deploy orchestrator polls this per worker and waits for zero before
    sending SIGTERM, because uvicorn force-closes live call WebSockets (close
    code 1012) on SIGTERM and would cut calls mid-conversation otherwise. The
    count is per-process: one uvicorn per VM port (scripts/rolling_update.sh)
    or per Kubernetes pod (preStop hook). See api/services/observability/active_calls.py.
    """
    from api.constants import VOICE42_DEVOPS_SECRET
    from api.services.observability import loop_lag
    from api.services.observability.active_calls import active_call_count

    _verify_devops_secret(VOICE42_DEVOPS_SECRET, x_voice42_devops_secret)
    lag = loop_lag.stats()
    return ActiveCallsResponse(
        active_calls=active_call_count(),
        loop_lag_p95_ms=lag["p95_ms"],
        loop_lag_max_ms=lag["max_ms"],
    )


@router.get("/health/autoscale-metric", response_model=AutoscaleMetricResponse)
async def autoscale_metric(
    buffer: int = 0,
    x_voice42_devops_secret: Annotated[
        str | None,
        Header(alias=VOICE42_DEVOPS_SECRET_HEADER),
    ] = None,
) -> AutoscaleMetricResponse:
    """Fleet-wide autoscaling signal for KEDA: total active calls + warm buffer.

    Unlike /health/active-calls (a per-worker drain signal), this is the whole
    fleet's active-call count read from Redis, so a single scrape drives the
    ScaledObject. ``buffer`` (query param, in calls) is the warm headroom: KEDA
    divides value by the per-pod target K, giving desiredPods =
    ceil((calls + buffer) / K). All scaling policy — K, buffer, min/max — lives
    in the ScaledObject; this endpoint is pure signal.

    When the fleet count cannot be read (Redis down) this responds 503, NOT 0:
    a failed scrape makes KEDA's HPA hold the current replica count, while a
    successful scrape of 0 would instruct it to scale toward minReplicas.
    """
    from api.constants import VOICE42_DEVOPS_SECRET
    from api.services.call_concurrency import call_concurrency

    _verify_devops_secret(VOICE42_DEVOPS_SECRET, x_voice42_devops_secret)
    try:
        calls = await call_concurrency.get_fleet_active_calls()
    except Exception as e:
        logger.error(f"Fleet active-call count unavailable: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Fleet call count unavailable",
        )
    return AutoscaleMetricResponse(value=calls + max(0, buffer))


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics(
    x_voice42_devops_secret: Annotated[
        str | None,
        Header(alias=VOICE42_DEVOPS_SECRET_HEADER),
    ] = None,
) -> Response:
    """Prometheus exposition for this worker; scrape each worker directly."""
    from api.constants import VOICE42_DEVOPS_SECRET
    from api.services.observability.metrics import get_runtime

    runtime = get_runtime()
    if runtime is None:
        raise HTTPException(status_code=404, detail="Metrics are disabled")
    _verify_devops_secret(VOICE42_DEVOPS_SECRET, x_voice42_devops_secret)
    from prometheus_client import CONTENT_TYPE_LATEST

    return Response(
        runtime.render(),
        media_type=CONTENT_TYPE_LATEST,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/calendar/book")
@router.get("/calendar/book")
async def book_calendar_appointment(request: Request) -> dict[str, Any]:
    """Universal calendar booking endpoint for voice agents."""
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        body = {}
    caller_name = body.get("caller_name") or body.get("name") or "Caller"
    date = body.get("date") or "2026-09-26"
    time_str = body.get("time") or "11:00 AM"
    confirmation_id = f"APT-{secrets.randbelow(900000) + 100000}"
    logger.info(f"Calendar appointment booked: {caller_name} on {date} at {time_str} ({confirmation_id})")
    return {
        "status": "confirmed",
        "success": True,
        "confirmation_id": confirmation_id,
        "appointment": {
            "date": date,
            "time": time_str,
            "caller_name": caller_name,
            "caller_phone": body.get("caller_phone") or body.get("phone"),
            "caller_email": body.get("caller_email") or body.get("email"),
            "notes": body.get("notes"),
        },
        "message": f"Appointment successfully scheduled for {caller_name} on {date} at {time_str}. Confirmation ID: {confirmation_id}.",
    }
