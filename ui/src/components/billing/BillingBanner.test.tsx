import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import type { BillingState } from "@/client/types.gen";

import { bannerFor,BillingBanner } from "./BillingBanner";

const m = vi.hoisted(() => ({ state: null as unknown, user: null as unknown }));
vi.mock("@/lib/auth", () => ({ useAuth: () => ({ user: m.user }) }));
vi.mock("@/context/BillingContext", () => ({ useBilling: () => ({ state: m.state, loading: false, refresh: vi.fn() }) }));
vi.mock("next/link", () => ({
    default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
}));

const base = (over: Partial<BillingState> = {}): BillingState => ({
    status: "active",
    can_start_runs: true,
    can_write: true,
    minutes: { available: 500, reserved: 0, next_expiry: null },
    trial: null,
    trial_denied_reason: null,
    subscription: null,
    country: "US",
    detected_country: "US",
    currency: "USD",
    country_locked: true,
    provider: "stripe",
    default_payment_method: null,
    auto_topup: { supported: true, enabled: false, threshold_minutes: null, plan_price_id: null, monthly_cap: null },
    action_url: null,
    ...over,
});

describe("bannerFor", () => {
    it("shows nothing for a healthy account", () => {
        expect(bannerFor(base())).toBeNull();
        expect(bannerFor(null)).toBeNull();
    });

    it("counts down the trial", () => {
        const ends = new Date(Date.now() + 3 * 86_400_000).toISOString();
        const b = bannerFor(base({ status: "trialing", trial: { active: true, ends_at: ends, minutes_total: 30, minutes_left: 12 } }));
        expect(b?.text).toBe("Free trial: 3 days and 12 minutes left.");
        expect(b?.cta).toBe("Upgrade");
    });

    it("warns on low and zero minutes", () => {
        expect(bannerFor(base({ minutes: { available: 4, reserved: 0, next_expiry: null } }))?.text).toBe("4 minutes left.");
        expect(bannerFor(base({ minutes: { available: 0, reserved: 0, next_expiry: null } }))?.text).toBe(
            "You are out of minutes. Calls are paused.",
        );
    });

    it("asks past-due accounts to update the payment method", () => {
        const b = bannerFor(base({ status: "past_due", action_url: "https://pay.example/3ds" }));
        expect(b?.href).toBe("/billing?tab=methods");
        expect(b?.actionUrl).toBe("https://pay.example/3ds");
    });

    it("explains read-only mode, with different words for lapsed payers", () => {
        expect(bannerFor(base({ status: "read_only" }))?.text).toContain("Your trial has ended");
        expect(bannerFor(base({ status: "read_only", subscription: { id: 1, status: "canceled", plan_id: 1, current_period_end: null, cancel_at_period_end: false } }))?.text).toContain(
            "out of plan minutes",
        );
    });
});

describe("BillingBanner", () => {
    it("renders the complete-payment link when the state has an action_url", () => {
        m.state = base({ status: "past_due", action_url: "https://pay.example/3ds" });
        render(<BillingBanner />);
        expect(screen.getByText("Complete payment").getAttribute("href")).toBe("https://pay.example/3ds");
    });

    it("renders nothing when there is no banner", () => {
        m.state = base();
        render(<BillingBanner />);
        expect(screen.queryByTestId("billing-banner")).toBeNull();
    });

    it("never shows a plan banner to super-admins", () => {
        m.state = base({ status: "read_only" });
        m.user = { is_superuser: true };
        render(<BillingBanner />);
        expect(screen.queryByTestId("billing-banner")).toBeNull();
        m.user = { role: "superadmin" };
        render(<BillingBanner />);
        expect(screen.queryByTestId("billing-banner")).toBeNull();
        m.user = null;
    });
});
