import uuid
from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    and_,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import declarative_base, relationship

from api.constants import DEFAULT_CAMPAIGN_RETRY_CONFIG

from ..enums import (
    CallType,
    IntegrationAction,
    OrganizationType,
    ToolCategory,
    ToolStatus,
    TriggerState,
    UserRole,
    WebhookCredentialType,
    WorkflowRunState,
    WorkflowStatus,
)

Base = declarative_base()


# TODO: remove workflow_defintion after migration, remove nullable workflow_defintion_id from Workflow and Workflowrun


# Association table for many-to-many relationship between users and organizations
organization_users_association = Table(
    "organization_users",
    Base.metadata,
    Column("user_id", Integer, ForeignKey("users.id"), primary_key=True),
    Column(
        "organization_id", Integer, ForeignKey("organizations.id"), primary_key=True
    ),
)


class UserModel(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    provider_id = Column(String, unique=True, index=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    workflows = relationship("WorkflowModel", back_populates="user")
    selected_organization_id = Column(
        Integer, ForeignKey("organizations.id"), nullable=True
    )
    selected_organization = relationship(
        "OrganizationModel", foreign_keys=[selected_organization_id]
    )
    organizations = relationship(
        "OrganizationModel",
        secondary=organization_users_association,
        back_populates="users",
    )
    is_superuser = Column(Boolean, default=False)
    # Platform developer: above super admin (migration v42_022). Always a
    # superuser too (ck_users_developer_is_superuser). Only another developer
    # or `python -m api.scripts.developer_role` can set it.
    is_developer = Column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    role = Column(
        String(32),
        nullable=False,
        default=UserRole.NORMAL_USER.value,
        server_default=text("'normal_user'"),
    )
    email = Column(String, nullable=True)
    password_hash = Column(String, nullable=True)
    first_name = Column(String(255), nullable=True)
    last_name = Column(String(255), nullable=True)
    name = Column(String(255), nullable=True)
    must_change_password = Column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    # False = account disabled by an admin. The user cannot sign in and any
    # existing session stops working. Data is kept, so it can be re-enabled.
    is_active = Column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    # Set when the user proved they own the email (code, OAuth, or backfill).
    email_verified_at = Column(DateTime(timezone=True), nullable=True)
    # Legacy (pre-session) JWTs issued before this moment are rejected. Set on
    # password/email change and "sign out everywhere" (migration v42_021).
    tokens_valid_after = Column(DateTime(timezone=True), nullable=True)

    @property
    def full_name(self) -> str:
        parts = []
        if self.first_name and self.first_name.strip():
            parts.append(self.first_name.strip())
        if self.last_name and self.last_name.strip():
            parts.append(self.last_name.strip())
        if parts:
            return " ".join(parts)
        if self.name and self.name.strip():
            return self.name.strip()
        if self.email:
            return self.email.split("@")[0].replace(".", " ").title()
        return ""

    __table_args__ = (
        Index(
            "ix_users_email_lower",
            func.lower(email),
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
        CheckConstraint(
            "NOT is_developer OR is_superuser IS TRUE",
            name="ck_users_developer_is_superuser",
        ),
    )


class UserConfigurationModel(Base):
    """Per-user keyed JSON store, mirroring organization_configurations.

    Keys are defined in UserConfigurationKey. The legacy v1 AI model
    configuration lives under MODEL_CONFIGURATION; last_validated_at is only
    meaningful for that key.
    """

    __tablename__ = "user_configurations"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    key = Column(String, nullable=False)
    configuration = Column(JSON, nullable=False, default=dict)
    last_validated_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "key", name="_user_configuration_key_uc"),
    )


# New Organization model
class OrganizationModel(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    provider_id = Column(String, unique=True, index=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    org_type = Column(
        String(32),
        nullable=False,
        default=OrganizationType.CUSTOMER.value,
        server_default=text("'customer'"),
    )
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    # False = partner disabled. Every non-superuser in this organization is
    # blocked from signing in, without touching their own is_active flag.
    is_active = Column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    # Deprecated: MPS owns quota and credit ledger state.
    quota_type = Column(
        Enum("monthly", "annual", name="quota_type"),
        nullable=False,
        default="monthly",
        server_default=text("'monthly'::quota_type"),
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )
    quota_voice42_tokens = Column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )
    quota_reset_day = Column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )
    quota_start_date = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )
    quota_enabled = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )

    price_per_second_usd = Column(Float, nullable=True)

    # Partner link (v42_019): the partner org this client org belongs to.
    partner_org_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    partner_linked_at = Column(DateTime(timezone=True), nullable=True)
    commission_package_bps_override = Column(Integer, nullable=True)
    commission_topup_bps_override = Column(Integer, nullable=True)

    # Relationships
    created_by_user = relationship(
        "UserModel", foreign_keys=[created_by_user_id]
    )
    users = relationship(
        "UserModel",
        secondary=organization_users_association,
        back_populates="organizations",
    )
    integrations = relationship("IntegrationModel", back_populates="organization")
    usage_cycles = relationship(
        "OrganizationUsageCycleModel", back_populates="organization"
    )
    configurations = relationship(
        "OrganizationConfigurationModel", back_populates="organization"
    )
    api_keys = relationship("APIKeyModel", back_populates="organization")


