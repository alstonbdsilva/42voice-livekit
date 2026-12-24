"use client";

import { ArrowLeftRight, Calculator, Calendar, Cog, Globe, Hash, type LucideIcon, PhoneForwarded, PhoneOff, Puzzle } from "lucide-react";
import { type ReactNode } from "react";

import type {
    CalculatorToolDefinition,
    ContextDestinationMappingConfig,
    ContextDestinationRoute,
    ContextDestinationRule,
    DtmfToolDefinition,
    EndCallConfig,
    EndCallToolDefinition,
    HttpApiToolDefinition,
    McpToolDefinition,
    TransferAgentConfig,
    TransferAgentToolDefinition,
    TransferCallConfig,
    TransferCallToolDefinition,
} from "@/client/types.gen";
import { createUuid } from "@/lib/uuid";

export type ToolCategory = "http_api" | "end_call" | "transfer_call" | "transfer_agent" | "calculator" | "dtmf" | "calendar" | "native" | "integration" | "mcp";

export type EndCallMessageType = "none" | "custom" | "audio";
export type TransferDestinationSource = "static" | "dynamic" | "context_mapping";

export interface ContextDestinationRouteRow extends ContextDestinationRoute {
    id: string;
}

export interface ContextDestinationRuleRow {
    id: string;
    context_path: string;
    routes: ContextDestinationRouteRow[];
}

export function createContextDestinationRouteRow(
    route?: Partial<ContextDestinationRoute>,
): ContextDestinationRouteRow {
    return {
        id: createUuid(),
        context_value: route?.context_value ?? "",
        destination: route?.destination ?? "",
    };
}

export function createContextDestinationRuleRow(
    rule?: Partial<ContextDestinationRule>,
): ContextDestinationRuleRow {
    return {
        id: createUuid(),
        context_path: rule?.context_path ?? "",
        routes: (rule?.routes ?? [{}]).map(createContextDestinationRouteRow),
    };
}

/** Normalize a stored mapping (ordered or legacy single-rule) into editable rows. */
export function contextMappingToRuleRows(
    mapping?: ContextDestinationMappingConfig | null,
): ContextDestinationRuleRow[] {
    if (!mapping) return [];
    const rules = mapping.rules?.length
        ? mapping.rules
        : mapping.context_path || mapping.routes?.length
            ? [{ context_path: mapping.context_path || "", routes: mapping.routes || [] }]
            : [];
    return rules.map(createContextDestinationRuleRow);
}

export function ruleRowsToContextMappingRules(
    rows: ContextDestinationRuleRow[],
): ContextDestinationRule[] {
    return rows.map((rule) => ({
        context_path: rule.context_path.trim(),
        routes: rule.routes.map((route) => ({
            context_value: route.context_value.trim(),
            destination: route.destination.trim(),
        })),
    }));
}

export interface ToolCategoryConfig {
    value: ToolCategory;
    label: string;
    description: string;
    icon: LucideIcon;
    iconName: string; // String name for storing in database
    iconColor: string;
    disabled?: boolean;
    autoFill?: {
        name: string;
        description: string;
    };
}

