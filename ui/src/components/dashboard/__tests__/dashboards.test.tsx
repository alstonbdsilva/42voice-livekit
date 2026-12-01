import { act, render, screen } from "@testing-library/react";
import React from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ClientRealtime } from "../ClientViews";
import { PartnerRealtime } from "../PartnerViews";
import { SuperAdminRealtime } from "../SuperAdminViews";

vi.mock("@/lib/auth", () => ({
    useAuth: () => ({ user: { displayName: "Test User" }, loading: false }),
}));

beforeAll(() => {
    // recharts' ResponsiveContainer needs ResizeObserver, which jsdom lacks.
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

beforeEach(() => {
    vi.useFakeTimers();
});

afterEach(() => {
    vi.useRealTimers();
});

describe("realtime views render (sample data)", () => {
    it.each([
        ["super admin", <SuperAdminRealtime key="s" />, "Live calls across the platform"],
        ["partner", <PartnerRealtime key="p" />, "Live calls by client"],
        ["client", <ClientRealtime key="c" />, "Agent status"],
    ])("%s realtime view streams updates", (_name, view, marker) => {
        render(view);
        expect(screen.getByText(marker)).toBeTruthy();
        // The simulated feed ticks without throwing.
        act(() => {
            vi.advanceTimersByTime(6000);
        });
        expect(screen.getByText(marker)).toBeTruthy();
    });
});
