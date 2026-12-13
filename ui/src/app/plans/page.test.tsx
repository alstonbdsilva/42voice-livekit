import { describe, expect, it, vi } from "vitest";

import PlansPage from "./page";

const redirect = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ redirect }));

describe("Plans page", () => {
    it("redirects to the Plans tab of the billing page", () => {
        PlansPage();
        expect(redirect).toHaveBeenCalledWith("/billing?tab=plans");
    });
});
