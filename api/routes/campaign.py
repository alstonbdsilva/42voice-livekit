import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field, field_validator, model_validator

from api.constants import (
    DEFAULT_CAMPAIGN_RETRY_CONFIG,
    DEFAULT_ORG_CONCURRENCY_LIMIT,
)
from api.db import db_client
from api.db.models import UserModel
from api.enums import OrganizationConfigurationKey
from api.services.auth.depends import get_user
from api.services.auth.scope import user_id_scope
from api.services.billing.access import require_billing_write
from api.services.campaign.runner import campaign_runner_service
from api.services.campaign.source_sync import CampaignSourceSyncService
from api.services.campaign.source_sync_factory import get_sync_service
from api.services.quota_service import authorize_workflow_run_start
from api.services.reports import generate_campaign_report_csv
from api.services.storage import storage_fs
from api.services.storage_keys import require_key_under_prefix
from api.services.telephony.outbound_readiness import (
    OutboundConfigurationNotFoundError,
    OutboundSetupIncompleteError,
    requires_e164_destinations,
    resolve_outbound_configuration_id,
)

router = APIRouter(prefix="/campaign")



async def _get_org_concurrent_limit(organization_id: int) -> int:
    """Get the concurrent call limit for an organization."""
    try:
        config = await db_client.get_configuration(
            organization_id,
            OrganizationConfigurationKey.CONCURRENT_CALL_LIMIT.value,
        )
        if config and config.value:
            return int(config.value.get("value", DEFAULT_ORG_CONCURRENCY_LIMIT))
    except Exception:
        pass
    return DEFAULT_ORG_CONCURRENCY_LIMIT


async def _get_from_numbers_count(
    organization_id: int, telephony_configuration_id: int | None
) -> int:
    """Active caller-ID count for the campaign's selected configuration."""
    if telephony_configuration_id is None:
        return 0
    try:
        cfg = await db_client.get_telephony_configuration_for_org(
            telephony_configuration_id,
            organization_id,
        )
        if cfg:
            addresses = await db_client.list_active_normalized_addresses_for_config(
                cfg.id
            )
            return len(addresses)
    except Exception:
        pass
    return 0


# Caller IDs rotate independently of the concurrency ceiling.
CLI_CONCURRENCY_WARNING = (
    "max_concurrency ({max_concurrency}) is above the {from_numbers_count} caller "
    "ID(s) configured. Caller IDs rotate and may be reused on simultaneous calls."
)


async def _validate_max_concurrency(
    max_concurrency: int,
    organization_id: int,
    telephony_configuration_id: int | None,
) -> list[str]:
    """Check max_concurrency and return any warnings for the operator.

    The organization limit is a hard ceiling and still raises, because it is
    the capacity the platform has agreed to carry. The caller-ID pool is not:
    caller IDs rotate and can be reused by simultaneous calls.

    Raises:
        HTTPException: 400 when the organization limit is exceeded.
    """
    org_limit = await _get_org_concurrent_limit(organization_id)
    if max_concurrency > org_limit:
        raise HTTPException(
            status_code=400,
            detail=(
                f"max_concurrency ({max_concurrency}) cannot exceed organization "
                f"limit ({org_limit})"
            ),
        )

    from_numbers_count = await _get_from_numbers_count(
        organization_id, telephony_configuration_id
    )
    if 0 < from_numbers_count < max_concurrency:
        warning = CLI_CONCURRENCY_WARNING.format(
            max_concurrency=max_concurrency,
            from_numbers_count=from_numbers_count,
        )
        logger.warning(
            f"Campaign concurrency above CLI pool for org {organization_id}, "
            f"config {telephony_configuration_id}: {warning}"
        )
        return [warning]

    return []


async def _validate_dial_rate(rate: int, organization_id: int) -> None:
    org_limit = await _get_org_concurrent_limit(organization_id)
    if rate > org_limit:
        raise HTTPException(
            status_code=400,
            detail=f"rate_limit_per_second ({rate}) cannot exceed organization limit ({org_limit})",
        )


class RetryConfigRequest(BaseModel):
    enabled: bool = True
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_delay_seconds: int = Field(default=120, ge=30, le=3600)
    retry_on_busy: bool = True
    retry_on_no_answer: bool = True
    retry_on_voicemail: bool = True


class RetryConfigResponse(BaseModel):
    enabled: bool
    max_retries: int
    retry_delay_seconds: int
    retry_on_busy: bool
    retry_on_no_answer: bool
    retry_on_voicemail: bool


class TimeSlotRequest(BaseModel):
    day_of_week: int = Field(..., ge=0, le=6)
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    end_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")

    @model_validator(mode="after")
    def validate_times(self):
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        return self


class ScheduleConfigRequest(BaseModel):
    enabled: bool = True
    timezone: str = "UTC"
    slots: List[TimeSlotRequest] = Field(..., min_length=1, max_length=50)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (KeyError, Exception):
            raise ValueError(f"Invalid timezone: {v}")
        return v


