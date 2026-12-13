from api.db.account_deletion_client import AccountDeletionClient
from api.db.agent_trigger_client import AgentTriggerClient
from api.db.api_key_client import APIKeyClient
from api.db.appointment_client import AppointmentClient
from api.db.auth_client import AuthClient
from api.db.auth_session_client import AuthSessionClient
from api.db.billing_admin_client import BillingAdminClient
from api.db.billing_client import BillingClient
from api.db.billing_cutover_client import BillingCutoverClient
from api.db.billing_events_client import BillingEventsClient
from api.db.billing_ledger_client import BillingLedgerClient
from api.db.billing_topup_client import BillingTopupClient
from api.db.commission_admin_client import CommissionAdminClient
from api.db.commission_client import CommissionClient
from api.db.calendar_connection_client import CalendarConnectionClient
from api.db.campaign_client import CampaignClient
from api.db.dashboard_client import DashboardClient
from api.db.developer_client import DeveloperClient
from api.db.embed_token_client import EmbedTokenClient
from api.db.folder_client import FolderClient
from api.db.integration_client import IntegrationClient
from api.db.knowledge_base_client import KnowledgeBaseClient
from api.db.organization_client import OrganizationClient
from api.db.organization_configuration_client import OrganizationConfigurationClient
from api.db.organization_overview_client import OrganizationOverviewClient
from api.db.organization_usage_client import OrganizationUsageClient
from api.db.outbox_client import OutboxClient
from api.db.partner_client import PartnerClient
from api.db.partner_migration_client import PartnerMigrationClient
from api.db.plan_client import PlanClient
from api.db.reports_client import ReportsClient
from api.db.telephony_configuration_client import TelephonyConfigurationClient
from api.db.telephony_phone_number_client import TelephonyPhoneNumberClient
from api.db.telephony_trunk_client import TelephonyTrunkClient
from api.db.tool_client import ToolClient
from api.db.user_client import UserClient
from api.db.webhook_credential_client import WebhookCredentialClient
from api.db.webhook_delivery_client import WebhookDeliveryClient
from api.db.workflow_client import WorkflowClient
from api.db.workflow_recording_client import WorkflowRecordingClient
from api.db.workflow_run_client import WorkflowRunClient
from api.db.workflow_run_text_session_client import WorkflowRunTextSessionClient
from api.db.workflow_template_client import WorkflowTemplateClient


class DBClient(
    WorkflowClient,
    WorkflowRunClient,
    WorkflowRunTextSessionClient,
    UserClient,
    OrganizationClient,
    OrganizationConfigurationClient,
    OrganizationOverviewClient,
    OrganizationUsageClient,
    IntegrationClient,
    WorkflowTemplateClient,
    CampaignClient,
    ReportsClient,
    APIKeyClient,
    EmbedTokenClient,
    AgentTriggerClient,
    WebhookCredentialClient,
    WebhookDeliveryClient,
    ToolClient,
    KnowledgeBaseClient,
    WorkflowRecordingClient,
    TelephonyConfigurationClient,
    TelephonyPhoneNumberClient,
    TelephonyTrunkClient,
    FolderClient,
    AppointmentClient,
    DashboardClient,
    AccountDeletionClient,
    CalendarConnectionClient,
    PlanClient,
    AuthClient,
    AuthSessionClient,
    BillingLedgerClient,
    BillingClient,
    BillingEventsClient,
    BillingCutoverClient,
    BillingAdminClient,
    BillingTopupClient,
    OutboxClient,
    PartnerClient,
    PartnerMigrationClient,
    CommissionClient,
    CommissionAdminClient,
    DeveloperClient,
):
    """
    Unified database client that combines all specialized database operations.

    This client inherits from:
    - WorkflowClient: handles workflow and workflow definition operations
    - WorkflowRunClient: handles workflow run operations
    - UserClient: handles user and user configuration operations
    - OrganizationClient: handles organization operations
    - OrganizationConfigurationClient: handles organization configuration operations
    - OrganizationUsageClient: handles organization usage reporting aggregates
    - IntegrationClient: handles integration operations
    - WorkflowTemplateClient: handles workflow template operations
    - CampaignClient: handles campaign operations
    - ReportsClient: handles reports and analytics operations
    - APIKeyClient: handles API key operations
    - EmbedTokenClient: handles embed token and session operations
    - AgentTriggerClient: handles agent trigger operations for API-based call triggering
    - WebhookCredentialClient: handles webhook credential operations
    - WebhookDeliveryClient: handles durable outbound webhook delivery records
    - ToolClient: handles tool operations for reusable HTTP API tools
    - KnowledgeBaseClient: handles knowledge base document and vector search operations
    - FolderClient: handles folder operations for grouping workflows (agents)
    """

    pass