class APIKeyModel(Base):
    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name = Column(String, nullable=False)
    key_hash = Column(String, nullable=False, unique=True, index=True)
    key_prefix = Column(String, nullable=False)  # Store first 8 chars for display
    is_active = Column(Boolean, default=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    archived_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    organization = relationship("OrganizationModel", back_populates="api_keys")
    created_by_user = relationship("UserModel")

    # Indexes for performance
    __table_args__ = (
        Index("ix_api_keys_organization_id", "organization_id"),
        Index("ix_api_keys_key_hash", "key_hash"),
        Index("ix_api_keys_active", "is_active"),
    )


class OrganizationConfigurationModel(Base):
    __tablename__ = "organization_configurations"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    key = Column(String, nullable=False)
    value = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    last_validated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    organization = relationship("OrganizationModel", back_populates="configurations")

    # Constraints and indexes
    __table_args__ = (
        UniqueConstraint("organization_id", "key", name="_organization_key_uc"),
        Index("ix_organization_configurations_organization_id", "organization_id"),
    )


class TelephonyConfigurationModel(Base):
    __tablename__ = "telephony_configurations"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name = Column(String(64), nullable=False)
    provider = Column(String(32), nullable=False)
    credentials = Column(JSON, nullable=False, default=dict)
    is_default_outbound = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Set by a connection worker when a config keeps failing (today only the ARI
    # manager does this). Deactivation is one-way: the worker never re-enables a
    # row, so recovery is always an explicit user action. ``inactive_since`` and
    # ``inactive_reason`` record what happened, for display on the config screen.
    inactive = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    inactive_since = Column(DateTime(timezone=True), nullable=True)
    inactive_reason = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    organization = relationship("OrganizationModel")
    phone_numbers = relationship(
        "TelephonyPhoneNumberModel",
        back_populates="configuration",
        cascade="all, delete-orphan",
    )
    trunks = relationship(
        "TelephonyTrunkModel",
        back_populates="configuration",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint(
            "organization_id", "name", name="uq_telephony_configurations_org_name"
        ),
        Index("ix_telephony_configurations_org", "organization_id"),
        Index(
            "uq_telephony_configurations_default",
            "organization_id",
            unique=True,
            postgresql_where=text("is_default_outbound = true"),
        ),
    )


class TelephonyTrunkModel(Base):
    """One carrier path on a telephony configuration.

    A configuration holds the credentials for a provider account; a trunk is a
    single route through that account — a primary carrier, a failover, a second
    region.

    Only providers whose Voice42 integration declares ``trunk_settings_cls`` get
    rows here. That is a statement about our integration, not about the vendor:
    Twilio, Plivo and Telnyx all sell SIP trunking and let you assign numbers to
    a trunk in their own consoles, but Voice42 drives them through their
    call-control APIs, where the account itself is the only route. Their numbers
    carry a null trunk.

    Phone numbers point at the trunk they are authorised on because a carrier
    rejects, or declines to attest, a caller ID it does not own. Picking the
    caller ID and the trunk from separate pools is the failure this table
    exists to prevent.

    Trunks are reached through their configuration, so there is no
    ``organization_id`` here to drift out of sync with the parent row.
    """

    __tablename__ = "telephony_trunks"

    id = Column(Integer, primary_key=True, index=True)
    telephony_configuration_id = Column(
        Integer,
        ForeignKey("telephony_configurations.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    # Provider-specific payload, validated by the provider's trunk settings
    # schema: region and sip_domain for Cloudonix, endpoint details for ARI.
    settings = Column(JSON, nullable=False, default=dict)
    # The provider's own identifier for this trunk, recorded when Voice42
    # provisions it remotely. Kept out of ``settings`` because it is Voice42's
    # bookkeeping rather than operator input, and is stripped from responses.
    external_id = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    configuration = relationship("TelephonyConfigurationModel", back_populates="trunks")
    phone_numbers = relationship("TelephonyPhoneNumberModel", back_populates="trunk")

    __table_args__ = (
        UniqueConstraint(
            "telephony_configuration_id",
            "name",
            name="uq_telephony_trunks_config_name",
        ),
        Index("ix_telephony_trunks_config", "telephony_configuration_id"),
    )


class TelephonyPhoneNumberModel(Base):
    __tablename__ = "telephony_phone_numbers"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    telephony_configuration_id = Column(
        Integer,
        ForeignKey("telephony_configurations.id", ondelete="CASCADE"),
        nullable=False,
    )
    # The carrier path this number dials out over. Null on providers with no
    # trunk concept, and on SIP numbers whose trunk has not been chosen yet.
    #
    # SET NULL rather than RESTRICT: deleting a configuration cascades to both
    # its trunks and its numbers, and a RESTRICT here could fire against rows
    # that same cascade is about to remove. Deleting a trunk that numbers still
    # use is refused in the route layer instead, where the message can name
    # them.
    telephony_trunk_id = Column(
        Integer,
        ForeignKey("telephony_trunks.id", ondelete="SET NULL"),
        nullable=True,
    )
    address = Column(String(255), nullable=False)
    address_normalized = Column(String(255), nullable=False)
    address_type = Column(String(16), nullable=False)
    country_code = Column(String(2), nullable=True)
    label = Column(String(64), nullable=True)
    inbound_workflow_id = Column(
        Integer,
        ForeignKey("workflows.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_active = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_default_caller_id = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    extra_metadata = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    configuration = relationship(
        "TelephonyConfigurationModel", back_populates="phone_numbers"
    )
    trunk = relationship("TelephonyTrunkModel", back_populates="phone_numbers")
    inbound_workflow = relationship("WorkflowModel")

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "address_normalized",
            name="uq_phone_numbers_org_address",
        ),
        Index("ix_phone_numbers_config", "telephony_configuration_id"),
        Index(
            "ix_phone_numbers_workflow",
            "inbound_workflow_id",
            postgresql_where=text("inbound_workflow_id IS NOT NULL"),
        ),
        Index(
            "ix_phone_numbers_inbound_lookup",
            "address_normalized",
            "organization_id",
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_phone_numbers_default_caller",
            "telephony_configuration_id",
            unique=True,
            postgresql_where=text("is_default_caller_id = true"),
        ),
    )


class IntegrationModel(Base):
    __tablename__ = "integrations"

    id = Column(Integer, primary_key=True, index=True)
    integration_id = Column(
        String, nullable=False, index=True
    )  # External connection ID
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    provider = Column(String, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"))
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    connection_details = Column(JSON, nullable=False, default=dict)
    action = Column(String, nullable=False, default=IntegrationAction.ALL_CALLS.value)

    # Relationships
    organization = relationship("OrganizationModel", back_populates="integrations")


class WorkflowDefinitionModel(Base):
    __tablename__ = "workflow_definitions"
    id = Column(Integer, primary_key=True, index=True)
    workflow_hash = Column(String, nullable=True)  # Legacy, no longer used
    workflow_json = Column(JSON, nullable=False, default=dict)
    workflow_id = Column(Integer, ForeignKey("workflows.id"), nullable=True)
    is_current = Column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    # Versioning columns
    status = Column(
        String,
        nullable=False,
        default="published",
        server_default=text("'published'"),
    )  # draft | published | archived
    version_number = Column(
        Integer, nullable=True
    )  # Sequential per workflow, display only
    published_at = Column(DateTime(timezone=True), nullable=True)

    # Full behavioral snapshot (moved from WorkflowModel to enable versioning)
    workflow_configurations = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    template_context_variables = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )

    # Table constraints and indexes — unique hash constraint removed (no more dedup)
    __table_args__ = (
        Index("ix_workflow_definitions_workflow_status", "workflow_id", "status"),
    )

    # Relationships
    workflow = relationship(
        "WorkflowModel",
        back_populates="definitions",
        foreign_keys=[workflow_id],
    )
    workflow_runs = relationship("WorkflowRunModel", back_populates="definition")


class FolderModel(Base):
    """A folder for grouping workflows (agents) within an organization.

    Folders are flat (no nesting) and org-scoped. A workflow belongs to at
    most one folder via ``WorkflowModel.folder_id``; a NULL folder_id means
    the workflow is "Uncategorized".
    """

    __tablename__ = "folders"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id"), nullable=False, index=True
    )
    organization = relationship("OrganizationModel")
    name = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    workflows = relationship("WorkflowModel", back_populates="folder")

    # Folder names must be unique within an organization.
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_folder_org_name"),
    )


class WorkflowModel(Base):
    __tablename__ = "workflows"
    id = Column(Integer, primary_key=True, index=True)
    workflow_uuid = Column(
        String(36),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: str(uuid.uuid4()),
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    user = relationship("UserModel", back_populates="workflows")
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    organization = relationship("OrganizationModel")
    # Optional folder for grouping in the agents list. NULL = "Uncategorized".
    # ON DELETE SET NULL: deleting a folder un-files its agents, never deletes them.
    folder_id = Column(
        Integer,
        ForeignKey("folders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    folder = relationship("FolderModel", back_populates="workflows")
    name = Column(String, index=True, nullable=False)
    status = Column(
        Enum(*[status.value for status in WorkflowStatus], name="workflow_status"),
        nullable=False,
        default=WorkflowStatus.ACTIVE.value,
        server_default=text("'active'::workflow_status"),
    )
    workflow_definition = Column(JSON, nullable=False, default=dict)
    template_context_variables = Column(JSON, nullable=False, default=dict)
    call_disposition_codes = Column(JSON, nullable=False, default=dict)
    workflow_configurations = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    runs = relationship("WorkflowRunModel", back_populates="workflow")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    # Pointer to the currently-live (published) version
    released_definition_id = Column(
        Integer,
        ForeignKey("workflow_definitions.id", use_alter=True),
        nullable=True,
    )
    released_definition = relationship(
        "WorkflowDefinitionModel",
        foreign_keys=[released_definition_id],
        uselist=False,
        viewonly=True,
    )

    # All versions / historical definitions of this workflow
    definitions = relationship(
        "WorkflowDefinitionModel",
        back_populates="workflow",
        foreign_keys="WorkflowDefinitionModel.workflow_id",
    )

    # Relationship to fetch the current (is_current=True) definition
    # Kept for backward compatibility during transition
    current_definition = relationship(
        "WorkflowDefinitionModel",
        primaryjoin=lambda: and_(
            WorkflowDefinitionModel.workflow_id == WorkflowModel.id,
            WorkflowDefinitionModel.is_current.is_(True),
        ),
        uselist=False,
        viewonly=True,
    )

    @property
    def current_definition_id(self):
        """Return ID of the current workflow definition (helper for backwards-compat)."""
        current_def = self.__dict__.get("current_definition")
        if current_def is not None:
            return current_def.id

        # If relationship is not loaded, we cannot safely access definitions without
        # risking an implicit lazy load on a detached instance. Return ``None`` in
        # that scenario so callers can handle the absence explicitly.
        return None


class WorkflowTemplates(Base):
    __tablename__ = "workflow_templates"
    id = Column(Integer, primary_key=True, index=True)
    template_name = Column(String, nullable=False, index=True)
    template_description = Column(String, nullable=False, index=True)
    template_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class WorkflowRunModel(Base):
    __tablename__ = "workflow_runs"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    workflow_id = Column(Integer, ForeignKey("workflows.id"), nullable=False)
    workflow = relationship("WorkflowModel", back_populates="runs")
    definition_id = Column(
        Integer, ForeignKey("workflow_definitions.id"), nullable=True
    )
    definition = relationship("WorkflowDefinitionModel", back_populates="workflow_runs")
    # Stored as VARCHAR (not a Postgres ENUM) so new telephony providers can
    # be added purely in application code without a database migration.
    # See WorkflowRunMode in api/enums.py for the canonical value set.
    mode = Column(String(64), nullable=False)
    call_type = Column(
        Enum(*[call_type.value for call_type in CallType], name="workflow_call_type"),
        nullable=False,
        default=CallType.OUTBOUND.value,
        server_default=text("'outbound'::workflow_call_type"),
    )
    state = Column(
        Enum(*[state.value for state in WorkflowRunState], name="workflow_run_state"),
        nullable=False,
        default=WorkflowRunState.INITIALIZED.value,
        server_default=text("'initialized'::workflow_run_state"),
    )
    is_completed = Column(Boolean, default=False)
    recording_url = Column(String, nullable=True)
    transcript_url = Column(String, nullable=True)
    extra = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    # Store storage backend as string enum (s3, minio)
    storage_backend = Column(
        Enum("s3", "minio", name="storage_backend"),
        nullable=False,
        default="s3",
        server_default=text("'s3'::storage_backend"),
    )
    usage_info = Column(JSON, nullable=False, default=dict)
    cost_info = Column(JSON, nullable=False, default=dict)
    initial_context = Column(JSON, nullable=False, default=dict)
    gathered_context = Column(JSON, nullable=False, default=dict)
    logs = Column(JSON, nullable=False, default=dict, server_default=text("'{}'::json"))
    annotations = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    campaign_id = Column(Integer, ForeignKey("campaigns.id"), nullable=True)
    campaign = relationship("CampaignModel")
    queued_run_id = Column(Integer, ForeignKey("queued_runs.id"), nullable=True)
    queued_run = relationship("QueuedRunModel", foreign_keys=[queued_run_id])
    public_access_token = Column(String(36), nullable=True)
    text_session = relationship(
        "WorkflowRunTextSessionModel",
        back_populates="workflow_run",
        uselist=False,
        cascade="all, delete-orphan",
    )

    # Indexes
    __table_args__ = (
        Index(
            "idx_workflow_runs_public_access_token",
            "public_access_token",
            unique=True,
            postgresql_where=text("public_access_token IS NOT NULL"),
        ),
        Index(
            "idx_workflow_runs_call_id",
            text("(gathered_context->>'call_id')"),
            postgresql_where=text("gathered_context->>'call_id' IS NOT NULL"),
        ),
        Index("idx_workflow_runs_workflow_id", "workflow_id"),
        Index("idx_workflow_runs_campaign_id", "campaign_id"),
    )


class WorkflowRunTextSessionModel(Base):
    __tablename__ = "workflow_run_text_sessions"

    workflow_run_id = Column(
        Integer,
        ForeignKey("workflow_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    workflow_run = relationship("WorkflowRunModel", back_populates="text_session")
    revision = Column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    session_data = Column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'::json"),
    )
    checkpoint = Column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'::json"),
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (Index("ix_workflow_run_text_sessions_updated_at", "updated_at"),)


class OrganizationUsageCycleModel(Base):
    """
    This model is used to track reporting aggregates for an organization for a given
    usage cycle. Quota fields on this model are deprecated; MPS owns quota and
    credit ledger state.
    """

    __tablename__ = "organization_usage_cycles"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    quota_voice42_tokens = Column(
        Integer,
        nullable=False,
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )
    used_voice42_tokens = Column(Float, nullable=False, default=0)
    total_duration_seconds = Column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    # New USD tracking fields
    used_amount_usd = Column(Float, nullable=True, default=0)
    quota_amount_usd = Column(
        Float,
        nullable=True,
        comment="Deprecated. MPS owns quota and credit ledger state.",
        info={"deprecated": True},
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Relationships
    organization = relationship("OrganizationModel", back_populates="usage_cycles")

    # Constraints and indexes
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "period_start", "period_end", name="unique_org_period"
        ),
        Index("idx_usage_cycles_org_period", "organization_id", "period_end"),
    )


class CampaignModel(Base):
    __tablename__ = "campaigns"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    workflow_id = Column(Integer, ForeignKey("workflows.id"), nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    # Nullable during the legacy → multi-config migration window. Backfilled to the
    # org's default config by the migration; will become NOT NULL in a follow-up.
    telephony_configuration_id = Column(
        Integer, ForeignKey("telephony_configurations.id"), nullable=True
    )

    # Source configuration
    source_type = Column(String, nullable=False, default="csv")
    source_id = Column(String, nullable=False)  # CSV file key

    # State management
    state = Column(
        Enum(
            "created",
            "syncing",
            "running",
            "paused",
            "completed",
            "failed",
            name="campaign_state",
        ),
        nullable=False,
        default="created",
    )

    # Progress tracking
    total_rows = Column(Integer, nullable=True)
    processed_rows = Column(Integer, nullable=False, default=0)
    failed_rows = Column(Integer, nullable=False, default=0)

    # Rate limiting and sync configuration
    rate_limit_per_second = Column(Integer, nullable=False, default=1)
    max_retries = Column(Integer, nullable=False, default=0)
    source_sync_status = Column(String, nullable=False, default="pending")
    source_last_synced_at = Column(DateTime(timezone=True), nullable=True)
    source_sync_error = Column(String, nullable=True)

    # Retry configuration for call failures
    retry_config = Column(
        JSON,
        nullable=False,
        default=DEFAULT_CAMPAIGN_RETRY_CONFIG,
        server_default=text(
            '\'{"enabled": true, "max_retries": 2, "retry_on_busy": true, "retry_on_no_answer": true, "retry_on_voicemail": true, "retry_delay_seconds": 120}\'::jsonb'
        ),
    )

    # Orchestrator tracking fields
    last_batch_scheduled_at = Column(DateTime(timezone=True), nullable=True)
    last_activity_at = Column(DateTime(timezone=True), nullable=True)
    orchestrator_metadata = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )

    # Append-only timestamped log entries for state transitions, failures,
    # and circuit-breaker events. Surfaced in the UI so operators can see
    # why a campaign moved to paused/failed without digging through logs.
    logs = Column(
        JSON,
        nullable=False,
        default=list,
        server_default=text("'[]'::json"),
    )

    # Timestamps
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Relationships
    organization = relationship("OrganizationModel")
    workflow = relationship("WorkflowModel")
    created_by_user = relationship("UserModel")

    # Indexes
    __table_args__ = (
        Index("ix_campaigns_org_id", "organization_id"),
        Index("ix_campaigns_state", "state"),
        Index("ix_campaigns_workflow_id", "workflow_id"),
        Index(
            "ix_campaigns_telephony_config",
            "telephony_configuration_id",
            postgresql_where=text("telephony_configuration_id IS NOT NULL"),
        ),
        # Index for efficient querying of active campaigns
        Index(
            "idx_campaigns_active_status",
            "state",
            postgresql_where=text("state IN ('syncing', 'running', 'paused')"),
        ),
    )


class QueuedRunModel(Base):
    __tablename__ = "queued_runs"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(
        Integer, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False
    )
    source_uuid = Column(String, nullable=False)
    context_variables = Column(JSON, nullable=False, default=dict)
    state = Column(
        Enum("queued", "processed", "processing", "failed", name="queued_run_state"),
        nullable=False,
        default="queued",
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    claimed_at = Column(DateTime(timezone=True), nullable=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)

    # New retry-related fields
    retry_count = Column(Integer, default=0, nullable=False, server_default=text("0"))
    parent_queued_run_id = Column(Integer, ForeignKey("queued_runs.id"), nullable=True)
    scheduled_for = Column(DateTime(timezone=True), nullable=True)
    retry_reason = Column(String, nullable=True)  # 'busy', 'no_answer', 'voicemail'

    # Relationships
    campaign = relationship("CampaignModel")
    parent_queued_run = relationship("QueuedRunModel", remote_side=[id])

    # Indexes
    __table_args__ = (
        Index("idx_queued_runs_campaign_state", "campaign_id", "state"),
        Index("idx_queued_runs_created", "created_at"),
        Index("idx_queued_runs_source_uuid", "source_uuid"),
        Index(
            "idx_queued_runs_scheduled", "scheduled_for"
        ),  # New index for scheduled retries
        # Optimized index for checking queued runs efficiently
        Index(
            "idx_queued_runs_campaign_state_optimized",
            "campaign_id",
            "state",
            postgresql_where=text("state = 'queued'"),
        ),
        # Optimized index for scheduled retries
        Index(
            "idx_queued_runs_scheduled_optimized",
            "campaign_id",
            "scheduled_for",
            postgresql_where=text("scheduled_for IS NOT NULL"),
        ),
        UniqueConstraint(
            "campaign_id",
            "source_uuid",
            "retry_count",
            name="unique_campaign_source_retry",
        ),
    )


class EmbedTokenModel(Base):
    """Model for storing workflow embed tokens"""

    __tablename__ = "embed_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(255), unique=True, nullable=False, index=True)
    workflow_id = Column(
        Integer,
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    allowed_domains = Column(JSON, nullable=True)  # Array of whitelisted domains
    settings = Column(JSON, nullable=True)  # Widget customization settings
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    usage_limit = Column(Integer, nullable=True)  # Optional usage limit
    usage_count = Column(Integer, default=0, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    workflow = relationship("WorkflowModel")
    organization = relationship("OrganizationModel")
    creator = relationship("UserModel")
    sessions = relationship(
        "EmbedSessionModel", back_populates="embed_token", cascade="all, delete-orphan"
    )


class EmbedSessionModel(Base):
    """Model for storing temporary embed sessions"""

    __tablename__ = "embed_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_token = Column(String(255), unique=True, nullable=False, index=True)
    embed_token_id = Column(
        Integer, ForeignKey("embed_tokens.id", ondelete="CASCADE"), nullable=False
    )
    workflow_run_id = Column(
        Integer, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=True
    )
    client_ip = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)
    origin = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)

    # Relationships
    embed_token = relationship("EmbedTokenModel", back_populates="sessions")
    workflow_run = relationship("WorkflowRunModel")


class AgentTriggerModel(Base):
    """Model for storing agent trigger mappings (UUID -> workflow_id).

    This is a minimal lookup table that maps trigger UUIDs to workflows.
    The trigger node in the workflow definition is the source of truth.
    """

    __tablename__ = "agent_triggers"

    id = Column(Integer, primary_key=True, index=True)

    # Globally unique trigger path (UUID format)
    trigger_path = Column(String(36), unique=True, nullable=False, index=True)

    # Link to workflow
    workflow_id = Column(
        Integer, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False
    )
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # State management (active/archived)
    state = Column(
        Enum(*[state.value for state in TriggerState], name="trigger_state"),
        nullable=False,
        default=TriggerState.ACTIVE.value,
        server_default=text("'active'::trigger_state"),
    )

    # Audit
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    # Relationships
    workflow = relationship("WorkflowModel")
    organization = relationship("OrganizationModel")

    # Indexes for performance
    __table_args__ = (
        Index("ix_agent_triggers_workflow_id", "workflow_id"),
        Index("ix_agent_triggers_state", "state"),
    )


class ExternalCredentialModel(Base):
    """Model for storing external authentication credentials.

    Credentials are stored separately from webhook configurations to allow
    reuse across multiple workflows and secure storage of sensitive data.
    """

    __tablename__ = "external_credentials"

    id = Column(Integer, primary_key=True, index=True)

    # Public UUID reference (used in APIs and workflow definitions)
    # This prevents enumeration attacks and hides internal IDs
    credential_uuid = Column(
        String(36),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: str(uuid.uuid4()),
    )

    # Organization scoping
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # Credential metadata
    name = Column(String, nullable=False)  # Display name, e.g., "Salesforce API"
    description = Column(String, nullable=True)  # Optional description

    # Credential type - uses enum from api/enums.py
    credential_type = Column(
        Enum(
            *[t.value for t in WebhookCredentialType],
            name="webhook_credential_type",
        ),
        nullable=False,
        default=WebhookCredentialType.NONE.value,
    )

    # Encrypted credential data (JSON)
    # Structure depends on credential_type:
    # - api_key: {"header_name": "X-API-Key", "api_key": "value"}
    # - bearer_token: {"token": "value"}
    # - basic_auth: {"username": "user", "password": "value"}
    # - custom_header: {"header_name": "X-Custom", "header_value": "value"}
    credential_data = Column(JSON, nullable=False, default=dict)

    # Audit fields
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Soft delete for safety
    is_active = Column(Boolean, default=True, nullable=False)

    # Relationships
    organization = relationship("OrganizationModel")
    created_by_user = relationship("UserModel")

    # Indexes and constraints
    __table_args__ = (
        Index("ix_webhook_credentials_organization_id", "organization_id"),
        Index("ix_webhook_credentials_uuid", "credential_uuid"),
        UniqueConstraint("organization_id", "name", name="unique_org_credential_name"),
    )


class WebhookDeliveryModel(Base):
    """Durable record of an outbound webhook delivery attempt.

    Final webhooks (e.g. a workflow's "Final Webhook" node) must not be lost to a
    single transient network error. Instead of firing the HTTP request inline and
    forgetting it, we persist one row per webhook node per workflow run and let an
    ARQ task drive delivery with bounded, backed-off retries. The row is the source
    of truth: it survives worker restarts and a periodic sweeper re-enqueues any
    ``pending`` delivery whose ``scheduled_for`` is overdue. After ``max_attempts``
    transient failures (or on a permanent 4xx) the row is parked as ``dead_letter``
    for inspection rather than retried forever.

    Mirrors the campaign retry pattern (``QueuedRunModel``): persisted state,
    ``scheduled_for`` gating, a hard attempt ceiling, and a terminal failure state.
    """

    __tablename__ = "webhook_deliveries"

    id = Column(Integer, primary_key=True, index=True)

    # Stable idempotency key sent to the receiver so it can dedupe retries.
    delivery_uuid = Column(
        String(36),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: str(uuid.uuid4()),
    )

    workflow_run_id = Column(
        Integer,
        ForeignKey("workflow_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # Frozen request definition. The payload is rendered once at enqueue time so
    # retries are deterministic. Secrets are NOT stored here: the auth header is
    # re-resolved from ``credential_uuid`` at send time (honours rotation/revocation).
    webhook_name = Column(String, nullable=True)
    endpoint_url = Column(String, nullable=False)
    http_method = Column(String, nullable=False, default="POST")
    payload = Column(JSON, nullable=False, default=dict)
    custom_headers = Column(JSON, nullable=True)
    credential_uuid = Column(String(36), nullable=True)

    # Workflow node that produced this delivery. Combined with workflow_run_id it
    # is the per-run/per-node idempotency key, so a retried run_integrations does
    # not create (and send) a duplicate delivery for the same node. Non-nullable:
    # a NULL would be distinct under the unique constraint and defeat the dedupe.
    webhook_node_id = Column(String, nullable=False)

    status = Column(
        Enum(
            "pending",
            "succeeded",
            "dead_letter",
            name="webhook_delivery_status",
        ),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    attempt_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    max_attempts = Column(Integer, nullable=False, default=5, server_default=text("5"))
    # When the next attempt becomes due. NULL once terminal (succeeded/dead_letter).
    scheduled_for = Column(DateTime(timezone=True), nullable=True)

    last_status_code = Column(Integer, nullable=True)
    last_error = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        # Sweeper lookup: due pending deliveries.
        Index(
            "idx_webhook_deliveries_pending_scheduled",
            "scheduled_for",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("idx_webhook_deliveries_run", "workflow_run_id"),
        # Per-run/per-node idempotency: one delivery per webhook node per run.
        UniqueConstraint(
            "workflow_run_id",
            "webhook_node_id",
            name="uq_webhook_deliveries_run_node",
        ),
    )


class ToolModel(Base):
    """Model for storing reusable tools that can be invoked during workflows.

    Tools provide a standardized way to integrate external functionality - from
    HTTP API calls to native integrations.
    """

    __tablename__ = "tools"

    id = Column(Integer, primary_key=True, index=True)

    # Public identifier (used in APIs and workflow references)
    tool_uuid = Column(
        String(36),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: str(uuid.uuid4()),
    )

    # Organization scoping
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # Tool metadata
    name = Column(String(255), nullable=False)
    description = Column(String, nullable=True)

    # Tool category - uses enum from api/enums.py
    category = Column(
        Enum(
            *[c.value for c in ToolCategory],
            name="tool_category",
        ),
        nullable=False,
        default=ToolCategory.HTTP_API.value,
    )

    # Icon configuration (for UI display)
    icon = Column(String(50), nullable=True)  # Icon identifier
    icon_color = Column(String(7), nullable=True)  # Hex color code

    # Status management
    status = Column(
        Enum(
            *[s.value for s in ToolStatus],
            name="tool_status",
        ),
        nullable=False,
        default=ToolStatus.ACTIVE.value,
        server_default=text("'active'::tool_status"),
    )

    # The tool definition (JSONB) - contains schema_version for compatibility
    # Structure depends on category:
    # - http_api: {"schema_version": 1, "type": "http_api", "config": {...}}
    definition = Column(JSON, nullable=False, default=dict)

    # Audit fields
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Relationships
    organization = relationship("OrganizationModel")
    created_by_user = relationship("UserModel")

    # Indexes and constraints
    __table_args__ = (
        Index("ix_tools_organization_id", "organization_id"),
        Index("ix_tools_uuid", "tool_uuid"),
        Index("ix_tools_status", "status"),
        Index("ix_tools_category", "category"),
    )


class KnowledgeBaseDocumentModel(Base):
    """Model for storing document-level metadata in the knowledge base.

    Each document represents a source file (PDF, DOCX, etc.) that has been
    processed and chunked for retrieval.
    """

    __tablename__ = "knowledge_base_documents"

    id = Column(Integer, primary_key=True, index=True)

    # Public identifier for API references
    document_uuid = Column(
        String(36),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: str(uuid.uuid4()),
    )

    # Organization scoping
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # Document metadata
    filename = Column(String(500), nullable=False)
    file_size_bytes = Column(Integer, nullable=True)
    file_hash = Column(String(64), nullable=True)  # SHA-256 hash for deduplication
    mime_type = Column(String(100), nullable=True)

    # Retrieval mode: "chunked" (vector search) or "full_document" (return full text)
    retrieval_mode = Column(
        String(20), nullable=False, default="chunked", server_default="chunked"
    )
    full_text = Column(
        Text, nullable=True
    )  # Stored when retrieval_mode is "full_document"

    # Processing metadata
    source_url = Column(String, nullable=True)  # If document was fetched from URL
    total_chunks = Column(Integer, nullable=False, default=0)
    processing_status = Column(
        Enum(
            "pending",
            "processing",
            "completed",
            "failed",
            name="document_processing_status",
        ),
        nullable=False,
        default="pending",
        server_default=text("'pending'::document_processing_status"),
    )
    processing_error = Column(Text, nullable=True)

    # Docling conversion metadata
    docling_metadata = Column(
        JSON, nullable=False, default=dict
    )  # Store docling document metadata

    # Custom metadata (user-defined tags, categories, etc.)
    custom_metadata = Column(JSON, nullable=False, default=dict)

    # Audit fields
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Soft delete
    is_active = Column(Boolean, default=True, nullable=False)
    archived_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    organization = relationship("OrganizationModel")
    created_by_user = relationship("UserModel")
    chunks = relationship(
        "KnowledgeBaseChunkModel",
        back_populates="document",
        cascade="all, delete-orphan",
    )

    # Indexes and constraints
    __table_args__ = (
        Index("ix_kb_documents_organization_id", "organization_id"),
        Index("ix_kb_documents_uuid", "document_uuid"),
        Index("ix_kb_documents_status", "processing_status"),
        Index("ix_kb_documents_created_at", "created_at"),
    )


class WorkflowRecordingModel(Base):
    """Model for storing audio recordings scoped to an organization.

    Recordings are used in hybrid prompts where parts of the output are pre-recorded
    audio rather than dynamically generated TTS.
    """

    __tablename__ = "workflow_recordings"

    id = Column(Integer, primary_key=True, index=True)

    # Descriptive ID used in prompts (unique per organization)
    recording_id = Column(String(64), nullable=False, index=True)

    # Scoping
    workflow_id = Column(
        Integer, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True
    )
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # TTS configuration metadata (optional, legacy)
    tts_provider = Column(String, nullable=True)
    tts_model = Column(String, nullable=True)
    tts_voice_id = Column(String, nullable=True)

    # Content
    transcript = Column(Text, nullable=False)

    # Storage
    storage_key = Column(String, nullable=False)
    storage_backend = Column(
        Enum("s3", "minio", name="recording_storage_backend"),
        nullable=False,
        default="s3",
        server_default=text("'s3'::recording_storage_backend"),
    )

    # Extra metadata (file_size_bytes, duration_seconds, original_filename, mime_type, etc.)
    recording_metadata = Column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )

    # Audit
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    # Soft delete
    is_active = Column(Boolean, default=True, nullable=False)

    # Relationships
    workflow = relationship("WorkflowModel")
    organization = relationship("OrganizationModel")
    created_by_user = relationship("UserModel")

    # Indexes
    __table_args__ = (
        UniqueConstraint(
            "recording_id",
            "organization_id",
            name="uq_workflow_recordings_recording_id_org",
        ),
        Index("ix_workflow_recordings_workflow_id", "workflow_id"),
        Index("ix_workflow_recordings_org_id", "organization_id"),
        Index("ix_workflow_recordings_recording_id", "recording_id"),
    )


class KnowledgeBaseChunkModel(Base):
    """Model for storing document chunks with vector embeddings.

    Each chunk represents a portion of a document that has been:
    1. Extracted and chunked by docling's HybridChunker
    2. Optionally contextualized with surrounding information
    3. Embedded into a vector representation for semantic search
    """

    __tablename__ = "knowledge_base_chunks"

    id = Column(Integer, primary_key=True, index=True)

    # Link to parent document
    document_id = Column(
        Integer,
        ForeignKey("knowledge_base_documents.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Organization scoping (denormalized for efficient querying)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )

    # Chunk content
    chunk_text = Column(Text, nullable=False)  # The actual chunk text
    contextualized_text = Column(
        Text, nullable=True
    )  # Enriched text from chunker.contextualize()

    # Chunk positioning and metadata
    chunk_index = Column(Integer, nullable=False)  # Position in document (0-based)

    # Docling chunk metadata
    chunk_metadata = Column(
        JSON, nullable=False, default=dict
    )  # Store chunk.meta if available

    # Embedding configuration
    embedding_model = Column(
        String(200), nullable=False
    )  # e.g., "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dimension = Column(
        Integer, nullable=False
    )  # e.g., 384 for all-MiniLM-L6-v2

    # Vector embedding (pgvector column)
    # The dimension should match the embedding_dimension field
    # Default: 1536 dimensions for OpenAI text-embedding-3-small
    # SentenceTransformer (384-dim) also supported but stored as 384-dim vectors
    embedding = Column(Vector(1536), nullable=True)

    # Token count (useful for chunking strategy analysis)
    token_count = Column(Integer, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Relationships
    document = relationship("KnowledgeBaseDocumentModel", back_populates="chunks")
    organization = relationship("OrganizationModel")

    # Indexes and constraints
    __table_args__ = (
        Index("ix_kb_chunks_document_id", "document_id"),
        Index("ix_kb_chunks_organization_id", "organization_id"),
        Index("ix_kb_chunks_chunk_index", "chunk_index"),
        Index(
            "ix_kb_chunks_embedding_model", "embedding_model"
        ),  # For filtering by model
        # Vector similarity search index (using IVFFlat or HNSW)
        # IVFFlat is good for datasets with 10k-1M vectors
        # HNSW is better for larger datasets but uses more memory
        Index(
            "ix_kb_chunks_embedding_ivfflat",
            "embedding",
            postgresql_using="ivfflat",
            postgresql_with={"lists": 100},  # Adjust based on dataset size
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class AppointmentModel(Base):
    __tablename__ = "appointments"

    id = Column(Integer, primary_key=True, index=True)
    appointment_uuid = Column(
        String, unique=True, index=True, default=lambda: str(uuid.uuid4())
    )
    confirmation_id = Column(String(32), nullable=False, index=True)
    caller_name = Column(String(255), nullable=False)
    caller_phone = Column(String(64), nullable=True)
    caller_email = Column(String(255), nullable=True)
    agent_name = Column(String(255), default="Voice Agent")
    title = Column(String(255), default="Appointment")
    date = Column(String(32), nullable=False, index=True)
    time = Column(String(32), nullable=False)
    duration = Column(Integer, default=30)
    status = Column(String(32), nullable=False, default="confirmed", index=True)
    notes = Column(Text, nullable=True)
    source = Column(String(64), nullable=False, default="Voice Agent")
    # Owner of the booking (the agent's organization / workflow owner). NULL for
    # legacy rows and for manual entries made without a login.
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Mirror of this booking in the owner's Google Calendar (when connected).
    # google_sync_status: "synced" | "failed" | NULL (not connected / not tried).
    google_event_id = Column(String(255), nullable=True)
    google_sync_status = Column(String(16), nullable=True)
    google_sync_error = Column(String(500), nullable=True)
    # Same, for the owner's Microsoft (Outlook) calendar. A user may have both
    # connected, so each provider keeps its own event id.
    microsoft_event_id = Column(String(255), nullable=True)
    microsoft_sync_status = Column(String(16), nullable=True)
    microsoft_sync_error = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class CalendarConnectionModel(Base):
    """A user's connected external calendar (Google). One row per user+provider.

    Tokens are stored encrypted (see api/utils/token_crypto.py).
    """

    __tablename__ = "calendar_connections"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    provider = Column(String(32), nullable=False, default="google")
    account_email = Column(String(255), nullable=True)
    access_token_enc = Column(Text, nullable=True)
    refresh_token_enc = Column(Text, nullable=True)
    token_expires_at = Column(DateTime(timezone=True), nullable=True)
    calendar_id = Column(String(255), nullable=False, default="primary")
    calendar_name = Column(String(255), nullable=True)
    time_zone = Column(String(64), nullable=True)
    # "active" | "needs_reconnect" (token revoked/expired for good)
    status = Column(String(32), nullable=False, default="active")
    last_error = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_calendar_connection_user"),
    )


class VoiceCatalogModel(Base):
    """Admin-curated TTS voice entries users can pick from."""
    __tablename__ = "voice_catalog"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(64), nullable=False)
    provider = Column(String(32), nullable=False)
    voice_id = Column(String(128), nullable=False)
    language = Column(String(16), nullable=False, default="en", server_default="en")
    gender = Column(String(16), nullable=True)
    accent = Column(String(64), nullable=True)
    preview_audio_url = Column(String(512), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint("provider", "voice_id", name="uq_voice_catalog_provider_voice"),
        Index("ix_voice_catalog_provider", "provider"),
        Index("ix_voice_catalog_language", "language"),
        Index("ix_voice_catalog_is_active", "is_active"),
    )


class OrgPlatformConfigModel(Base):
    """Super-admin-assigned model/provider/key config for an org."""
    __tablename__ = "org_platform_config"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    llm_config = Column(JSON, nullable=False, default=dict)
    stt_config = Column(JSON, nullable=False, default=dict)
    tts_config = Column(JSON, nullable=False, default=dict)
    model_configuration_v2 = Column(JSON, nullable=True)
    allowed_voice_ids = Column(JSON, nullable=False, default=list)
    channels_enabled = Column(
        JSON, nullable=False, default=lambda: ["voice", "widget", "chat"]
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    organization = relationship("OrganizationModel", backref="platform_config", uselist=False)

    __table_args__ = (
        Index("ix_org_platform_config_org_id", "organization_id"),
    )


class OrgSubscriptionModel(Base):
    """Billing plan per org."""
    __tablename__ = "org_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    plan_name = Column(String(64), nullable=False, default="starter")
    status = Column(String(32), nullable=False, default="trialing")
    included_minutes = Column(Integer, nullable=False, default=100)
    included_messages = Column(Integer, nullable=False, default=1000)
    price_per_extra_minute = Column(Numeric(10, 4), nullable=False, default=0.05)
    price_per_extra_message = Column(Numeric(10, 4), nullable=False, default=0.001)
    current_period_start = Column(DateTime(timezone=True), nullable=True)
    current_period_end = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    organization = relationship("OrganizationModel", backref="subscription", uselist=False)

    __table_args__ = (
        Index("ix_org_subscriptions_org_id", "organization_id"),
        Index("ix_org_subscriptions_status", "status"),
    )


class PlatformConfigModel(Base):
    """Singleton platform-wide config keyed by name."""
    __tablename__ = "platform_configurations"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, nullable=False, unique=True)
    value = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint("key", name="uq_platform_configurations_key"),
    )


class PlatformModelConfigurationModel(Base):
    """A named, admin-curated model configuration preset."""
    __tablename__ = "platform_model_configurations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    description = Column(String(512), nullable=True)
    config = Column(JSON, nullable=False, default=dict)
    is_active = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_default = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        Index("ix_platform_model_configurations_is_active", "is_active"),
    )


class ProviderRateModel(Base):
    """What a provider charges us for one model (the rate card behind plan pricing)."""

    __tablename__ = "provider_rates"

    id = Column(Integer, primary_key=True, index=True)
    # llm | stt | tts | realtime | telephony
    service_type = Column(String(16), nullable=False)
    provider = Column(String(64), nullable=False)
    model = Column(String(128), nullable=False)
    input_usd_per_1m = Column(Numeric(14, 5), nullable=True)
    output_usd_per_1m = Column(Numeric(14, 5), nullable=True)
    usd_per_minute = Column(Numeric(12, 6), nullable=True)
    usd_per_1m_chars = Column(Numeric(14, 5), nullable=True)
    # Realtime models: the two prices above are for audio tokens; these are for
    # cached audio and for text.
    cached_input_usd_per_1m = Column(Numeric(14, 5), nullable=True)
    text_input_usd_per_1m = Column(Numeric(14, 5), nullable=True)
    text_cached_input_usd_per_1m = Column(Numeric(14, 5), nullable=True)
    text_output_usd_per_1m = Column(Numeric(14, 5), nullable=True)
    notes = Column(Text, nullable=True)
    # True when the price was read from the provider's own pricing page.
    verified = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    source_url = Column(String(512), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint(
            "service_type", "provider", "model", name="uq_provider_rates_service_model"
        ),
    )


class PlanSettingModel(Base):
    """Key/value settings for plan pricing (usage assumptions, markup)."""

    __tablename__ = "plan_settings"

    key = Column(String(64), primary_key=True)
    value = Column(JSON, nullable=False, default=dict)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class PlanModel(Base):
    """A minutes bundle a super admin offers for sale."""

    __tablename__ = "plans"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    description = Column(String(512), nullable=True)
    minutes = Column(Integer, nullable=False)
    validity_days = Column(Integer, nullable=False, default=30, server_default=text("30"))
    price_usd_cents = Column(Integer, nullable=False)
    # Snapshot of our cost per minute and markup when the price was set.
    cost_per_minute_usd = Column(Numeric(12, 6), nullable=True)
    markup_percent = Column(Numeric(6, 2), nullable=True)
    # The voice stack the price was calculated for (shown to the super admin).
    stack = Column(JSON, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    sort_order = Column(Integer, nullable=False, default=0, server_default=text("0"))
    # package | topup; NULL = derive from payment kind (v42_019)
    commission_category = Column(String(16), nullable=True)
    # pack | subscription; interval one_time | month | year (v42_018 CHECKs the pair)
    kind = Column(String(16), nullable=False, default="pack", server_default="pack")
    interval = Column(
        String(16), nullable=False, default="one_time", server_default="one_time"
    )
    created_by_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class PlanPurchaseModel(Base):
    """One organization buying one plan. Minutes live here until used or expired."""

    __tablename__ = "plan_purchases"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    plan_id = Column(Integer, ForeignKey("plans.id", ondelete="SET NULL"), nullable=True)
    plan_name = Column(String(128), nullable=False)
    minutes = Column(Numeric(12, 3), nullable=False)
    minutes_remaining = Column(
        Numeric(12, 3), nullable=False, default=0, server_default=text("0")
    )
    validity_days = Column(Integer, nullable=False, default=30)
    price_usd_cents = Column(Integer, nullable=False)
    # pending | paid | failed
    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    stripe_session_id = Column(String(255), nullable=True, unique=True)
    stripe_payment_intent = Column(String(255), nullable=True)
    # Payment details kept for the invoice.
    invoice_number = Column(String(32), nullable=True, unique=True)
    amount_paid_cents = Column(Integer, nullable=True)
    currency = Column(String(8), nullable=False, default="usd", server_default="usd")
    customer_name = Column(String(255), nullable=True)
    customer_email = Column(String(255), nullable=True)
    customer_address = Column(Text, nullable=True)
    payment_method = Column(String(64), nullable=True)
    receipt_url = Column(String(1024), nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    __table_args__ = (
        Index("ix_plan_purchases_org_status", "organization_id", "status"),
    )


class PlanUsageModel(Base):
    """Minutes a finished call took from the organization's plans (one row per run)."""

    __tablename__ = "plan_usage"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_run_id = Column(Integer, nullable=False, unique=True)
    minutes = Column(Numeric(12, 3), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    __table_args__ = (Index("ix_plan_usage_org", "organization_id"),)


class PlanBlockedCallModel(Base):
    """A call refused for lack of plan minutes (shown as a notification)."""

    __tablename__ = "plan_blocked_calls"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    agent_owner_id = Column(Integer, nullable=True)
    workflow_id = Column(Integer, nullable=True)
    workflow_name = Column(String(255), nullable=True)
    # inbound | outbound | campaign | web | chat
    channel = Column(String(16), nullable=False)
    phone_number = Column(String(64), nullable=True)
    reason = Column(String(255), nullable=False)
    # Repeats within a few minutes are counted instead of listed again.
    count = Column(Integer, nullable=False, default=1, server_default=text("1"))
    last_at = Column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index("ix_plan_blocked_calls_org_last", "organization_id", "last_at"),
    )


class AdminAuditLogModel(Base):
    """Append-only record of privileged admin actions."""

    __tablename__ = "admin_audit_log"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    actor_role = Column(Text, nullable=True)
    action = Column(Text, nullable=False)
    target_type = Column(Text, nullable=False)
    target_id = Column(BigInteger, nullable=False)
    organization_id = Column(Integer, nullable=True)
    before = Column(JSONB, nullable=True)
    after = Column(JSONB, nullable=True)
    reason = Column(Text, nullable=True)
    ip = Column(INET, nullable=True)
    user_agent = Column(Text, nullable=True)
    request_id = Column(Text, nullable=True)

    __table_args__ = (
        Index(
            "ix_admin_audit_log_target",
            "target_type",
            "target_id",
            text("occurred_at DESC"),
        ),
        Index("ix_admin_audit_log_actor", "actor_user_id", text("occurred_at DESC")),
    )


class AuthOtpChallengeModel(Base):
    """One emailed sign-in / signup code. Single use, 10-minute life."""

    __tablename__ = "auth_otp_challenges"

    id = Column(UUID(as_uuid=True), primary_key=True)
    email = Column(Text, nullable=False)  # lowercased
    purpose = Column(String(16), nullable=False)  # "signup" | "signin"
    code_hash = Column(Text, nullable=False)
    attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    max_attempts = Column(Integer, nullable=False, default=5, server_default=text("5"))
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    ip = Column(INET, nullable=True)
    user_agent = Column(Text, nullable=True)
    pending_name = Column(Text, nullable=True)
    pending_password_hash = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "ix_auth_otp_challenges_email_purpose",
            "email",
            "purpose",
            text("created_at DESC"),
        ),
    )


class UserIdentityModel(Base):
    """A Google / Microsoft account linked to a user."""

    __tablename__ = "user_identities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider = Column(String(32), nullable=False)
    provider_subject = Column(Text, nullable=False)
    email = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_subject", name="uq_user_identities_provider_subject"
        ),
    )


class TrustedDeviceModel(Base):
    """A browser a user chose to trust, so sign-in skips the emailed code
    (migration v42_021). The browser holds the raw token in a cookie."""

    __tablename__ = "trusted_devices"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_token_hash = Column(Text, nullable=False)
    label = Column(String(128), nullable=True)
    first_ip = Column(INET, nullable=True)
    last_ip = Column(INET, nullable=True)
    last_country = Column(String(2), nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_trusted_devices_user_token", "user_id", "device_token_hash"),
    )


class UserSessionModel(Base):
    """One refresh-token generation (migration v42_021).

    Every refresh adds a row with the same family_id and marks the old row
    replaced; presenting a replaced token again revokes the whole family.
    ``id`` is the ``sid`` carried by access tokens minted with that row.
    """

    __tablename__ = "user_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trusted_device_id = Column(
        UUID(as_uuid=True),
        ForeignKey("trusted_devices.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    refresh_token_hash = Column(Text, nullable=False, unique=True)
    family_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    ip = Column(INET, nullable=True)
    user_agent = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_used_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at = Column(DateTime(timezone=True), nullable=False)
    replaced_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)


# --- Billing (migration v42_018; design: billing-design.md section 2) --------
# CHECK constraints live in the migration only.


def _tz_now_col(nullable=False):
    return Column(DateTime(timezone=True), nullable=nullable, server_default=func.now())


class BillingAccountModel(Base):
    """One row per org; also the per-org lock for every balance change."""

    __tablename__ = "billing_accounts"

    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    entity = Column(String(8), nullable=True)  # uk | in
    country = Column(CHAR(2), nullable=True)
    currency = Column(CHAR(3), nullable=True)
    bound_at = Column(DateTime(timezone=True), nullable=True)
    provider_customer_id = Column(Text, nullable=True)
    livemode = Column(Boolean, nullable=True)
    billing_name = Column(Text, nullable=True)
    billing_address = Column(JSONB, nullable=True)
    tax_id = Column(Text, nullable=True)
    # trialing | active | past_due | read_only (cached copy)
    status = Column(String(16), nullable=False, server_default="trialing")
    status_changed_at = Column(DateTime(timezone=True), nullable=True)
    trial_ends_at = Column(DateTime(timezone=True), nullable=True)
    trial_denied_reason = Column(Text, nullable=True)
    default_payment_method_id = Column(
        Integer, ForeignKey("payment_methods.id", ondelete="SET NULL"), nullable=True
    )
    auto_topup_enabled = Column(Boolean, nullable=False, server_default=text("false"))
    auto_topup_threshold_minutes = Column(Numeric(14, 3), nullable=True)
    auto_topup_plan_price_id = Column(
        Integer, ForeignKey("plan_prices.id", ondelete="SET NULL"), nullable=True
    )
    auto_topup_monthly_cap = Column(Integer, nullable=True)
    auto_topup_failures = Column(Integer, nullable=False, server_default=text("0"))
    region_flag = Column(Boolean, nullable=False, server_default=text("false"))
    ledger_since = Column(DateTime(timezone=True), nullable=True)
    created_at = _tz_now_col()
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=lambda: datetime.now(UTC),
    )


class PlanPriceModel(Base):
    """Immutable price of a plan in one currency; edits insert a new row."""

    __tablename__ = "plan_prices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    plan_id = Column(
        Integer, ForeignKey("plans.id", ondelete="CASCADE"), nullable=False
    )
    currency = Column(CHAR(3), nullable=False)
    amount_minor = Column(BigInteger, nullable=False)
    active = Column(Boolean, nullable=False, server_default=text("true"))
    provider_price_id = Column(Text, nullable=True)
    provider_livemode = Column(Boolean, nullable=True)
    created_at = _tz_now_col()

    __table_args__ = (
        Index(
            "uq_plan_prices_active",
            "plan_id",
            "currency",
            unique=True,
            postgresql_where=text("active"),
        ),
    )


class PaymentMethodModel(Base):
    """Display data of a saved payment method; never card numbers."""

    __tablename__ = "payment_methods"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    provider = Column(String(16), nullable=False)
    provider_pm_id = Column(Text, nullable=False)
    livemode = Column(Boolean, nullable=False)
    type = Column(String(32), nullable=False)
    brand = Column(String(32), nullable=True)
    last4 = Column(String(4), nullable=True)
    exp_month = Column(Integer, nullable=True)
    exp_year = Column(Integer, nullable=True)
    fingerprint = Column(Text, nullable=True)
    country = Column(CHAR(2), nullable=True)
    status = Column(String(16), nullable=False, server_default="active")
    created_at = _tz_now_col()

    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_pm_id", name="uq_payment_methods_provider_pm"
        ),
        Index("ix_payment_methods_org", "organization_id"),
    )


class SubscriptionModel(Base):
    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    plan_id = Column(Integer, ForeignKey("plans.id"), nullable=False)
    plan_price_id = Column(Integer, ForeignKey("plan_prices.id"), nullable=False)
    provider = Column(String(16), nullable=False)
    provider_subscription_id = Column(Text, nullable=False)
    livemode = Column(Boolean, nullable=False)
    # incomplete | active | past_due | canceled
    status = Column(String(16), nullable=False)
    current_period_start = Column(DateTime(timezone=True), nullable=True)
    current_period_end = Column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end = Column(Boolean, nullable=False, server_default=text("false"))
    canceled_at = Column(DateTime(timezone=True), nullable=True)
    last_event_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _tz_now_col()

    __table_args__ = (
        UniqueConstraint(
            "provider_subscription_id", name="uq_subscriptions_provider_sub"
        ),
        Index(
            "uq_subscriptions_one_live_per_org",
            "organization_id",
            unique=True,
            postgresql_where=text("status IN ('active','past_due')"),
        ),
    )


class PaymentModel(Base):
    """Order and payment in one row; its id is the order id sent to gateways."""

    __tablename__ = "payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    provider = Column(String(16), nullable=False)
    livemode = Column(Boolean, nullable=False)
    kind = Column(String(32), nullable=False)
    plan_id = Column(Integer, ForeignKey("plans.id", ondelete="SET NULL"), nullable=True)
    plan_price_id = Column(
        Integer, ForeignKey("plan_prices.id", ondelete="SET NULL"), nullable=True
    )
    subscription_id = Column(
        Integer, ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    amount_minor = Column(BigInteger, nullable=False)
    tax_minor = Column(BigInteger, nullable=False, server_default=text("0"))
    currency = Column(CHAR(3), nullable=False)
    status = Column(String(16), nullable=False, server_default="pending")
    provider_checkout_id = Column(Text, nullable=True)
    provider_payment_id = Column(Text, nullable=True)
    provider_invoice_id = Column(Text, nullable=True)
    invoice_number = Column(String(64), nullable=True)
    invoice_url = Column(Text, nullable=True)
    receipt_url = Column(Text, nullable=True)
    payment_method_summary = Column(Text, nullable=True)
    failure_code = Column(Text, nullable=True)
    refunded_minor = Column(BigInteger, nullable=False, server_default=text("0"))
    created_at = _tz_now_col()
    paid_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_payments_org_created", "organization_id", text("created_at DESC")),
        Index(
            "uq_payments_provider_payment",
            "provider",
            "provider_payment_id",
            unique=True,
            postgresql_where=text("provider_payment_id IS NOT NULL"),
        ),
        Index(
            "uq_payments_provider_invoice",
            "provider",
            "provider_invoice_id",
            unique=True,
            postgresql_where=text("provider_invoice_id IS NOT NULL"),
        ),
    )


class LedgerGrantModel(Base):
    """A lot of minutes. `remaining` is a cache of the ledger."""

    __tablename__ = "ledger_grants"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    unit = Column(String(8), nullable=False, server_default="min")
    amount = Column(Numeric(18, 3), nullable=False)
    remaining = Column(Numeric(18, 3), nullable=False)
    source = Column(String(16), nullable=False)
    payment_id = Column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True
    )
    subscription_id = Column(
        Integer, ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _tz_now_col()

    __table_args__ = (
        Index(
            "ix_ledger_grants_org_expiry",
            "organization_id",
            "expires_at",
            postgresql_where=text("remaining > 0"),
        ),
    )


class LedgerTransactionModel(Base):
    """Append-only (DB trigger rejects UPDATE/DELETE)."""

    __tablename__ = "ledger_transactions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    kind = Column(String(16), nullable=False)
    idempotency_key = Column(Text, nullable=False)
    ref_type = Column(Text, nullable=True)
    ref_id = Column(Text, nullable=True)
    actor_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    memo = Column(Text, nullable=True)
    meta = Column(JSONB, nullable=True)
    created_at = _tz_now_col()

    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_ledger_transactions_idem"),
        Index("ix_ledger_transactions_org", "organization_id", "id"),
    )