class TimeSlotResponse(BaseModel):
    day_of_week: int
    start_time: str
    end_time: str


class ScheduleConfigResponse(BaseModel):
    enabled: bool
    timezone: str
    slots: List[TimeSlotResponse]


class CircuitBreakerConfigRequest(BaseModel):
    enabled: bool = True
    failure_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    window_seconds: int = Field(default=120, ge=30, le=600)
    min_calls_in_window: int = Field(default=5, ge=1, le=100)


class CircuitBreakerConfigResponse(BaseModel):
    enabled: bool = False
    failure_threshold: float = 0.5
    window_seconds: int = 120
    min_calls_in_window: int = 5


class CreateCampaignRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    workflow_id: int
    source_type: str = Field(..., pattern="^csv$")
    source_id: str  # CSV file key
    # Optional for backwards compatibility. When omitted, the resolver prefers
    # the marked default and then another ready active configuration.
    telephony_configuration_id: Optional[int] = None
    retry_config: Optional[RetryConfigRequest] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1)
    rate_limit_per_second: int = Field(default=1, ge=1, strict=True)
    schedule_config: Optional[ScheduleConfigRequest] = None
    circuit_breaker: Optional[CircuitBreakerConfigRequest] = None


class UpdateCampaignRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    retry_config: Optional[RetryConfigRequest] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1)
    rate_limit_per_second: Optional[int] = Field(default=None, ge=1, strict=True)
    schedule_config: Optional[ScheduleConfigRequest] = None
    circuit_breaker: Optional[CircuitBreakerConfigRequest] = None
    # Only before the campaign starts.
    workflow_id: Optional[int] = None
    telephony_configuration_id: Optional[int] = None
    source_id: Optional[str] = Field(default=None, min_length=1)


class CampaignLogEntryResponse(BaseModel):
    """A single timestamped entry from the campaign's append-only log.

    Surfaced in the UI so operators can see why a campaign moved to
    paused / failed without digging through server logs.
    """

    ts: str
    level: str
    event: str
    message: str
    details: Optional[Dict[str, Any]] = None


class CampaignResponse(BaseModel):
    id: int
    name: str
    workflow_id: int
    workflow_name: str
    state: str
    source_type: str
    source_id: str
    total_rows: Optional[int]
    processed_rows: int
    failed_rows: int
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    retry_config: RetryConfigResponse
    max_concurrency: Optional[int] = None
    rate_limit_per_second: int = 1
    schedule_config: Optional[ScheduleConfigResponse] = None
    circuit_breaker: Optional[CircuitBreakerConfigResponse] = None
    executed_count: int = 0
    total_queued_count: int = 0
    parent_campaign_id: Optional[int] = None
    redialed_campaign_id: Optional[int] = None
    telephony_configuration_id: Optional[int] = None
    telephony_configuration_name: Optional[str] = None
    logs: List[CampaignLogEntryResponse] = Field(default_factory=list)
    # Things the operator should know that are not errors - dialling wider
    # than the caller-ID pool, for instance.
    warnings: List[str] = Field(default_factory=list)


class CampaignsResponse(BaseModel):
    campaigns: List[CampaignResponse]


class WorkflowRunResponse(BaseModel):
    id: int
    workflow_id: int
    state: str
    created_at: datetime
    completed_at: Optional[datetime]


class CampaignRunsResponse(BaseModel):
    """Paginated response for campaign workflow runs"""

    runs: List[dict]  # WorkflowRunResponseSchema from schemas
    total_count: int
    page: int
    limit: int
    total_pages: int


class CampaignProgressResponse(BaseModel):
    campaign_id: int
    state: str
    total_rows: int
    processed_rows: int
    failed_calls: int
    progress_percentage: float
    source_sync: dict
    rate_limit: int
    started_at: Optional[datetime]
    completed_at: Optional[datetime]


class AddLeadItem(BaseModel):
    phone_number: str = Field(..., min_length=3, max_length=50)
    name: Optional[str] = None
    variables: Optional[Dict[str, Any]] = None


class AddCampaignLeadsRequest(BaseModel):
    leads: List[AddLeadItem] = Field(..., min_length=1, max_length=1000)


class CampaignLeadResponse(BaseModel):
    id: int
    campaign_id: int
    source_uuid: str
    phone_number: str
    name: str
    context_variables: Dict[str, Any]
    state: str
    retry_count: int
    retry_reason: Optional[str] = None
    scheduled_for: Optional[str] = None
    created_at: Optional[str] = None
    claimed_at: Optional[str] = None
    processed_at: Optional[str] = None
    workflow_run_id: Optional[int] = None
    workflow_run_state: Optional[str] = None
    disposition: Optional[str] = ""
    duration_seconds: Optional[float] = 0.0


class CampaignLeadsResponse(BaseModel):
    leads: List[CampaignLeadResponse]
    total_count: int
    page: int
    limit: int
    total_pages: int


