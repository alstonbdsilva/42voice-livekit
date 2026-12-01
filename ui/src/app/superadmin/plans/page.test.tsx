import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SuperAdminPlansPage from "./page";

const m = vi.hoisted(() => ({
    overview: vi.fn(),
    sales: vi.fn(),
    estimate: vi.fn(),
    createPlan: vi.fn(),
    user: { id: 1, is_superuser: true } as { id: number; is_superuser: boolean },
}));

vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: m.user, loading: false, getAccessToken: async () => "tok" }),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock("@/lib/plansApi", () => ({
    plansApi: { overview: m.overview, sales: m.sales, estimate: m.estimate, createPlan: m.createPlan },
}));

const rate = (id: number, service_type: string, provider: string, model: string, over = {}) => ({
    id,
    service_type,
    provider,
    model,
    input_usd_per_1m: null,
    output_usd_per_1m: null,
    usd_per_minute: null,
    usd_per_1m_chars: null,
    notes: null,
    verified: true,
    source_url: null,
    ...over,
});

const assumptions = {
    llm_input_tokens_per_min: 10000,
    llm_output_tokens_per_min: 200,
    tts_chars_per_min: 500,
    realtime_audio_in_tokens_per_min: 600,
    realtime_audio_out_tokens_per_min: 600,
    realtime_context_overhead_pct: 50,
    markup_percent: 30,
};

const overview = () => ({
    rates: [
        rate(1, "realtime", "openai_realtime", "gpt-realtime-2.1-mini", { input_usd_per_1m: 10, output_usd_per_1m: 20 }),
        rate(2, "telephony", "twilio", "india_outbound_mobile", { usd_per_minute: 0.0496 }),
        rate(3, "llm", "openai", "gpt-4.1-mini", { input_usd_per_1m: 0.4, output_usd_per_1m: 1.6, verified: false }),
    ],
    assumptions,
    default_assumptions: assumptions,
    default_selection: {
        mode: "realtime",
        realtime: { provider: "openai_realtime", model: "gpt-realtime-2.1-mini" },
        telephony: { provider: "twilio", model: "india_outbound_mobile" },
    },
    service_types: ["llm", "stt", "tts", "realtime", "telephony"],
    plans: [
        {
            id: 1,
            name: "Starter",
            description: null,
            minutes: 300,
            validity_days: 30,
            price_usd: 29.88,
            price_usd_cents: 2988,
            price_per_minute_usd: 0.0996,
            cost_per_minute_usd: 0.0766,
            markup_percent: 30,
            stack: null,
            is_active: true,
            sort_order: 1,
        },
    ],
    stripe_configured: true,
});

const estimate = () => ({
    components: [],
    cost_per_minute: 0.0766,
    markup_percent: 30,
    price_per_minute: 0.09958,
    profit_per_minute: 0.02298,
});

beforeEach(() => {
    Object.values(m).forEach((fn) => typeof fn === "function" && "mockReset" in fn && fn.mockReset());
    m.user = { id: 1, is_superuser: true };
    m.overview.mockResolvedValue(overview());
    m.sales.mockResolvedValue({ purchases: [] });
    m.estimate.mockResolvedValue(estimate());
});

describe("Plans & pricing (super admin)", () => {
    it("has no live cost calculator card", async () => {
        render(<SuperAdminPlansPage />);
        await screen.findByText("Starter");
        expect(screen.queryByText("Cost per minute (live)")).toBeNull();
        expect(screen.queryByText("Usage assumptions")).toBeNull();
        expect(screen.queryByLabelText("Speech-to-speech model")).toBeNull();
    });

    it("lists the plans with their profit over cost", async () => {
        render(<SuperAdminPlansPage />);
        expect(await screen.findByText("Starter")).toBeTruthy();
        expect(screen.getByText("$29.88")).toBeTruthy();
        expect(screen.getByText("30%")).toBeTruthy();
    });

    it("marks unverified rates as estimates", async () => {
        render(<SuperAdminPlansPage />);
        await screen.findByText("Provider rate card");
        expect(screen.getAllByText("Verified").length).toBe(2);
        expect(screen.getAllByText("Estimate").length).toBe(1);
    });

    it("suggests cost plus the markup for a new plan, and creates it on the default stack", async () => {
        m.createPlan.mockResolvedValue({});
        render(<SuperAdminPlansPage />);
        await screen.findByText("Starter");
        await waitFor(() => expect(m.estimate).toHaveBeenCalled());

        fireEvent.click(screen.getByRole("button", { name: /New plan/ }));
        fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Pro" } });
        fireEvent.change(screen.getByLabelText("Minutes"), { target: { value: "1000" } });
        // 1000 min x $0.09958 = $99.58 suggested
        expect((screen.getByLabelText("Price (USD)") as HTMLInputElement).placeholder).toContain("99.58");
        expect(screen.getByText(/Profit over cost: 30.0%/)).toBeTruthy();

        fireEvent.click(screen.getByRole("button", { name: "Save plan" }));
        await waitFor(() => expect(m.createPlan).toHaveBeenCalled());
        expect(m.createPlan.mock.calls[0][1]).toMatchObject({
            name: "Pro",
            minutes: 1000,
            price_usd: null,
            is_active: true,
            selection: { mode: "realtime" },
        });
    });

    it("warns when a typed price falls below the profit target", async () => {
        render(<SuperAdminPlansPage />);
        await screen.findByText("Starter");
        await waitFor(() => expect(m.estimate).toHaveBeenCalled());
        fireEvent.click(screen.getByRole("button", { name: /New plan/ }));
        fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Cheap" } });
        fireEvent.change(screen.getByLabelText("Minutes"), { target: { value: "1000" } });
        fireEvent.change(screen.getByLabelText("Price (USD)"), { target: { value: "80" } });
        expect(screen.getByText(/below the 30% target/)).toBeTruthy();
    });

    it("is not offered to anyone but a super admin", () => {
        m.user = { id: 2, is_superuser: false };
        render(<SuperAdminPlansPage />);
        expect(screen.getByText("Only super admins can manage plans.")).toBeTruthy();
        expect(m.overview).not.toHaveBeenCalled();
    });
});