export const TOOL_CATEGORIES: ToolCategoryConfig[] = [
    {
        value: "calendar",
        label: "Calendar & Scheduling",
        description: "Check slot availability, book appointments, and manage schedules during live calls",
        icon: Calendar,
        iconName: "calendar",
        iconColor: "#3B82F6",
        autoFill: {
            name: "Schedule Appointment",
            description: "Check calendar availability and schedule appointments or meetings for callers",
        },
    },
    {
        value: "http_api",
        label: "External HTTP API",
        description: "Make HTTP requests to external APIs",
        icon: Globe,
        iconName: "globe",
        iconColor: "#6366F1",
    },
    {
        value: "end_call",
        label: "End Call",
        description: "End the call when conditions are met",
        icon: PhoneOff,
        iconName: "phone-off",
        iconColor: "#EF4444",
        autoFill: {
            name: "End Call",
            description: "End the call when either user asks to disconnect the call, or when you believe its time to end the conversation",
        },
    },
    {
        value: "transfer_call",
        label: "Transfer Call",
        description: "Transfer the call to another phone number (Twilio, Plivo)",
        icon: PhoneForwarded,
        iconName: "phone-forwarded",
        iconColor: "#10B981",
        autoFill: {
            name: "Transfer Call",
            description: "Transfer the caller to another phone number when requested",
        },
    },
    {
        value: "transfer_agent",
        label: "Transfer To Agent",
        description: "Hand the live call to another 42voice agent, without dropping the caller",
        icon: ArrowLeftRight,
        iconName: "arrow-left-right",
        iconColor: "#0EA5E9",
        autoFill: {
            name: "Transfer To Agent",
            description: "Transfer the caller to a specialist agent when their question is outside what you handle",
        },
    },
    {
        value: "calculator",
        label: "Calculator",
        description: "Built-in calculator for arithmetic operations",
        icon: Calculator,
        iconName: "calculator",
        iconColor: "#F59E0B",
        autoFill: {
            name: "Calculator",
            description: "Perform arithmetic calculations (supports +, -, *, /, %, and parentheses)",
        },
    },
    {
        value: "dtmf",
        label: "DTMF / Keypad",
        description: "Send keypad tones for IVR navigation and capture caller digit input",
        icon: Hash,
        iconName: "hash",
        iconColor: "#0F766E",
        autoFill: {
            name: "Send DTMF",
            description: "Send DTMF keypad tones to navigate an IVR, dial an extension, or press a menu option. Stay silent until the tones finish.",
        },
    },
    {
        value: "mcp",
        label: "MCP Server",
        description: "Connect a customer MCP server; its tools become available to the agent",
        icon: Puzzle,
        iconName: "puzzle",
        iconColor: "#8B5CF6",
    },
    {
        value: "native",
        label: "Native (Coming Soon)",
        description: "Built-in tools like call transfer, DTMF input",
        icon: Cog,
        iconName: "cog",
        iconColor: "#6B7280",
        disabled: true,
    },
    {
        value: "integration",
        label: "Integration (Coming Soon)",
        description: "Third-party integrations like Google Calendar",
        icon: Puzzle,
        iconName: "puzzle",
        iconColor: "#8B5CF6",
        disabled: true,
    },
];

export function getCategoryConfig(category: ToolCategory): ToolCategoryConfig | undefined {
    return TOOL_CATEGORIES.find(c => c.value === category);
}

export function getToolIcon(category: string, iconName?: string | null): LucideIcon {
    if (iconName === "calendar" || category === "calendar") return Calendar;
    const config = TOOL_CATEGORIES.find(c => c.value === category);
    return config?.icon ?? Globe;
}

export function getToolIconColor(category: string, fallbackColor?: string): string {
    const config = TOOL_CATEGORIES.find(c => c.value === category);
    return config?.iconColor ?? fallbackColor ?? "#3B82F6";
}

export function renderToolIcon(category: string, className: string = "w-5 h-5 text-white", iconName?: string | null): ReactNode {
    const Icon = getToolIcon(category, iconName);
    return <Icon className={className} />;
}

export function getToolTypeLabel(category: string, iconName?: string | null): string {
    if (iconName === "calendar" || category === "calendar") {
        return "Calendar & Scheduling Tool";
    }
    switch (category) {
        case "calendar":
            return "Calendar & Scheduling Tool";
        case "end_call":
            return "End Call Tool";
        case "transfer_call":
            return "Transfer Call Tool";
        case "transfer_agent":
            return "Transfer To Agent Tool";
        case "http_api":
            return "HTTP API Tool";
        case "calculator":
            return "Calculator Tool";
        case "dtmf":
            return "DTMF Tool";
        case "native":
            return "Native Tool";
        case "integration":
            return "Integration Tool";
        case "mcp":
            return "MCP Server Tool";
        default:
            return "Tool";
    }
}

export const DEFAULT_END_CALL_REASON_DESCRIPTION =
    "The reason for ending the call (e.g., 'voicemail_detected', 'issue_resolved', 'customer_requested')";

export const DEFAULT_END_CALL_CONFIG: EndCallConfig = {
    messageType: "none",
    customMessage: "",
    endCallReason: false,
};

export const DEFAULT_TRANSFER_AGENT_MESSAGE =
    "Let me connect you with the right person. One moment please.";

export const DEFAULT_TRANSFER_CALL_CONFIG: TransferCallConfig = {
    destination: "",
    messageType: "none",
    customMessage: "",
    timeout: 30,
};

export interface CalendarConfig {
    provider: "built_in" | "cal_com" | "google_calendar" | "webhook";
    workingHoursStart?: string;
    workingHoursEnd?: string;
    slotDurationMinutes?: number;
    timezone?: string;
    calComApiKey?: string;
    calComEventTypeId?: string;
    webhookUrl?: string;
}

export interface CalendarToolDefinition {
    schema_version: number;
    type: "calendar";
    config: CalendarConfig;
}