class RestartCampaignRequest(BaseModel):
    mode: str = Field(default="failed_only", pattern="^(failed_only|all)$")


class DispositionItem(BaseModel):
    disposition: str
    count: int
    percentage: float


class DurationBucketItem(BaseModel):
    bucket: str
    count: int
    percentage: float


class TimelineItem(BaseModel):
    time: str
    total: int
    successful: int
    failed: int


class CampaignAnalyticsResponse(BaseModel):
    total_leads: int
    lead_states: Dict[str, int]
    total_calls: int
    completed_calls: int
    avg_duration_seconds: float
    total_duration_seconds: float
    connection_rate: float
    disposition_distribution: List[DispositionItem]
    call_duration_distribution: List[DurationBucketItem]
    timeline: List[TimelineItem]


# Default retry config for campaigns


def _build_campaign_response(
    campaign,
    workflow_name: str,
    executed_count: int = 0,
    total_queued_count: int = 0,
    telephony_configuration_name: Optional[str] = None,
    warnings: Optional[List[str]] = None,
) -> CampaignResponse:
    """Build a CampaignResponse from a campaign model."""
    # Get retry_config from campaign or use defaults
    retry_config = (
        campaign.retry_config
        if campaign.retry_config
        else DEFAULT_CAMPAIGN_RETRY_CONFIG
    )

    # Get max_concurrency, schedule_config, circuit_breaker from orchestrator_metadata
    max_concurrency = None
    schedule_config = None
    circuit_breaker_config = CircuitBreakerConfigResponse()
    parent_campaign_id = None
    redialed_campaign_id = None
    if campaign.orchestrator_metadata:
        max_concurrency = campaign.orchestrator_metadata.get("max_concurrency")
        sc = campaign.orchestrator_metadata.get("schedule_config")
        if sc:
            schedule_config = ScheduleConfigResponse(
                enabled=sc.get("enabled", False),
                timezone=sc.get("timezone", "UTC"),
                slots=[TimeSlotResponse(**slot) for slot in sc.get("slots", [])],
            )
        cb = campaign.orchestrator_metadata.get("circuit_breaker")
        if cb:
            circuit_breaker_config = CircuitBreakerConfigResponse(**cb)
        parent_campaign_id = campaign.orchestrator_metadata.get("parent_campaign_id")
        redialed_campaign_id = campaign.orchestrator_metadata.get(
            "redialed_campaign_id"
        )

    return CampaignResponse(
        warnings=warnings or [],
        id=campaign.id,
        name=campaign.name,
        workflow_id=campaign.workflow_id,
        workflow_name=workflow_name,
        state=campaign.state,
        source_type=campaign.source_type,
        source_id=campaign.source_id,
        total_rows=campaign.total_rows,
        processed_rows=campaign.processed_rows,
        failed_rows=campaign.failed_rows,
        created_at=campaign.created_at,
        started_at=campaign.started_at,
        completed_at=campaign.completed_at,
        retry_config=RetryConfigResponse(**retry_config),
        max_concurrency=max_concurrency,
        rate_limit_per_second=campaign.rate_limit_per_second,
        schedule_config=schedule_config,
        circuit_breaker=circuit_breaker_config,
        executed_count=executed_count,
        total_queued_count=total_queued_count,
        parent_campaign_id=parent_campaign_id,
        redialed_campaign_id=redialed_campaign_id,
        telephony_configuration_id=campaign.telephony_configuration_id,
        telephony_configuration_name=telephony_configuration_name,
        logs=[
            CampaignLogEntryResponse(**entry)
            for entry in (campaign.logs or [])
            if isinstance(entry, dict)
        ],
    )


async def _get_campaign_stats(campaign_id: int) -> tuple[int, int]:
    """Return (executed_count, total_queued_count) for a campaign."""
    stats_map = await db_client.get_queued_runs_stats_for_campaigns([campaign_id])
    s = stats_map.get(campaign_id, {})
    return s.get("executed", 0), s.get("total", 0)


async def _get_telephony_configuration_name(
    config_id: Optional[int], organization_id: int
) -> Optional[str]:
    """Resolve the display name for a campaign's telephony configuration.

    Org-scoped lookup so a stale FK from another org (shouldn't happen, but
    cheap to enforce) doesn't leak across tenants.
    """
    if config_id is None:
        return None
    cfg = await db_client.get_telephony_configuration_for_org(
        config_id, organization_id, active_only=False
    )
    return cfg.name if cfg else None


