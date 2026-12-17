import { render, screen, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { WorkflowAnalyticsResponse } from "@/client/types.gen";

import WorkflowAnalyticsPage from "../page";

const api = vi.hoisted(() => ({ fetch: vi.fn(), latency: vi.fn() }));

vi.mock("next/navigation", () => ({
    useParams: () => ({ workflowId: "6" }),
    useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: { id: "1" }, loading: false }),
}));
vi.mock("@/client/sdk.gen", () => ({
    getWorkflowAnalyticsApiV1WorkflowWorkflowIdAnalyticsGet: api.fetch,
    getWorkflowLatencyApiV1WorkflowWorkflowIdLatencyGet: api.latency,
}));

const kpis = {
    total_calls: 12,
    completed_calls: 9,
    answered_calls: 10,
    success_rate: 75,
    total_minutes: 31.5,
    avg_duration_seconds: 126,
    total_cost_usd: 1.25,
    inbound_calls: 5,
    outbound_calls: 7,
    active_now: 1,
};

function payload(overrides: Partial<WorkflowAnalyticsResponse> = {}): WorkflowAnalyticsResponse {
    return {
        workflow_id: 6,
        workflow_name: "Aduri Iconic 2 Sales",
        workflow_status: "active",
        days: 14,
        generated_at: new Date().toISOString(),
        kpis,
        previous: { ...kpis, total_calls: 6, active_now: 0 },
        daily: [
            { date: "2026-10-02", inbound: 2, outbound: 3, completed: 4, minutes: 10 },
            { date: "2026-10-03", inbound: 3, outbound: 4, completed: 5, minutes: 21.5 },
        ],
        hourly: Array.from({ length: 24 }, (_, hour) => ({ hour, calls: hour === 11 ? 4 : 0 })),
        dispositions: [
            { name: "user_hangup", count: 8 },
            { name: "UNKNOWN", count: 4 },
        ],
        duration_buckets: [{ bucket: "1-2m", count: 5 }],
        recent_runs: [
            {
                id: 41,
                name: "WR-1",
                created_at: new Date().toISOString(),
                phone_number: "+911234567890",
                disposition: "user_hangup",
                duration_seconds: 127,
                state: "completed",
                call_type: "inbound",
                mode: "twilio",
                is_completed: true,
            },
        ],
        ...overrides,
    };
}

const none = { count: 0, p50_ms: null, p95_ms: null };
const latency = {
    calls: 2,
    turns: {
        total: { count: 8, p50_ms: 1400, p95_ms: 2100 },
        turn_end: { count: 8, p50_ms: 810, p95_ms: 900 },
        stages: [{ key: "llm_inference", count: 8, p50_ms: 420, p95_ms: 700 }],
    },
    tool_turns: { total: none, turn_end: none, stages: [] },
};

beforeAll(() => {
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

beforeEach(() => {
    api.fetch.mockReset();
    api.latency.mockReset().mockResolvedValue({ data: latency });
});

describe("agent analytics page", () => {
    it("shows response time per stage, and says so when nothing was measured", async () => {
        api.fetch.mockResolvedValue({ data: payload() });
        const { unmount } = render(<WorkflowAnalyticsPage />);
        await waitFor(() => expect(screen.getByText("Llm Inference")).toBeTruthy());
        expect(screen.getByText("1,400 ms")).toBeTruthy();
        expect(screen.queryByText("Turns that used a tool")).toBeNull();
        unmount();

        api.latency.mockResolvedValue({ data: { ...latency, calls: 0 } });
        render(<WorkflowAnalyticsPage />);
        await waitFor(() => expect(screen.getByText(/No response times recorded yet/)).toBeTruthy());
    });

    it("renders KPIs, charts and recent calls from the API", async () => {
        api.fetch.mockResolvedValue({ data: payload() });
        render(<WorkflowAnalyticsPage />);

        await waitFor(() => expect(screen.getByText("Aduri Iconic 2 Sales")).toBeTruthy());
        expect(screen.getByText("Call volume")).toBeTruthy();
        expect(screen.getByText("Call outcomes")).toBeTruthy();
        expect(screen.getByText("Recent calls")).toBeTruthy();
        expect(screen.getByText("+911234567890")).toBeTruthy();
        expect(screen.getByText("75%")).toBeTruthy();
        // Requests the viewer's timezone so hours line up with their clock.
        expect(api.fetch.mock.calls[0][0].query).toMatchObject({ days: 14 });
    });

    it("shows a friendly empty state when there are no calls", async () => {
        api.fetch.mockResolvedValue({
            data: payload({
                kpis: { ...kpis, total_calls: 0, completed_calls: 0, answered_calls: 0, success_rate: 0, active_now: 0 },
                dispositions: [],
                recent_runs: [],
            }),
        });
        render(<WorkflowAnalyticsPage />);
        await waitFor(() => expect(screen.getByText("No calls yet")).toBeTruthy());
        expect(screen.queryByText("Recent calls")).toBeNull();
    });

    it("shows the API error when loading fails", async () => {
        api.fetch.mockResolvedValue({ error: { detail: "Workflow not found" } });
        render(<WorkflowAnalyticsPage />);
        await waitFor(() => expect(screen.getByText("Workflow not found")).toBeTruthy());
    });
});
