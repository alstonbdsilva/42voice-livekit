import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { FinanceDashboard } from "../FinanceDashboard";

const m = vi.hoisted(() => ({
    user: { is_superuser: true } as Record<string, unknown>,
    finance: vi.fn(),
    downloadInvoice: vi.fn(),
}));

vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: m.user, loading: false, getAccessToken: async () => "tok" }),
}));
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));
vi.mock("@/lib/plansApi", () => ({ plansApi: { finance: m.finance, downloadInvoice: m.downloadInvoice } }));

beforeAll(() => {
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

const purchase = (id: number, status: string, over = {}) => ({
    id,
    plan_name: "Starter",
    organization_name: "Casa",
    status,
    invoice_number: status === "paid" ? `INV-2026-00000${id}` : null,
    customer_name: "Asha",
    customer_email: null,
    amount_paid_usd: 29.88,
    price_usd: 29.88,
    paid_at: status === "paid" ? "2026-11-20T10:00:00Z" : null,
    created_at: "2026-11-20T09:00:00Z",
    ...over,
});

const summary = (months: number, over = {}) => ({
    months,
    totals: { revenue: 29.88, cost: 8.5, profit: 21.38, margin_percent: 71.6, revenue_change_percent: null, cost_change_percent: null, sales: 1 },
    minutes: { sold: 300, used: 12.5, unused: 287.5 },
    monthly: [{ month: "2026-11", revenue: 29.88, cost: 8.5, profit: 21.38, margin_percent: 71.6 }],
    cost_by_service: [{ service: "telephony", cost: 8.5 }],
    by_plan: [{ plan: "Starter", revenue: 29.88, sales: 1 }],
    organizations: [{ organization_id: 3, name: "Casa", revenue: 29.88, cost: 8.5, profit: 21.38, margin_percent: 71.6, minutes_used: 12.5 }],
    recent_purchases: [purchase(1, "paid"), purchase(2, "pending")],
    unpriced: [],
    unrecorded_runs: 0,
    ...over,
});

const nothing = {
    totals: { revenue: 0, cost: 0, profit: 0, margin_percent: null, revenue_change_percent: null, cost_change_percent: null, sales: 0 },
    minutes: { sold: 0, used: 0, unused: 0 },
    cost_by_service: [],
    by_plan: [],
    organizations: [],
    recent_purchases: [],
};

beforeEach(() => {
    m.user = { is_superuser: true };
    m.finance.mockReset();
    m.downloadInvoice.mockReset();
    m.finance.mockImplementation(async (_t: string, months: number) => summary(months));
});

describe("FinanceDashboard", () => {
    it("shows the platform's own figures and downloads an invoice", async () => {
        render(<FinanceDashboard />);
        expect(await screen.findByText("Revenue & cost by partner")).toBeTruthy();
        expect(m.finance).toHaveBeenCalledWith("tok", 12);
        expect(screen.getAllByText("$29.88").length).toBeGreaterThan(0);
        expect(screen.getByText("INV-2026-000001")).toBeTruthy();
        expect(screen.getByText("not completed")).toBeTruthy();
        expect(screen.queryByText("Sample data")).toBeNull();

        fireEvent.click(screen.getByRole("button", { name: "Download invoice INV-2026-000001" }));
        await waitFor(() => expect(m.downloadInvoice).toHaveBeenCalled());
    });

    it("loads the chosen period", async () => {
        render(<FinanceDashboard />);
        await screen.findByText("Invoices");
        fireEvent.click(screen.getByRole("button", { name: "3M" }));
        await waitFor(() => expect(m.finance).toHaveBeenLastCalledWith("tok", 3));
        expect(await screen.findByText("Revenue (3M)")).toBeTruthy();
    });

    it("says so when there is nothing yet, and flags usage without a price", async () => {
        m.finance.mockResolvedValue(summary(12, { ...nothing, unpriced: [{ item: "llm: groq / llama", runs: 4 }] }));
        render(<FinanceDashboard />);
        expect(await screen.findByText("No invoices yet.")).toBeTruthy();
        expect(screen.getByText("No sales yet.")).toBeTruthy();
        expect(screen.getByRole("alert").textContent).toContain("llm: groq / llama (4 runs)");
    });

    it("does not ask for a rate when calls simply recorded no usage", async () => {
        m.finance.mockResolvedValue(summary(12, { unrecorded_runs: 2 }));
        render(<FinanceDashboard />);
        expect((await screen.findByRole("status")).textContent).toContain("2 realtime calls recorded no token usage");
        expect(screen.queryByRole("alert")).toBeNull();
    });

    it("shows a failed load and tries again", async () => {
        m.finance.mockRejectedValueOnce(new Error("Failed to load the financial figures"));
        render(<FinanceDashboard />);
        fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
        expect(await screen.findByText("Invoices")).toBeTruthy();
    });

    it("is blocked for everyone else, without asking the server", () => {
        m.user = { role: "partner_admin" };
        render(<FinanceDashboard />);
        expect(screen.getByText("Restricted")).toBeTruthy();
        expect(m.finance).not.toHaveBeenCalled();
    });
});