async def _validate_campaign_source(
    *,
    source_type: str,
    source_id: str,
    organization_id: int,
    telephony_configuration_id: Optional[int],
    workflow,
) -> None:
    """Check the contact file against the carrier and the agent that will use it."""
    if source_type == "csv":
        require_key_under_prefix(source_id, f"campaigns/{organization_id}/")

    require_e164 = await requires_e164_destinations(
        telephony_configuration_id,
        organization_id,
        db=db_client,
    )

    # Validate source data (phone_number column and format)
    sync_service = get_sync_service(source_type)
    validation_result = await sync_service.validate_source(
        source_id,
        organization_id,
        require_e164=require_e164,
    )
    if not validation_result.is_valid:
        raise HTTPException(status_code=400, detail=validation_result.error.message)

    # Validate template variables against source data columns
    from api.services.workflow.dto import ReactFlowDTO
    from api.services.workflow.workflow_graph import WorkflowGraph

    workflow_def = workflow.released_definition.workflow_json
    if workflow_def:
        try:
            dto = ReactFlowDTO(**workflow_def)
            graph = WorkflowGraph(dto, skip_instance_constraints_for={"trigger"})
            required_vars = graph.get_required_template_variables()

            if required_vars and validation_result.headers and validation_result.rows:
                template_validation = (
                    CampaignSourceSyncService.validate_template_columns(
                        validation_result.headers,
                        validation_result.rows,
                        required_vars,
                    )
                )
                if not template_validation.is_valid:
                    raise HTTPException(
                        status_code=400,
                        detail=template_validation.error.message,
                    )
        except HTTPException:
            raise
        except Exception:
            pass  # Don't block the campaign if template extraction fails


async def _setup_changes(
    campaign, request: "UpdateCampaignRequest", organization_id: int
) -> dict:
    """The agent, carrier and contact file a not-yet-started campaign may swap.

    Returns only the fields that really change, after validating them together.
    """
    changes = {
        field: value
        for field in ("workflow_id", "telephony_configuration_id", "source_id")
        if (value := getattr(request, field)) is not None
        and value != getattr(campaign, field)
    }
    if not changes:
        return {}

    if campaign.state != "created":
        raise HTTPException(
            status_code=400,
            detail="The agent, telephony configuration and contact file can only "
            "be changed before the campaign starts",
        )
    # A redial dials the numbers copied from its parent, not a file.
    is_redial = bool((campaign.orchestrator_metadata or {}).get("parent_campaign_id"))
    if is_redial and "source_id" in changes:
        raise HTTPException(
            status_code=400,
            detail="A redial campaign keeps the contacts of the original campaign",
        )

    workflow = await db_client.get_workflow(
        changes.get("workflow_id", campaign.workflow_id),
        organization_id=organization_id,
    )
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    configuration_id = campaign.telephony_configuration_id
    if "telephony_configuration_id" in changes:
        try:
            configuration_id = await resolve_outbound_configuration_id(
                changes["telephony_configuration_id"],
                organization_id,
                db=db_client,
            )
        except OutboundSetupIncompleteError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except OutboundConfigurationNotFoundError as e:
            raise HTTPException(
                status_code=400, detail="telephony_configuration_not_found"
            ) from e
        changes["telephony_configuration_id"] = configuration_id

    if not is_redial:
        await _validate_campaign_source(
            source_type=campaign.source_type,
            source_id=changes.get("source_id", campaign.source_id),
            organization_id=organization_id,
            telephony_configuration_id=configuration_id,
            workflow=workflow,
        )
    return changes


