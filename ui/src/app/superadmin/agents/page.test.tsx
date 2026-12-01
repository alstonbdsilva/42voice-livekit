import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AllAgentsPage from "./page";

const m = vi.hoisted(() => ({
    list: vi.fn(),
    push: vi.fn(),
    user: { id: 1, is_superuser: true } as { id: number; is_superuser: boolean },
}));

vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: m.user, loading: false, getAccessToken: async () => "tok" }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: m.push }) }));
vi.mock("@/hooks/useOrganizationTimezone", () => ({ useOrganizationTimezone: () => "UTC" }));
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));
vi.mock("@/client/sdk.gen", () => ({ listAllAgentsApiV1SuperuserAgentsGet: m.list }));

const agent = (over: Record<string, unknown> = {}) => ({
    id: 7,
    name: "Lead Qualification",
    status: "active",
    organization_id: 3,
    partner_label: "Lokesh Tarini",
    owner_email: "owner@x.com",
    created_at: "2026-10-23T08:07:21Z",
    total_runs: 3,
    last_run_at: null,
    ...over,
});

beforeEach(() => {
    m.list.mockReset();
    m.push.mockReset();
    m.user = { id: 1, is_superuser: true };
});

describe("All agents (super admin)", () => {
    it("has no page heading or back link, shows the count as a badge, and refresh sits by the table", async () => {
        m.list.mockResolvedValue({ data: { total: 8, agents: [agent()] } });
        render(<AllAgentsPage />);

        expect(await screen.findByText("Lead Qualification")).toBeTruthy();
        expect(screen.queryByRole("heading")).toBeNull();
        expect(screen.queryByText(/Back to/)).toBeNull();
        // "Agents" with a separate count, not "Agents (8)".
        expect(screen.getByText("Agents")).toBeTruthy();
        expect(screen.getByText("8")).toBeTruthy();
        expect(screen.queryByText(/\(8\)/)).toBeNull();
        expect(screen.getByRole("button", { name: /Refresh/ })).toBeTruthy();
    });

    it("lists every agent in the Voice Agents table layout with only an Edit action", async () => {
        m.list.mockResolvedValue({
            data: {
                total: 2,
                agents: [agent(), agent({ id: 8, name: "Hospital Booking", organization_id: 1, partner_label: null })],
            },
        });
        render(<AllAgentsPage />);
        await screen.findByText("Lead Qualification");

        for (const head of ["ID", "Agent Name", "Partner", "Owner", "Status", "Total Runs", "Created At", "Actions"]) {
            expect(screen.getByText(head)).toBeTruthy();
        }
        expect(screen.getByText("Lokesh Tarini")).toBeTruthy();
        // The super admin's own organization is shown as the platform, not "Org #1".
        expect(screen.getByText("Platform")).toBeTruthy();
        expect(screen.getAllByRole("button", { name: /Edit/ })).toHaveLength(2);
        expect(screen.queryByLabelText(/Settings for/)).toBeNull();
        // No underlined partner links any more.
        expect(screen.queryAllByRole("link")).toHaveLength(0);

        const call = m.list.mock.calls[0][0];
        expect(call.headers).toEqual({ Authorization: "Bearer tok" });
        expect(call.query).toEqual({ q: undefined, limit: 25, offset: 0 });
    });

    it("opens the editor remembering to come back to All Agents", async () => {
        m.list.mockResolvedValue({ data: { total: 1, agents: [agent()] } });
        render(<AllAgentsPage />);
        await screen.findByText("Lead Qualification");

        fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
        expect(m.push).toHaveBeenCalledWith("/workflow/7?returnTo=%2Fsuperadmin%2Fagents");
    });

    it("searches on the server after the user stops typing", async () => {
        m.list.mockResolvedValue({ data: { total: 1, agents: [agent()] } });
        render(<AllAgentsPage />);
        await screen.findByText("Lead Qualification");

        fireEvent.change(screen.getByPlaceholderText("Search agents..."), { target: { value: "hospital" } });
        await waitFor(() => expect(m.list.mock.calls.at(-1)?.[0].query.q).toBe("hospital"));
        expect(m.list.mock.calls.at(-1)?.[0].query.offset).toBe(0);
    });

    it("says so when nothing matches", async () => {
        m.list.mockResolvedValue({ data: { total: 0, agents: [] } });
        render(<AllAgentsPage />);
        expect(await screen.findByText("No agents yet.")).toBeTruthy();
    });

    it("is not offered to anyone but a super admin, and asks the server for nothing", () => {
        m.user = { id: 2, is_superuser: false };
        render(<AllAgentsPage />);
        expect(screen.getByText("Only super admins can see all agents.")).toBeTruthy();
        expect(m.list).not.toHaveBeenCalled();
    });
});
