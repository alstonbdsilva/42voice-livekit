import { render, screen, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { DashboardOverviewResponse } from "@/client/types.gen";

import { OverviewDashboard } from "../OverviewDashboards";

const api = vi.hoisted(() => ({ fetch: vi.fn() }));

vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: { id: "1" }, loading: false }),
}));
vi.mock("@/client/sdk.gen", () => ({
    getDashboardOverviewApiV1DashboardOverviewGet: api.fetch,
}));

const kpis = {
    total_calls: 40,
    completed_calls: 30,
    answered_calls: 35,
    success_rate: 75,
    total_minutes: 120.5,
    avg_duration_seconds: 126,
    total_cost_usd: 0,
    inbound_calls: 10,
    outbound_calls: 30,
    active_now: 1,
};

const emptyKpis = {
    ...kpis,
    total_calls: 0,
    completed_calls: 0,
    answered_calls: 0,
    success_rate: 0,
    total_minutes: 0,
    avg_duration_seconds: 0,
    active_now: 0,
};

const week = (todayCount = 0) =>
    Array.from({ length: 7 }, (_, i) => ({
        date: `2026-10-${String(6 + i).padStart(2, "0")}`,
        count: i === 0 ? todayCount : 0,
    }));

function payload(
    role: DashboardOverviewResponse["role"],
    extra: Partial<DashboardOverviewResponse> = {},
): DashboardOverviewResponse {
    const base: DashboardOverviewResponse = {
        role,
        days: 14,
        generated_at: new Date().toISOString(),
        kpis,
        previous: { ...kpis, total_calls: 20, active_now: 0 },
        daily: [
            { date: "2026-10-05", inbound: 3, outbound: 7, completed: 8, minutes: 20 },
            { date: "2026-10-06", inbound: 4, outbound: 9, completed: 10, minutes: 31 },
        ],
        hourly_today: [
            { hour: "09:00", calls: 3, answered: 2 },
            { hour: "10:00", calls: 5, answered: 4 },
        ],
        dispositions: [
            { name: "user_hangup", count: 25 },
            { name: "UNKNOWN", count: 15 },
        ],
        active_calls: { current: 2, capacity: 10 },
        counts: {},
        leaders_kind: "agent",
        leaders: [],
        plan: null,
        agenda: { today: [], week: week() },
        activity: [],
    };
    return { ...base, ...extra };
}

beforeAll(() => {
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

beforeEach(() => {
    api.fetch.mockReset();
});

describe("Overview dashboard (real data)", () => {
    it("renders the client view with agents, meetings and plan", async () => {
        api.fetch.mockResolvedValue({
            data: payload("client", {
                counts: { agents: 2 },
                leaders_kind: "agent",
                leaders: [
                    { id: 1, name: "Sales Bot", calls: 30, minutes: 90, success_rate: 80, avg_duration_seconds: 130, status: "live" },
                    { id: 2, name: "Old Bot", calls: 0, minutes: 0, success_rate: 0, avg_duration_seconds: 0, status: "paused" },
                ],
                plan: { name: "growth", status: "active", included_minutes: 1000, used_minutes: 250 },
                agenda: {
                    today: [
                        {
                            id: 5,
                            title: "Site visit",
                            who: "Sneha",
                            phone: "+91 99",
                            time: "11:00",
                            minutes: 660,
                            duration_min: 30,
                            agent: "Voice Agent",
                            status: "confirmed",
                            source: "Voice Agent",
                        },
                    ],
                    week: week(1),
                },
            }),
        });
        render(<OverviewDashboard range={14} />);

        await waitFor(() => expect(screen.getByText("My agents")).toBeTruthy());
        expect(screen.getByText("Sales Bot")).toBeTruthy();
        expect(screen.getByText("Site visit")).toBeTruthy();
        expect(screen.getByText("Plan & usage")).toBeTruthy();
        // Asked the API for the selected range and the viewer's timezone.
        expect(api.fetch.mock.calls[0][0].query).toMatchObject({ days: 14 });
        expect(typeof api.fetch.mock.calls[0][0].query.tz_offset_minutes).toBe("number");
    });

    it("renders the partner view with client usage", async () => {
        api.fetch.mockResolvedValue({
            data: payload("partner", {
                counts: { clients: 2, new_clients_30d: 1 },
                leaders_kind: "client",
                leaders: [
                    { id: 10, name: "Alice", subtitle: "a@x.com", calls: 22, minutes: 60, success_rate: 77, avg_duration_seconds: 120, agents: 3 },
                ],
            }),
        });
        render(<OverviewDashboard range={14} />);
        await waitFor(() => expect(screen.getByText("Client usage")).toBeTruthy());
        expect(screen.getByText("Alice")).toBeTruthy();
        expect(screen.getByText("My clients")).toBeTruthy();
    });

    it("renders the super admin view with the partner leaderboard", async () => {
        api.fetch.mockResolvedValue({
            data: payload("superadmin", {
                counts: { partners: 2, clients: 5, new_partners_30d: 1, new_clients_30d: 2 },
                leaders_kind: "partner",
                leaders: [
                    { id: 1, name: "Casa Infotech", subtitle: "c@x.com", calls: 31, minutes: 80, success_rate: 70, avg_duration_seconds: 125, clients: 3 },
                ],
            }),
        });
        render(<OverviewDashboard range={14} />);
        await waitFor(() => expect(screen.getByText("Partner leaderboard")).toBeTruthy());
        expect(screen.getAllByText("Casa Infotech").length).toBeGreaterThan(0);
        expect(screen.getByText("Partners")).toBeTruthy();
    });

    it("follows the role the server returns, not a guess in the browser", async () => {
        api.fetch.mockResolvedValue({ data: payload("partner", { counts: { clients: 0 }, leaders_kind: "client" }) });
        render(<OverviewDashboard range={7} />);
        await waitFor(() => expect(screen.getByText("Client usage")).toBeTruthy());
        expect(screen.queryByText("My agents")).toBeNull();
        expect(screen.queryByText("Partner leaderboard")).toBeNull();
    });

    it("shows empty states instead of fake numbers for a brand-new account", async () => {
        api.fetch.mockResolvedValue({
            data: payload("client", {
                kpis: emptyKpis,
                previous: emptyKpis,
                dispositions: [],
                leaders: [],
                active_calls: { current: 0, capacity: null },
            }),
        });
        render(<OverviewDashboard range={14} />);
        await waitFor(() => expect(screen.getByText("You don't have any agents yet.")).toBeTruthy());
        expect(screen.getByText("No meetings scheduled for today.")).toBeTruthy();
        expect(screen.getByText("Nothing has happened yet.")).toBeTruthy();
    });

    it("shows the API error with a retry when the first load fails", async () => {
        api.fetch.mockResolvedValue({ error: { detail: "Not allowed" } });
        render(<OverviewDashboard range={14} />);
        await waitFor(() => expect(screen.getByText("Not allowed")).toBeTruthy());
        expect(screen.getByText("Try again")).toBeTruthy();
    });
});
