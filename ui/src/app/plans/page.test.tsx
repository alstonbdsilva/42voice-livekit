import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import PlansPage from "./page";

const m = vi.hoisted(() => ({
    listForSale: vi.fn(),
    myWallet: vi.fn(),
    checkout: vi.fn(),
    confirm: vi.fn(),
    downloadInvoice: vi.fn(),
    redirect: vi.fn(),
    toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: { id: 1 }, loading: false, getAccessToken: async () => "tok" }),
}));
vi.mock("sonner", () => ({ toast: m.toast }));
vi.mock("@/lib/plansApi", () => ({
    plansApi: {
        listForSale: m.listForSale,
        myWallet: m.myWallet,
        checkout: m.checkout,
        confirm: m.confirm,
        downloadInvoice: m.downloadInvoice,
    },
    redirectToCheckout: m.redirect,
}));

const plan = (over = {}) => ({
    id: 1,
    name: "Starter",
    description: "Try it",
    minutes: 300,
    validity_days: 30,
    price_usd: 29.88,
    price_usd_cents: 2988,
    price_per_minute_usd: 0.0996,
    ...over,
});

const purchase = (over = {}) => ({
    id: 12,
    plan_name: "Growth",
    minutes: 1000,
    minutes_remaining: 940,
    validity_days: 30,
    price_usd: 99.58,
    amount_paid_usd: 99.58,
    currency: "usd",
    status: "paid",
    invoice_number: "INV-2026-000012",
    customer_name: "Asha Rao",
    customer_email: "asha@x.com",
    payment_method: "Visa **** 4242",
    payment_reference: "pi_3Abc123",
    receipt_url: "https://pay.stripe.com/receipts/x",
    paid_at: "2026-11-20T10:00:00Z",
    expires_at: "2099-12-20T10:00:00Z",
    ...over,
});

const wallet = (over = {}) => ({
    has_purchased: false,
    unlimited: false,
    minutes_remaining: 0,
    next_expiry: null,
    active_purchases: [],
    purchases: [],
    ...over,
});

beforeEach(() => {
    Object.values(m).forEach((fn) => "mockReset" in fn && fn.mockReset());
    m.listForSale.mockResolvedValue({
        plans: [plan(), plan({ id: 2, name: "Growth", minutes: 1000, price_usd: 99.58 })],
        stripe_configured: true,
    });
    m.myWallet.mockResolvedValue(wallet());
    window.history.replaceState({}, "", "/plans");
});

describe("Plans (buyers)", () => {
    it("shows each plan with its price, per-minute price, minutes and validity", async () => {
        render(<PlansPage />);
        expect(await screen.findByText("Starter")).toBeTruthy();
        expect(screen.getByText("$29.88")).toBeTruthy();
        expect(screen.getAllByText("$0.0996 per minute").length).toBe(2);
        expect(screen.getByText("300 call minutes")).toBeTruthy();
        expect(screen.getAllByText("Valid for 30 days").length).toBe(2);
        expect(screen.getByText("You have not bought a plan yet.")).toBeTruthy();
    });

    it("sends the buyer to Stripe checkout", async () => {
        m.checkout.mockResolvedValue({ checkout_url: "https://checkout.stripe.com/c/pay/cs_1" });
        render(<PlansPage />);
        await screen.findByText("Starter");

        fireEvent.click(screen.getAllByRole("button", { name: "Buy plan" })[0]);
        await waitFor(() => expect(m.checkout).toHaveBeenCalledWith("tok", 1));
        await waitFor(() => expect(m.redirect).toHaveBeenCalledWith("https://checkout.stripe.com/c/pay/cs_1"));
    });

    it("cannot buy until payments are set up", async () => {
        m.listForSale.mockResolvedValue({ plans: [plan()], stripe_configured: false });
        render(<PlansPage />);
        await screen.findByText("Starter");
        expect(screen.getByText(/Online payments are not set up yet/)).toBeTruthy();
        expect((screen.getByRole("button", { name: "Buy plan" }) as HTMLButtonElement).disabled).toBe(true);
    });

    it("tells a new buyer that a plan is needed before calling", async () => {
        m.myWallet.mockResolvedValue(wallet({ plan_required: true }));
        render(<PlansPage />);
        expect(await screen.findByText(/You need a plan before you can make calls/)).toBeTruthy();
    });

    it("tells the buyer when the minutes ran out", async () => {
        m.myWallet.mockResolvedValue(wallet({ has_purchased: true, minutes_remaining: 0 }));
        render(<PlansPage />);
        expect(await screen.findByText(/used all your minutes or they have expired/)).toBeTruthy();
    });

    it("never shows our cost or profit", async () => {
        render(<PlansPage />);
        await screen.findByText("Starter");
        expect(screen.queryByText(/profit/i)).toBeNull();
        expect(screen.queryByText(/cost/i)).toBeNull();
    });
});

