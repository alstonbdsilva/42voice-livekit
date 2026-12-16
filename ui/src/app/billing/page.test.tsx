import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ order: vi.fn(), auth: { user: null as unknown, loading: true } }));
vi.mock("next/navigation", () => ({
    useRouter: () => ({ replace: vi.fn() }),
    useSearchParams: () => new URLSearchParams("checkout=success&order_id=o1"),
}));
vi.mock("@/lib/auth", () => ({ useAuth: () => m.auth }));
vi.mock("@/context/BillingContext", () => ({
    useBilling: () => ({ state: null, loading: true, refresh: vi.fn() }),
}));
vi.mock("@/lib/billingApi", async () => ({
    ...(await vi.importActual<typeof import("@/lib/billingApi")>("@/lib/billingApi")),
    billingApi: { order: m.order, invoices: vi.fn().mockResolvedValue(null) },
}));

import BillingPage from "./page";

beforeEach(() => {
    m.order.mockReset().mockResolvedValue({
        order_id: "o1", status: "succeeded", kind: "pack", minutes_granted: 300, invoice_url: null,
    });
});

describe("returning from checkout", () => {
    it("does not check the order until sign-in has loaded", async () => {
        m.auth = { user: null, loading: true };
        const { rerender } = render(<BillingPage />);
        expect(m.order).not.toHaveBeenCalled();

        m.auth = { user: { id: 1 }, loading: false };
        rerender(<BillingPage key="signed-in" />);
        expect(await screen.findByText("Payment successful")).toBeTruthy();
        expect(m.order).toHaveBeenCalledWith("o1");
    });
});
