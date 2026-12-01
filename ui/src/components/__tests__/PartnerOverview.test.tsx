import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PartnerOverviewResponse } from "@/client/types.gen";

import { formatDuration, PartnerActivityTabs, PartnerStatsGrid } from "../admin/PartnerOverview";

const overview: PartnerOverviewResponse = {
    stats: {
        agents_total: 3,
        agents_active: 2,
        calls_total: 10,
        calls_completed: 8,
        calls_7d: 4,
        calls_30d: 9,
        campaigns_total: 2,
        campaigns_running: 1,
        phone_numbers_total: 1,
        telephony_configs_total: 1,
        total_duration_seconds: 3725,
        last_activity_at: null,
    },
    agents: [
        {
            id: 7,
            name: "Lead Qualification",
            status: "active",
            owner_email: "owner@x.com",
            total_runs: 5,
            completed_runs: 4,
            last_run_at: null,
            created_at: "2026-10-01T00:00:00Z",
        },
    ],
    recent_runs: [
        {
            id: 1,
            name: "WR-1234",
            workflow_id: 7,
            workflow_name: "Lead Qualification",
            mode: "smallwebrtc",
            state: "completed",
            is_completed: true,
            created_at: "2026-11-01T10:00:00Z",
        },
    ],
    campaigns: [
        { id: 1, name: "Outreach", state: "running", agent_name: "Lead Qualification", total_rows: 50, processed_rows: 20, failed_rows: 2 },
    ],
    phone_numbers: [
        { id: 1, address: "+911234567890", label: "Main", provider: "twilio", is_active: false, inbound_agent_name: null },
    ],
    client_usage: [],
};

describe("partner overview", () => {
    it("formats talk time for people", () => {
        expect(formatDuration(0)).toBe("0s");
        expect(formatDuration(45)).toBe("45s");
        expect(formatDuration(600)).toBe("10m");
        expect(formatDuration(3725)).toBe("1h 2m");
        expect(formatDuration(undefined)).toBe("0s");
    });

    it("shows the totals: agents, calls, completion rate, campaigns, numbers, talk time", () => {
        render(<PartnerStatsGrid stats={overview.stats} />);
        expect(screen.getByText("Voice agents")).toBeTruthy();
        expect(screen.getByText("80% completion rate")).toBeTruthy();
        expect(screen.getByText("4 in the last 7 days, 9 in 30 days")).toBeTruthy();
        expect(screen.getByText("1 running now")).toBeTruthy();
        expect(screen.getByText("1h 2m")).toBeTruthy();
        expect(screen.getByText("Last activity: Never")).toBeTruthy();
    });

    it("lists the agents with their owner and call counts", () => {
        render(<PartnerActivityTabs overview={overview} />);
        expect(screen.getByText("Agents (1)")).toBeTruthy();
        expect(screen.getByText("Lead Qualification")).toBeTruthy();
        expect(screen.getByText("owner@x.com")).toBeTruthy();
        expect(screen.getByText("4 / 5")).toBeTruthy();
    });

    it("has tabs for recent calls, campaigns and phone numbers", async () => {
        render(<PartnerActivityTabs overview={overview} />);

        fireEvent.mouseDown(screen.getByText("Recent calls (1)"));
        fireEvent.click(screen.getByText("Recent calls (1)"));
        expect(await screen.findByText("WR-1234")).toBeTruthy();

        fireEvent.mouseDown(screen.getByText("Campaigns (1)"));
        fireEvent.click(screen.getByText("Campaigns (1)"));
        expect(await screen.findByText("Outreach")).toBeTruthy();
        expect(screen.getByText("20 / 50")).toBeTruthy();

        fireEvent.mouseDown(screen.getByText("Phone numbers (1)"));
        fireEvent.click(screen.getByText("Phone numbers (1)"));
        expect(await screen.findByText("+911234567890")).toBeTruthy();
        expect(screen.getByText("Inactive")).toBeTruthy();
        expect(screen.getByText("Not set")).toBeTruthy();
    });

    it("says so when nothing exists yet", () => {
        render(
            <PartnerActivityTabs
                overview={{ ...overview, agents: [], recent_runs: [], campaigns: [], phone_numbers: [] }}
            />,
        );
        expect(screen.getByText("No voice agents created yet.")).toBeTruthy();
    });
});
