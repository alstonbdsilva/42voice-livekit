import { beforeEach, describe, expect, it } from "vitest";

import { actAsHeaders, actAsWsParam, exitActAs, getActAs, isActAsFailure, shouldSendActAs, startActAs } from "./actAs";

describe("actAs", () => {
    beforeEach(() => window.sessionStorage.clear());

    it("sends nothing when not acting", () => {
        expect(actAsHeaders("http://h/api/v1/workflow/fetch")).toEqual({});
        expect(actAsWsParam()).toBe("");
    });

    it("sends the header on allowed routes", () => {
        startActAs({ orgId: 7, name: "Acme" });
        expect(actAsHeaders("http://h/api/v1/workflow/fetch?x=1")).toEqual({ "X-Act-As-Org": "7" });
        expect(actAsHeaders("http://h/api/v1/user/configurations/agent-voices")).toEqual({ "X-Act-As-Org": "7" });
        expect(actAsWsParam()).toBe("&act_as_org=7");
    });

    it("never sends it to billing, plans, partner, superuser, auth or user identity", () => {
        startActAs({ orgId: 7, name: "Acme" });
        for (const p of ["/billing/state", "/plans/x", "/partner/clients", "/superuser/users", "/auth/login", "/user/auth/user", "/user/api-keys"]) {
            expect(shouldSendActAs(`http://h/api/v1${p}`)).toBe(false);
        }
    });

    it("clears on exit and is per tab (sessionStorage)", () => {
        startActAs({ orgId: 7, name: "Acme" });
        expect(window.sessionStorage.getItem("voice42.actAs")).toContain("7");
        expect(window.localStorage.getItem("voice42.actAs")).toBeNull();
        exitActAs();
        expect(getActAs()).toBeNull();
        expect(actAsHeaders("http://h/api/v1/workflow/fetch")).toEqual({});
    });

    it("recognises act-as failures", () => {
        expect(isActAsFailure(403, "act_as_not_allowed")).toBe(true);
        expect(isActAsFailure(404, "organization_not_found")).toBe(true);
        expect(isActAsFailure(403, "other")).toBe(false);
    });
});
