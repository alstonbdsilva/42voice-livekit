import { describe, expect, it } from "vitest";

import { bpsToPct, clientLabel, fmtMoney, pctToBps } from "./commissionApi";

describe("commission helpers", () => {
    it("converts between percent and bps", () => {
        expect(bpsToPct(1500)).toBe("15%");
        expect(bpsToPct(1250)).toBe("12.5%");
        expect(bpsToPct(null)).toBe("—");
        expect(pctToBps("12.5")).toBe(1250);
        expect(pctToBps("abc")).toBeNaN();
    });
    it("formats money and clients", () => {
        expect(fmtMoney(12345, "GBP")).toContain("123.45");
        expect(fmtMoney(null, "GBP")).toBe("—");
        expect(clientLabel(7)).toBe("Client #7");
    });
});