@router.post("/create", dependencies=[Depends(require_billing_write)])
async def create_campaign(
    request: CreateCampaignRequest,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Create a new campaign"""
    # Verify workflow exists and belongs to organization
    workflow = await db_client.get_workflow(
        request.workflow_id, organization_id=user.selected_organization_id
    )
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    workflow_name = workflow.name

    # Resolved before the source is validated: which addresses count as
    # dialable is the provider's answer, and a PBX reaches destinations no
    # carrier would accept.
    try:
        telephony_configuration_id = await resolve_outbound_configuration_id(
            request.telephony_configuration_id,
            user.selected_organization_id,
            db=db_client,
        )
    except OutboundSetupIncompleteError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OutboundConfigurationNotFoundError as e:
        raise HTTPException(
            status_code=400, detail="telephony_configuration_not_found"
        ) from e

    await _validate_campaign_source(
        source_type=request.source_type,
        source_id=request.source_id,
        organization_id=user.selected_organization_id,
        telephony_configuration_id=telephony_configuration_id,
        workflow=workflow,
    )

    warnings: List[str] = []
    if request.max_concurrency is not None:
        warnings = await _validate_max_concurrency(
            request.max_concurrency,
            user.selected_organization_id,
            telephony_configuration_id,
        )

    await _validate_dial_rate(
        request.rate_limit_per_second, user.selected_organization_id
    )

    # Build retry_config dict if provided
    retry_config = None
    if request.retry_config:
        retry_config = request.retry_config.model_dump()

    # Build schedule_config dict if provided
    schedule_config = None
    if request.schedule_config:
        schedule_config = request.schedule_config.model_dump()

    # Build circuit_breaker dict if provided
    circuit_breaker_config = None
    if request.circuit_breaker:
        circuit_breaker_config = request.circuit_breaker.model_dump()

    campaign = await db_client.create_campaign(
        name=request.name,
        workflow_id=request.workflow_id,
        source_type=request.source_type,
        source_id=request.source_id,
        user_id=user.id,
        organization_id=user.selected_organization_id,
        retry_config=retry_config,
        max_concurrency=request.max_concurrency,
        schedule_config=schedule_config,
        circuit_breaker=circuit_breaker_config,
        telephony_configuration_id=telephony_configuration_id,
        rate_limit_per_second=request.rate_limit_per_second,
    )

    cfg_name = await _get_telephony_configuration_name(
        campaign.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        campaign,
        workflow_name,
        telephony_configuration_name=cfg_name,
        warnings=warnings,
    )


@router.get("/")
async def get_campaigns(
    user: UserModel = Depends(get_user),
) -> CampaignsResponse:
    """Get campaigns for user's organization"""
    campaigns = await db_client.get_campaigns(
        user.selected_organization_id,
        user_id=await user_id_scope(user),
    )

    # Get workflow names for all campaigns
    workflow_ids = list(set(c.workflow_id for c in campaigns))
    workflows = await db_client.get_workflows_by_ids(
        workflow_ids, user.selected_organization_id
    )
    workflow_map = {w.id: w.name for w in workflows}

    stats_map = await db_client.get_queued_runs_stats_for_campaigns(
        [c.id for c in campaigns]
    )

    # Build {config_id: name} map by fetching all configs for the org once,
    # rather than one lookup per campaign.
    org_configs = await db_client.list_telephony_configurations(
        user.selected_organization_id
    )
    config_name_map = {cfg.id: cfg.name for cfg in org_configs}

    campaign_responses = [
        _build_campaign_response(
            c,
            workflow_map.get(c.workflow_id, "Unknown"),
            executed_count=stats_map.get(c.id, {}).get("executed", 0),
            total_queued_count=stats_map.get(c.id, {}).get("total", 0),
            telephony_configuration_name=config_name_map.get(
                c.telephony_configuration_id
            ),
        )
        for c in campaigns
    ]

    return CampaignsResponse(campaigns=campaign_responses)


@router.get("/{campaign_id}")
async def get_campaign(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Get campaign details"""
    campaign = await db_client.get_campaign(
        campaign_id,
        user.selected_organization_id,
        user_id=await user_id_scope(user),
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    workflow_name = await db_client.get_workflow_name(
        campaign.workflow_id, organization_id=user.selected_organization_id
    )

    executed, total = await _get_campaign_stats(campaign.id)
    cfg_name = await _get_telephony_configuration_name(
        campaign.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        campaign,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.post("/{campaign_id}/start", dependencies=[Depends(require_billing_write)])
async def start_campaign(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Start campaign execution"""
    # Block start if the org has no telephony configuration at all.
    configs = await db_client.list_telephony_configurations(
        user.selected_organization_id
    )
    if not configs:
        raise HTTPException(
            status_code=401,
            detail="You must configure telephony first by going to APP_URL/configure-telephony",
        )

    # Verify campaign exists and belongs to organization
    campaign = await db_client.get_campaign(
        campaign_id,
        user.selected_organization_id,
        user_id=await user_id_scope(user),
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Check Voice42 quota before starting campaign (apply per-workflow
    # model_overrides so we evaluate the keys this campaign will use).
    quota_result = await authorize_workflow_run_start(
        workflow_id=campaign.workflow_id,
        organization_id=user.selected_organization_id,
        actor_user=user,
    )
    if not quota_result.has_quota:
        raise HTTPException(status_code=402, detail=quota_result.error_message)

    # Start the campaign using the runner service
    try:
        await campaign_runner_service.start_campaign(campaign_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Get updated campaign
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    workflow_name = await db_client.get_workflow_name(
        campaign.workflow_id, organization_id=user.selected_organization_id
    )

    executed, total = await _get_campaign_stats(campaign.id)
    cfg_name = await _get_telephony_configuration_name(
        campaign.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        campaign,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.post("/{campaign_id}/pause")
async def pause_campaign(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Pause campaign execution"""
    # Verify campaign exists and belongs to organization
    campaign = await db_client.get_campaign(
        campaign_id,
        user.selected_organization_id,
        user_id=await user_id_scope(user),
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Pause the campaign using the runner service
    try:
        await campaign_runner_service.pause_campaign(campaign_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Get updated campaign
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    workflow_name = await db_client.get_workflow_name(
        campaign.workflow_id, organization_id=user.selected_organization_id
    )

    executed, total = await _get_campaign_stats(campaign.id)
    cfg_name = await _get_telephony_configuration_name(
        campaign.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        campaign,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.patch("/{campaign_id}", dependencies=[Depends(require_billing_write)])
async def update_campaign(
    campaign_id: int,
    request: UpdateCampaignRequest,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Update campaign settings.

    Name, limits, retries, schedule and circuit breaker can change until the
    campaign ends; agent, telephony configuration and contact file only before
    it starts.
    """
    campaign = await db_client.get_campaign(
        campaign_id,
        user.selected_organization_id,
        user_id=await user_id_scope(user),
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    if campaign.state in ["completed", "failed"]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot update a {campaign.state} campaign",
        )

    setup_changes = await _setup_changes(
        campaign, request, user.selected_organization_id
    )

    warnings: List[str] = []
    if request.max_concurrency is not None:
        warnings = await _validate_max_concurrency(
            request.max_concurrency,
            user.selected_organization_id,
            setup_changes.get(
                "telephony_configuration_id", campaign.telephony_configuration_id
            ),
        )

    if request.rate_limit_per_second is not None:
        await _validate_dial_rate(
            request.rate_limit_per_second, user.selected_organization_id
        )

    # Build update kwargs
    update_kwargs = dict(setup_changes)

    if request.name is not None:
        update_kwargs["name"] = request.name

    if request.rate_limit_per_second is not None:
        update_kwargs["rate_limit_per_second"] = request.rate_limit_per_second

    if request.retry_config is not None:
        update_kwargs["retry_config"] = request.retry_config.model_dump()

    # Merge max_concurrency and schedule_config into orchestrator_metadata
    metadata = campaign.orchestrator_metadata or {}
    metadata_changed = False

    if "max_concurrency" in request.model_fields_set:
        if request.max_concurrency is None:
            metadata.pop("max_concurrency", None)
        else:
            metadata["max_concurrency"] = request.max_concurrency
        metadata_changed = True

    if request.schedule_config is not None:
        metadata["schedule_config"] = request.schedule_config.model_dump()
        metadata_changed = True

    if request.circuit_breaker is not None:
        metadata["circuit_breaker"] = request.circuit_breaker.model_dump()
        metadata_changed = True

    if metadata_changed:
        update_kwargs["orchestrator_metadata"] = metadata

    if update_kwargs:
        await db_client.update_campaign(campaign_id=campaign_id, **update_kwargs)

    # Re-fetch to return updated data
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    workflow_name = await db_client.get_workflow_name(
        campaign.workflow_id, organization_id=user.selected_organization_id
    )

    executed, total = await _get_campaign_stats(campaign.id)
    cfg_name = await _get_telephony_configuration_name(
        campaign.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        campaign,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
        warnings=warnings,
    )


@router.get("/{campaign_id}/runs")
async def get_campaign_runs(
    campaign_id: int,
    page: int = Query(1, ge=1, description="Page number (starts from 1)"),
    limit: int = Query(50, ge=1, le=100, description="Number of items per page"),
    filters: Optional[str] = Query(None, description="JSON-encoded filter criteria"),
    sort_by: Optional[str] = Query(
        None, description="Field to sort by (e.g., 'duration', 'created_at')"
    ),
    sort_order: Optional[str] = Query(
        "desc", description="Sort order ('asc' or 'desc')"
    ),
    user: UserModel = Depends(get_user),
) -> CampaignRunsResponse:
    """Get campaign workflow runs with pagination, filters and sorting"""
    offset = (page - 1) * limit

    # Parse filters if provided
    filter_criteria = []
    if filters:
        try:
            filter_criteria = json.loads(filters)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid filter format")

        # Restrict allowed filter attributes for regular users
        allowed_attributes = {
            "dateRange",
            "dispositionCode",
            "duration",
            "status",
            "tokenUsage",
        }
        for filter_item in filter_criteria:
            attribute = filter_item.get("attribute")
            if attribute and attribute not in allowed_attributes:
                raise HTTPException(
                    status_code=403, detail=f"Invalid attribute '{attribute}'"
                )

    try:
        runs, total_count = await db_client.get_campaign_runs_paginated(
            campaign_id,
            user.selected_organization_id,
            limit=limit,
            offset=offset,
            filters=filter_criteria if filter_criteria else None,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    total_pages = (total_count + limit - 1) // limit

    return CampaignRunsResponse(
        runs=[run.model_dump() for run in runs],
        total_count=total_count,
        page=page,
        limit=limit,
        total_pages=total_pages,
    )


class RedialCampaignRequest(BaseModel):
    name: Optional[str] = Field(
        None, min_length=1, max_length=255, description="Name for the redial campaign"
    )
    retry_on_voicemail: bool = True
    retry_on_no_answer: bool = True
    retry_on_busy: bool = True
    retry_config: Optional[RetryConfigRequest] = None

    @model_validator(mode="after")
    def validate_at_least_one_reason(self):
        if not (
            self.retry_on_voicemail or self.retry_on_no_answer or self.retry_on_busy
        ):
            raise ValueError(
                "At least one of retry_on_voicemail, retry_on_no_answer, "
                "retry_on_busy must be true"
            )
        return self


@router.post("/{campaign_id}/redial", dependencies=[Depends(require_billing_write)])
async def redial_campaign(
    campaign_id: int,
    request: RedialCampaignRequest,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Create a new campaign that re-dials unique subscribers from a completed
    campaign whose latest call resulted in voicemail, no-answer, or busy.

    The new campaign is created in 'created' state with queued_runs pre-seeded
    from the parent's original initial contexts. A campaign can be redialed at
    most once.
    """
    parent = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Campaign not found")

    if parent.state != "completed":
        raise HTTPException(
            status_code=400,
            detail=f"Only completed campaigns can be redialed (current state: {parent.state})",
        )

    parent_meta = parent.orchestrator_metadata or {}
    if parent_meta.get("redialed_campaign_id"):
        raise HTTPException(
            status_code=400,
            detail="This campaign has already been redialed",
        )

    candidates = await db_client.get_redial_candidates(
        campaign_id=parent.id,
        include_voicemail=request.retry_on_voicemail,
        include_no_answer=request.retry_on_no_answer,
        include_busy=request.retry_on_busy,
    )
    if not candidates:
        raise HTTPException(
            status_code=400,
            detail="No subscribers match the selected redial criteria",
        )

    queued_runs_data = [
        {
            "campaign_id": 0,  # replaced inside create_redial_campaign
            "source_uuid": c["source_uuid"],
            "context_variables": c["context_variables"],
            "state": "queued",
        }
        for c in candidates
    ]

    retry_config = (
        request.retry_config.model_dump()
        if request.retry_config
        else parent.retry_config
    )
    new_name = request.name or f"{parent.name} (Redial)"

    try:
        child = await db_client.create_redial_campaign(
            parent_campaign=parent,
            new_name=new_name,
            retry_config=retry_config,
            queued_runs_data=queued_runs_data,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    workflow_name = await db_client.get_workflow_name(
        child.workflow_id, organization_id=user.selected_organization_id
    )
    executed, total = await _get_campaign_stats(child.id)
    cfg_name = await _get_telephony_configuration_name(
        child.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        child,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.post("/{campaign_id}/resume", dependencies=[Depends(require_billing_write)])
async def resume_campaign(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Resume a paused campaign"""
    # Block resume if the org has no telephony configuration at all.
    configs = await db_client.list_telephony_configurations(
        user.selected_organization_id
    )
    if not configs:
        raise HTTPException(
            status_code=401,
            detail="You must configure telephony first by going to APP_URL/configure-telephony",
        )

    # Verify campaign exists and belongs to organization
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Check Voice42 quota before resuming campaign (apply per-workflow
    # model_overrides so we evaluate the keys this campaign will use).
    quota_result = await authorize_workflow_run_start(
        workflow_id=campaign.workflow_id,
        organization_id=user.selected_organization_id,
        actor_user=user,
    )
    if not quota_result.has_quota:
        raise HTTPException(status_code=402, detail=quota_result.error_message)

    # Resume the campaign using the runner service
    try:
        await campaign_runner_service.resume_campaign(campaign_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Get updated campaign
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    workflow_name = await db_client.get_workflow_name(
        campaign.workflow_id, organization_id=user.selected_organization_id
    )

    executed, total = await _get_campaign_stats(campaign.id)
    cfg_name = await _get_telephony_configuration_name(
        campaign.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        campaign,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.get("/{campaign_id}/progress")
async def get_campaign_progress(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignProgressResponse:
    """Get current campaign progress and statistics"""
    # Verify campaign exists and belongs to organization
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Get progress from runner service
    try:
        progress = await campaign_runner_service.get_campaign_status(campaign_id)
        return CampaignProgressResponse(**progress)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class CampaignSourceDownloadResponse(BaseModel):
    download_url: str
    expires_in: int


@router.get("/{campaign_id}/source-download-url")
async def get_campaign_source_download_url(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignSourceDownloadResponse:
    """Get presigned download URL for campaign CSV source file
    Validates that the campaign belongs to the user's organization for security.
    """
    # Verify campaign exists and belongs to organization
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Only generate download URL for CSV files
    if campaign.source_type != "csv":
        raise HTTPException(
            status_code=400,
            detail=f"Download URL only available for CSV sources. This campaign uses {campaign.source_type}",
        )

    # Verify the file key belongs to the user's organization
    # File key format: campaigns/{org_id}/{uuid}_{filename}.csv
    if not campaign.source_id.startswith(f"campaigns/{user.selected_organization_id}/"):
        raise HTTPException(
            status_code=403,
            detail="Access denied: Source file does not belong to your organization",
        )

    # Generate presigned download URL
    try:
        download_url = await storage_fs.aget_signed_url(
            campaign.source_id,
            expiration=3600,  # 1 hour
        )

        if not download_url:
            raise HTTPException(
                status_code=500, detail="Failed to generate download URL"
            )

        return CampaignSourceDownloadResponse(
            download_url=download_url, expires_in=3600
        )
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to generate download URL: {str(e)}"
        )


@router.get("/{campaign_id}/report")
async def download_campaign_report(
    campaign_id: int,
    user: UserModel = Depends(get_user),
    start_date: Optional[datetime] = Query(
        None, description="Filter runs created on or after this datetime (ISO 8601)"
    ),
    end_date: Optional[datetime] = Query(
        None, description="Filter runs created on or before this datetime (ISO 8601)"
    ),
) -> StreamingResponse:
    """Download a CSV report of completed campaign runs."""
    campaign = await db_client.get_campaign(campaign_id, user.selected_organization_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    output, filename = await generate_campaign_report_csv(
        campaign_id, start_date=start_date, end_date=end_date
    )

    return StreamingResponse(
        output,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{campaign_id}/leads")
async def get_campaign_leads(
    campaign_id: int,
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
    state: Optional[str] = Query(None, description="Filter by lead state (queued, processing, processed, failed)"),
    search: Optional[str] = Query(None, description="Search phone number, name, or metadata"),
    user: UserModel = Depends(get_user),
) -> CampaignLeadsResponse:
    """Get paginated candidates / leads for a campaign."""
    campaign = await db_client.get_campaign(
        campaign_id, user.selected_organization_id, user_id=await user_id_scope(user)
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    offset = (page - 1) * limit
    leads_raw, total_count = await db_client.get_campaign_queued_runs_paginated(
        campaign_id=campaign_id,
        limit=limit,
        offset=offset,
        state=state,
        search=search,
    )
    total_pages = (total_count + limit - 1) // limit if total_count > 0 else 1

    leads = [CampaignLeadResponse(**r) for r in leads_raw]
    return CampaignLeadsResponse(
        leads=leads,
        total_count=total_count,
        page=page,
        limit=limit,
        total_pages=total_pages,
    )


@router.post("/{campaign_id}/leads", dependencies=[Depends(require_billing_write)])
async def add_campaign_leads(
    campaign_id: int,
    request: AddCampaignLeadsRequest,
    user: UserModel = Depends(get_user),
):
    """Manually add candidates / leads to a campaign."""
    campaign = await db_client.get_campaign(
        campaign_id, user.selected_organization_id, user_id=await user_id_scope(user)
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    queued_runs_data = []
    for item in request.leads:
        phone = item.phone_number.strip()
        ctx = {"phone_number": phone}
        if item.name and item.name.strip():
            ctx["name"] = item.name.strip()
        if item.variables:
            ctx.update(item.variables)

        uid = f"manual_{uuid.uuid4().hex[:12]}"
        queued_runs_data.append({
            "campaign_id": campaign_id,
            "source_uuid": uid,
            "context_variables": ctx,
            "state": "queued",
        })

    added_count = await db_client.add_campaign_queued_runs(campaign_id, queued_runs_data)
    return {"success": True, "added_count": added_count}


@router.post("/{campaign_id}/stop")
async def stop_campaign(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Gracefully stop a running or paused campaign."""
    campaign = await db_client.get_campaign(
        campaign_id, user.selected_organization_id, user_id=await user_id_scope(user)
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    updated = await db_client.stop_campaign(campaign_id)
    workflow_name = await db_client.get_workflow_name(
        updated.workflow_id, organization_id=user.selected_organization_id
    )
    executed, total = await _get_campaign_stats(updated.id)
    cfg_name = await _get_telephony_configuration_name(
        updated.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        updated,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.post("/{campaign_id}/restart", dependencies=[Depends(require_billing_write)])
async def restart_campaign(
    campaign_id: int,
    request: RestartCampaignRequest,
    user: UserModel = Depends(get_user),
) -> CampaignResponse:
    """Restart or re-run a campaign in-place (mode: 'failed_only' or 'all')."""
    campaign = await db_client.get_campaign(
        campaign_id, user.selected_organization_id, user_id=await user_id_scope(user)
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    quota_result = await authorize_workflow_run_start(
        workflow_id=campaign.workflow_id,
        organization_id=user.selected_organization_id,
        actor_user=user,
    )
    if not quota_result.has_quota:
        raise HTTPException(status_code=402, detail=quota_result.error_message)

    updated = await db_client.restart_campaign(campaign_id, mode=request.mode)
    workflow_name = await db_client.get_workflow_name(
        updated.workflow_id, organization_id=user.selected_organization_id
    )
    executed, total = await _get_campaign_stats(updated.id)
    cfg_name = await _get_telephony_configuration_name(
        updated.telephony_configuration_id, user.selected_organization_id
    )
    return _build_campaign_response(
        updated,
        workflow_name or "Unknown",
        executed,
        total,
        telephony_configuration_name=cfg_name,
    )


@router.get("/{campaign_id}/analytics")
async def get_campaign_analytics(
    campaign_id: int,
    user: UserModel = Depends(get_user),
) -> CampaignAnalyticsResponse:
    """Get rich campaign analytics: outcome breakdown, duration distribution, and hourly volume timeline."""
    campaign = await db_client.get_campaign(
        campaign_id, user.selected_organization_id, user_id=await user_id_scope(user)
    )
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    analytics = await db_client.get_campaign_analytics(campaign_id)
    return CampaignAnalyticsResponse(**analytics)