describe("Plans (super admin)", () => {
    it("shows unlimited minutes and nothing to buy", async () => {
        m.myWallet.mockResolvedValue(wallet({ unlimited: true }));
        render(<PlansPage />);
        expect(await screen.findByText("Unlimited")).toBeTruthy();
        expect(screen.getByText("Super admins can run calls without buying a plan.")).toBeTruthy();
        expect(screen.queryByRole("button", { name: "Buy plan" })).toBeNull();
        expect(screen.queryByText("Starter")).toBeNull();
    });
});

describe("Payment success", () => {
    const back = () => window.history.replaceState({}, "", "/plans?checkout=success&session_id=cs_77");

    it("shows a green success screen with what was paid, and offers the invoice", async () => {
        back();
        m.confirm.mockResolvedValue(
            wallet({ has_purchased: true, minutes_remaining: 940, purchases: [purchase()], purchase: purchase() }),
        );
        render(<PlansPage />);

        const panel = await screen.findByLabelText("Payment successful");
        await waitFor(() => expect(m.confirm).toHaveBeenCalledWith("tok", "cs_77"));
        expect(within(panel).getByText("Payment successful")).toBeTruthy();
        expect(within(panel).getByText("$99.58")).toBeTruthy();
        expect(within(panel).getByText("Growth")).toBeTruthy();
        expect(within(panel).getByText("INV-2026-000012")).toBeTruthy();
        expect(within(panel).getByText("Visa **** 4242")).toBeTruthy();

        fireEvent.click(within(panel).getByRole("button", { name: /Download invoice/ }));
        await waitFor(() => expect(m.downloadInvoice).toHaveBeenCalled());
        expect(m.downloadInvoice.mock.calls[0][1].id).toBe(12);
        // The address bar is cleaned so a refresh does not confirm twice.
        expect(window.location.search).toBe("");
    });

    it("says so when the payment cannot be confirmed yet, and can check again", async () => {
        back();
        m.confirm.mockRejectedValueOnce(new Error("boom"));
        render(<PlansPage />);
        expect(await screen.findByText("We could not confirm your payment yet")).toBeTruthy();

        m.confirm.mockResolvedValueOnce(wallet({ has_purchased: true, minutes_remaining: 940, purchase: purchase() }));
        fireEvent.click(screen.getByRole("button", { name: "Check again" }));
        expect(await screen.findByLabelText("Payment successful")).toBeTruthy();
    });
});

describe("Purchase history", () => {
    beforeEach(() => {
        m.myWallet.mockResolvedValue(
            wallet({ has_purchased: true, minutes_remaining: 940, purchases: [purchase()] }),
        );
    });

    it("lists each payment with its invoice number, amount and status", async () => {
        render(<PlansPage />);
        const row = (await screen.findByText("INV-2026-000012")).closest("tr") as HTMLElement;
        expect(within(row).getByText("Growth")).toBeTruthy();
        expect(within(row).getByText("940 / 1,000")).toBeTruthy();
        expect(within(row).getByText("Active")).toBeTruthy();
        expect(within(row).getByText("$99.58")).toBeTruthy();
    });

    it("opens the full details of a purchase", async () => {
        render(<PlansPage />);
        fireEvent.click(await screen.findByRole("button", { name: /View/ }));

        const dialog = await screen.findByRole("dialog");
        expect(within(dialog).getByText("Purchase details")).toBeTruthy();
        expect(within(dialog).getByText("pi_3Abc123")).toBeTruthy();
        expect(within(dialog).getByText("Visa **** 4242")).toBeTruthy();
        expect(within(dialog).getByText("Asha Rao - asha@x.com")).toBeTruthy();
        expect(within(dialog).getByText(/60 of 1,000 \(940 left\)/)).toBeTruthy();
        expect(within(dialog).getByRole("link", { name: /Stripe receipt/ }).getAttribute("href")).toBe(
            "https://pay.stripe.com/receipts/x",
        );
    });

    it("downloads the invoice from the table and from the details", async () => {
        render(<PlansPage />);
        fireEvent.click(await screen.findByRole("button", { name: "Download invoice INV-2026-000012" }));
        await waitFor(() => expect(m.downloadInvoice).toHaveBeenCalledTimes(1));

        fireEvent.click(screen.getByRole("button", { name: /View/ }));
        const dialog = await screen.findByRole("dialog");
        fireEvent.click(within(dialog).getByRole("button", { name: /Download invoice/ }));
        await waitFor(() => expect(m.downloadInvoice).toHaveBeenCalledTimes(2));
    });

    it("marks expired and used-up purchases", async () => {
        m.myWallet.mockResolvedValue(
            wallet({
                has_purchased: true,
                purchases: [
                    purchase({ id: 1, invoice_number: "INV-1", expires_at: "2020-01-01T00:00:00Z" }),
                    purchase({ id: 2, invoice_number: "INV-2", minutes_remaining: 0 }),
                ],
            }),
        );
        render(<PlansPage />);
        expect(await screen.findByText("Expired")).toBeTruthy();
        expect(screen.getByText("Used up")).toBeTruthy();
    });
});
