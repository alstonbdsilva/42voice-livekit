import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OtpCodeStep } from "./OtpCodeStep";

const m = vi.hoisted(() => ({ verify: vi.fn() }));
vi.mock("@/client/sdk.gen", () => ({ otpVerifyApiV1AuthOtpVerifyPost: m.verify }));

const renderStep = () =>
    render(
        <OtpCodeStep
            email="a@b.co"
            challengeId="c1"
            resendAfter={30}
            onResend={vi.fn()}
            onVerified={vi.fn()}
            onBack={vi.fn()}
        />,
    );

describe("OtpCodeStep", () => {
    beforeEach(() => m.verify.mockReset());

    it("fills all boxes from a pasted code and auto-submits", async () => {
        m.verify.mockResolvedValue({ data: { token: "t", user: {}, is_new_user: false } });
        renderStep();
        fireEvent.paste(screen.getByLabelText("Digit 1 of 6"), {
            clipboardData: { getData: () => "123 456" },
        });
        await waitFor(() =>
            expect(m.verify).toHaveBeenCalledWith({ body: { challenge_id: "c1", code: "123456" } }),
        );
    });

    it("shows attempts left on a wrong code", async () => {
        m.verify.mockResolvedValue({
            error: { detail: { code: "otp_invalid", attempts_left: 3 } },
        });
        renderStep();
        fireEvent.paste(screen.getByLabelText("Digit 1 of 6"), {
            clipboardData: { getData: () => "111111" },
        });
        expect((await screen.findByRole("alert")).textContent).toContain("3 attempts left");
    });
});