class LedgerEntryModel(Base):
    """Append-only; entries of one transaction sum to zero per unit (deferred trigger)."""

    __tablename__ = "ledger_entries"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    txn_id = Column(BigInteger, ForeignKey("ledger_transactions.id"), nullable=False)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    account = Column(String(16), nullable=False)
    unit = Column(String(8), nullable=False)
    amount = Column(Numeric(18, 3), nullable=False)
    grant_id = Column(BigInteger, ForeignKey("ledger_grants.id"), nullable=True)
    created_at = _tz_now_col()

    __table_args__ = (
        Index("ix_ledger_entries_org_account", "organization_id", "account", "id"),
        Index("ix_ledger_entries_txn", "txn_id"),
        Index(
            "ix_ledger_entries_grant",
            "grant_id",
            postgresql_where=text("grant_id IS NOT NULL"),
        ),
    )


class UsageReservationModel(Base):
    __tablename__ = "usage_reservations"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_run_id = Column(Integer, nullable=False)
    minutes = Column(Numeric(14, 3), nullable=False)
    # held | settled | released
    status = Column(String(16), nullable=False, server_default="held")
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = _tz_now_col()
    settled_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("workflow_run_id", name="uq_usage_reservations_run"),
        Index(
            "ix_usage_reservations_org_held",
            "organization_id",
            postgresql_where=text("status = 'held'"),
        ),
    )


