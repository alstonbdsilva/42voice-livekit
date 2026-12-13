import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OrderReturn, POLL_EVERY_MS, POLL_FOR_MS } from "./OrderReturn";

const m = vi.hoisted(() => ({ order: vi.fn() }));
vi.mock("@/lib/billingApi", async () => ({
    ...(await vi.importActual<typeof import("@/lib/billingApi")>("@/lib/billingApi")),
    billingApi: { order: m.order },
}));

const order = (status: string) => ({ order_id: "o1", status, kind: "pack", minutes_granted: 300, invoice_url: null });

beforeEach(() => {
    vi.useFakeTimers();
    m.order.mockReset();
});
afterEach(() => vi.useRealTimers());

const mount = () => {
    const onFinished = vi.fn();
    render(<OrderReturn orderId="o1" cancelled={false} onFinished={onFinished} onDismiss={vi.fn()} />);
    return onFinished;
};

describe("OrderReturn", () => {
    it("polls until the order succeeds, then shows the minutes added", async () => {
        m.order.mockResolvedValueOnce(order("pending")).mockResolvedValue(order("succeeded"));
        const onFinished = mount();
        await act(async () => {});
        expect(screen.getByText("Confirming your payment...")).toBeTruthy();

        await act(async () => {
            await vi.advanceTimersByTimeAsync(POLL_EVERY_MS);
        });
        expect(screen.getByText("Payment successful")).toBeTruthy();
        expect(screen.getByText("300 minutes were added to your account.")).toBeTruthy();
        expect(onFinished).toHaveBeenCalledTimes(1);
    });

    it("says minutes will appear shortly when the order stays pending for 30 s", async () => {
        m.order.mockResolvedValue(order("pending"));
        mount();
        await act(async () => {
            await vi.advanceTimersByTimeAsync(POLL_FOR_MS + POLL_EVERY_MS);
        });
        expect(screen.getByText("Payment received")).toBeTruthy();
        expect(screen.getByText(/minutes will appear shortly/)).toBeTruthy();
    });

    it("shows a failed payment", async () => {
        m.order.mockResolvedValue(order("failed"));
        mount();
        await act(async () => {});
        expect(screen.getByText("Payment did not go through")).toBeTruthy();
    });
});
