import { describe, expect, it } from "vitest";

import { safeReturnTo, withReturnTo } from "./returnTo";

describe("returnTo", () => {
    it("accepts places inside the admin area", () => {
        expect(safeReturnTo("/superadmin/agents")).toBe("/superadmin/agents");
        expect(safeReturnTo("/superadmin/partners/3")).toBe("/superadmin/partners/3");
        expect(safeReturnTo("/superadmin/users/5")).toBe("/superadmin/users/5");
    });

    it.each([
        null,
        undefined,
        "",
        "/workflow",
        "/superadmin",
        "https://evil.com/superadmin/x",
        "//evil.com",
        "/superadmin//evil.com",
        "/superadmin/../login",
        "/superadmin/a\\b",
        "javascript:alert(1)",
    ])("rejects %s", (value) => {
        expect(safeReturnTo(value as string | null | undefined)).toBeNull();
    });

    it("adds the return path to a link, encoded, and leaves unsafe ones alone", () => {
        expect(withReturnTo("/workflow/7", "/superadmin/agents")).toBe("/workflow/7?returnTo=%2Fsuperadmin%2Fagents");
        expect(withReturnTo("/workflow/7/settings?x=1", "/superadmin/users/5")).toBe(
            "/workflow/7/settings?x=1&returnTo=%2Fsuperadmin%2Fusers%2F5",
        );
        expect(withReturnTo("/workflow/7", "https://evil.com")).toBe("/workflow/7");
        expect(withReturnTo("/workflow/7", null)).toBe("/workflow/7");
    });
});