class ProviderWebhookEventModel(Base):
    __tablename__ = "provider_webhook_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    provider = Column(String(16), nullable=False)
    event_id = Column(Text, nullable=False)
    livemode = Column(Boolean, nullable=False)
    type = Column(Text, nullable=False)
    occurred_at = Column(DateTime(timezone=True), nullable=True)
    payload = Column(JSONB, nullable=True)
    # pending | processed | ignored | failed
    status = Column(String(16), nullable=False, server_default="pending")
    attempts = Column(Integer, nullable=False, server_default=text("0"))
    last_error = Column(Text, nullable=True)
    received_at = _tz_now_col()
    processed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "provider", "event_id", name="uq_provider_webhook_events_event"
        ),
        Index("ix_provider_webhook_events_status", "status", "received_at"),
    )


class TrialGrantModel(Base):
    """Abuse-lookup record of a granted trial."""

    __tablename__ = "trial_grants"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    email_hash = Column(Text, nullable=False)
    device_hash = Column(Text, nullable=True)
    ip = Column(INET, nullable=True)
    days = Column(Integer, nullable=False)
    minutes = Column(Numeric(14, 3), nullable=False)
    granted_at = _tz_now_col()

    __table_args__ = (
        UniqueConstraint("organization_id", name="uq_trial_grants_org"),
        UniqueConstraint("email_hash", name="uq_trial_grants_email_hash"),
        Index("ix_trial_grants_device_hash", "device_hash"),
    )


