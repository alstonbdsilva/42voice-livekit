import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PlanRequiredDialog } from "@/components/plans/PlanRequiredDialog";
import { isPlanBlockMessage, reportPlanRefusal, showPlanRequired } from "@/lib/planRequired";

import { NotificationBell } from "../layout/NotificationBell";

const m = vi.hoisted(() => ({
    push: vi.fn(),
    blockedCalls: vi.fn(),
    myWallet: vi.fn(),
    none: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: m.push }) }));
vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: { id: 1 }, loading: false, getAccessToken: async () => "tok" }),
}));
vi.mock("@/lib/plansApi", () => ({ plansApi: { blockedCalls: m.blockedCalls, myWallet: m.myWallet } }));
vi.mock("@/client/sdk.gen", () => ({
    getCampaignsApiV1CampaignGet: m.none,
    getOrganizationConcurrentCallsApiV1OrganizationsConcurrentCallsGet: m.none,
    getUsageHistoryApiV1OrganizationsUsageRunsGet: m.none,
}));

const NO_PLAN = "You need a plan before you can make calls. Please buy one from the Plans page.";
const USED_UP = "You have used all the minutes in your plan, or your plan has expired. Please buy a plan from the Plans page to keep calling.";

beforeEach(() => {
    Object.values(m).forEach((fn) => fn.mockReset());
    m.none.mockResolvedValue({ data: undefined });
    m.blockedCalls.mockResolvedValue({ calls: [] });
    m.myWallet.mockResolvedValue({ plan_required: false, minutes_remaining: 0, has_purchased: false });
});

describe("Plan popup", () => {
    it("opens when a call is refused and leads to the plans", async () => {
        render(<PlanRequiredDialog />);
        expect(screen.queryByRole("dialog")).toBeNull();

        act(() => showPlanRequired(NO_PLAN));
        expect(await screen.findByText("You need a plan to make calls")).toBeTruthy();

        fireEvent.click(screen.getByRole("button", { name: "View plans" }));
        expect(m.push).toHaveBeenCalledWith("/plans");
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    });

    it("says the minutes are finished when a bought plan ran out, and can be dismissed", async () => {
        render(<PlanRequiredDialog />);
        act(() => showPlanRequired(USED_UP));
        expect(await screen.findByText("Your minutes are finished")).toBeTruthy();
        fireEvent.click(screen.getByRole("button", { name: "Not now" }));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        expect(m.push).not.toHaveBeenCalled();
    });

    it("is raised by a refused API request, and by nothing else", async () => {
        const heard = vi.fn();
        window.addEventListener("voice42:plan-required", heard);
        const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

        await reportPlanRefusal(reply(200, { detail: NO_PLAN }));
        await reportPlanRefusal(reply(402, { detail: "Insufficient credits" }));
        await reportPlanRefusal(new Response("oops", { status: 500 }));
        expect(heard).not.toHaveBeenCalled();

        await reportPlanRefusal(reply(402, { detail: NO_PLAN }));
        expect(heard).toHaveBeenCalledTimes(1);
        expect(isPlanBlockMessage(USED_UP)).toBe(true);
        window.removeEventListener("voice42:plan-required", heard);
    });
});

describe("Notification bell", () => {
    const open = async () => fireEvent.click(await screen.findByRole("button", { name: /Notifications/ }));

    it("lists refused incoming and outbound calls with the agent and number", async () => {
        m.blockedCalls.mockResolvedValue({
            calls: [
                { id: 1, workflow_name: "Front desk", phone_number: "+919999999999", channel: "inbound", count: 3, last_at: new Date().toISOString() },
                { id: 2, workflow_name: "Sales", phone_number: "+15550001111", channel: "outbound", count: 1, last_at: new Date().toISOString() },
            ],
        });
        m.myWallet.mockResolvedValue({ plan_required: true, minutes_remaining: 0, has_purchased: false });
        render(<NotificationBell />);
        await waitFor(() => expect(m.blockedCalls).toHaveBeenCalledWith("tok"));
        await open();

        expect(await screen.findByText("Incoming call not answered (3 times)")).toBeTruthy();
        expect(screen.getByText("Front desk · +919999999999 · No plan minutes")).toBeTruthy();
        expect(screen.getByText("Outbound call not placed")).toBeTruthy();
        expect(screen.getByRole("alert").textContent).toContain("You have no plan yet. Calls will not start.");

        fireEvent.click(screen.getByRole("button", { name: "Buy plan" }));
        expect(m.push).toHaveBeenCalledWith("/plans");
    });

    it("warns that the minutes are finished, and shows no warning when there are minutes", async () => {
        m.myWallet.mockResolvedValue({ plan_required: true, minutes_remaining: 0, has_purchased: true });
        const { unmount } = render(<NotificationBell />);
        await open();
        expect((await screen.findByRole("alert")).textContent).toContain("Your plan minutes are finished");
        unmount();

        m.myWallet.mockResolvedValue({ plan_required: true, minutes_remaining: 50, has_purchased: true });
        render(<NotificationBell />);
        await open();
        await waitFor(() => expect(m.myWallet).toHaveBeenCalled());
        expect(screen.queryByRole("alert")).toBeNull();
    });
});