export const DEFAULT_CALENDAR_CONFIG: CalendarConfig = {
    provider: "built_in",
    workingHoursStart: "09:00",
    workingHoursEnd: "17:00",
    slotDurationMinutes: 30,
    timezone: "UTC",
};

export type ToolDefinition =
    | HttpApiToolDefinition
    | EndCallToolDefinition
    | TransferCallToolDefinition
    | TransferAgentToolDefinition
    | CalculatorToolDefinition
    | DtmfToolDefinition
    | CalendarToolDefinition
    | McpToolDefinition;

export function createEndCallDefinition(config: EndCallConfig): EndCallToolDefinition {
    return {
        schema_version: 1,
        type: "end_call",
        config,
    };
}

export function createTransferCallDefinition(config: TransferCallConfig): TransferCallToolDefinition {
    return {
        schema_version: 1,
        type: "transfer_call",
        config,
    };
}

/**
 * A transfer tool is defined by where it sends the caller, so there is no
 * meaningful empty default — the create dialog collects the destination and
 * builds the definition from it.
 */
export function createTransferAgentDefinition(
    config: TransferAgentConfig,
): TransferAgentToolDefinition {
    return {
        schema_version: 1,
        type: "transfer_agent",
        config,
    };
}

export function createHttpApiDefinition(): HttpApiToolDefinition {
    return {
        schema_version: 1,
        type: "http_api",
        config: {
            method: "POST",
            url: "",
        },
    };
}

export function createCalculatorDefinition(): CalculatorToolDefinition {
    return {
        schema_version: 1,
        type: "calculator",
    };
}

export const DEFAULT_DTMF_CONFIG = {
    enable_send: true,
    enable_receive: true,
    inter_digit_timeout_secs: 2,
    termination_digit: "#",
    prefix: "DTMF: ",
    digit_duration_ms: 250,
    inter_digit_gap_ms: 100,
};

export function createDtmfDefinition(
    config: NonNullable<DtmfToolDefinition["config"]> = DEFAULT_DTMF_CONFIG,
): DtmfToolDefinition {
    return {
        schema_version: 1,
        type: "dtmf",
        config,
    };
}

export function createCalendarDefinition(config: CalendarConfig = DEFAULT_CALENDAR_CONFIG): HttpApiToolDefinition {
    const defaultUrl =
        config.provider === "cal_com" && config.calComEventTypeId
            ? `https://api.cal.com/v1/event-types/${config.calComEventTypeId}`
            : config.webhookUrl || "http://ui:3010/api/calendar/book";

    return {
        schema_version: 1,
        type: "http_api",
        config: {
            method: "POST",
            url: defaultUrl,
            parameters: [
                {
                    name: "date",
                    type: "string",
                    description: "Appointment date in YYYY-MM-DD format",
                    required: true,
                },
                {
                    name: "time",
                    type: "string",
                    description: "Appointment time in HH:MM format (e.g. 14:30)",
                    required: true,
                },
                {
                    name: "caller_name",
                    type: "string",
                    description: "Full name of the caller/attendee",
                    required: true,
                },
                {
                    name: "caller_phone",
                    type: "string",
                    description: "Phone number of the caller",
                    required: false,
                },
                {
                    name: "caller_email",
                    type: "string",
                    description: "Email address of the caller for meeting invite confirmation",
                    required: false,
                },
                {
                    name: "notes",
                    type: "string",
                    description: "Meeting agenda or specific notes discussed during the call",
                    required: false,
                },
            ],
            customMessage: "Let me check the calendar and schedule that appointment for you.",
        },
    };
}

export const MCP_URL_PATTERN = /^https?:\/\//i;

export function createMcpDefinition(
    url: string,
    credentialUuid: string,
    toolsFilterCsv: string,
): McpToolDefinition {
    return {
        schema_version: 1,
        type: "mcp" as const,
        config: {
            transport: "streamable_http" as const,
            url: url.trim(),
            credential_uuid: credentialUuid || null,
            tools_filter: toolsFilterCsv
                .split(",")
                .map((s) => s.trim())
                .filter((s) => s.length > 0),
        },
    };
}

export function createToolDefinition(category: ToolCategory): ToolDefinition {
    switch (category) {
        case "calendar":
            return createCalendarDefinition();
        case "end_call":
            return createEndCallDefinition(DEFAULT_END_CALL_CONFIG);
        case "transfer_call":
            return createTransferCallDefinition(DEFAULT_TRANSFER_CALL_CONFIG);
        case "calculator":
            return createCalculatorDefinition();
        case "dtmf":
            return createDtmfDefinition();
        case "http_api":
        default:
            return createHttpApiDefinition();
    }
}