class CommissionStatementModel(Base):
    """A closed monthly commission statement (v42_019). Immutable except closed -> paid."""

    __tablename__ = "commission_statements"

    id = Column(Integer, primary_key=True)
    partner_org_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    period = Column(CHAR(7), nullable=False)
    status = Column(String(16), nullable=False, default="closed", server_default="closed")
    tier_name = Column(String(64), nullable=False)
    revenue_gbp_minor = Column(BigInteger, nullable=False)
    package_rate_bps = Column(Integer, nullable=False)
    topup_rate_bps = Column(Integer, nullable=False)
    override_applied = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    tiers = Column(JSONB, nullable=False)
    fx_rates = Column(JSONB, nullable=False)
    totals = Column(JSONB, nullable=False)
    closed_at = _tz_now_col()
    closed_by = Column(Integer, nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    paid_by = Column(Integer, nullable=True)
    paid_reference = Column(Text, nullable=True)
    paid_note = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("partner_org_id", "period", name="uq_commission_statements_period"),
        CheckConstraint("status IN ('closed','paid')", name="ck_commission_statements_status"),
    )


class CommissionAccrualModel(Base):
    """One commission line: earn / clawback / reinstate / adjustment (v42_019)."""

    __tablename__ = "commission_accruals"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    partner_org_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    client_org_id = Column(Integer, nullable=False)  # no FK: survives org deletion
    payment_id = Column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True
    )
    kind = Column(String(16), nullable=False)
    category = Column(String(16), nullable=False)
    period = Column(CHAR(7), nullable=False)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    currency = Column(CHAR(3), nullable=False)
    net_minor = Column(BigInteger, nullable=False, default=0, server_default=text("0"))
    gbp_minor = Column(BigInteger, nullable=True)
    rate_bps = Column(Integer, nullable=True)
    commission_minor = Column(BigInteger, nullable=True)
    statement_id = Column(
        Integer, ForeignKey("commission_statements.id", ondelete="RESTRICT"), nullable=True
    )
    voided_at = Column(DateTime(timezone=True), nullable=True)
    memo = Column(Text, nullable=True)
    idempotency_key = Column(Text, nullable=False)
    created_at = _tz_now_col()

    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_commission_accruals_idem"),
        CheckConstraint(
            "kind IN ('earn','clawback','reinstate','adjustment')",
            name="ck_commission_accruals_kind",
        ),
        CheckConstraint("category IN ('package','topup')", name="ck_commission_accruals_category"),
        Index(
            "ix_commission_accruals_open",
            "partner_org_id",
            "period",
            postgresql_where=text("statement_id IS NULL"),
        ),
        Index("ix_commission_accruals_statement", "statement_id"),
        Index("ix_commission_accruals_payment", "payment_id"),
    )


class OrgMigrationLogModel(Base):
    """Manifest of the partner-client migration, for rollback and audit (v42_019)."""

    __tablename__ = "org_migration_log"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    batch_id = Column(UUID(as_uuid=True), nullable=False)
    partner_org_id = Column(Integer, nullable=False)
    client_user_id = Column(Integer, nullable=True)
    client_org_id = Column(Integer, nullable=True)
    table_name = Column(String(64), nullable=False)
    row_pk = Column(Text, nullable=False)
    action = Column(String(16), nullable=False)
    old_value = Column(JSONB, nullable=True)
    new_value = Column(JSONB, nullable=True)
    created_at = _tz_now_col()
    rolled_back_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "action IN ('create_org','move','copy','rewrite','membership')",
            name="ck_org_migration_log_action",
        ),
        Index("ix_org_migration_log_batch", "batch_id"),
    )


class OutboxEventModel(Base):
    """Transactional outbox: written in the same transaction as the state change."""

    __tablename__ = "outbox_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    event_id = Column(String(40), nullable=False, unique=True)  # evt_<uuid hex>
    aggregate_type = Column(String(64), nullable=False)
    aggregate_id = Column(String(64), nullable=False)
    event_type = Column(String(64), nullable=False)
    event_version = Column(Integer, nullable=False, server_default=text("1"))
    source = Column(String(64), nullable=False)
    payload = Column(JSONB, nullable=False)
    organization_id = Column(Integer, nullable=True)
    occurred_at = _tz_now_col()
    published_at = Column(DateTime(timezone=True), nullable=True)
    attempts = Column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        Index(
            "ix_outbox_events_unpublished",
            "id",
            postgresql_where=text("published_at IS NULL"),
        ),
    )
