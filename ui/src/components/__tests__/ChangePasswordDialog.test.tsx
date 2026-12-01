import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChangePasswordDialog } from "../admin/ChangePasswordDialog";

const m = vi.hoisted(() => ({
    setPassword: vi.fn(),
    toastSuccess: vi.fn(),
    toastError: vi.fn(),
    toastWarning: vi.fn(),
}));

const auth = vi.hoisted(() => ({ getAccessToken: async () => "tok" }));
vi.mock("@/lib/auth", () => ({ useAuth: () => auth }));
vi.mock("sonner", () => ({
    toast: { success: m.toastSuccess, error: m.toastError, warning: m.toastWarning },
}));
vi.mock("@/client/sdk.gen", () => ({
    adminSetUserPasswordApiV1SuperuserUsersUserIdPasswordPost: m.setPassword,
}));

function open(onOpenChange = vi.fn()) {
    render(
        <ChangePasswordDialog
            open
            onOpenChange={onOpenChange}
            userId={7}
            userLabel="client@x.com"
            userEmail="client@x.com"
        />,
    );
    return onOpenChange;
}

beforeEach(() => {
    Object.values(m).forEach((fn) => fn.mockReset());
});

describe("Change password (super admin)", () => {
    it("generates a password by default, sends it to that user and tells the admin it was emailed", async () => {
        m.setPassword.mockResolvedValue({
            data: { success: true, email_sent: true, message: "Password changed. The new password was emailed to client@x.com." },
        });
        const onOpenChange = open();

        expect(screen.getAllByText(/client@x\.com/).length).toBeGreaterThan(0);
        fireEvent.click(screen.getByRole("button", { name: /Change & email password/ }));

        await waitFor(() => expect(m.setPassword).toHaveBeenCalledTimes(1));
        const call = m.setPassword.mock.calls[0][0];
        expect(call.path).toEqual({ user_id: 7 });
        expect(call.body).toEqual({ password: null });
        expect(call.headers).toEqual({ Authorization: "Bearer tok" });
        await waitFor(() => expect(m.toastSuccess).toHaveBeenCalled());
        expect(onOpenChange).toHaveBeenCalledWith(false);
    });

    it("does not allow a typed password shorter than 8 characters", () => {
        open();
        fireEvent.click(screen.getByText("I will type one"));
        const submit = screen.getByRole("button", { name: /Change & email password/ }) as HTMLButtonElement;
        expect(submit.disabled).toBe(true);

        fireEvent.change(screen.getByLabelText("New password"), { target: { value: "short" } });
        expect(screen.getByText("Use at least 8 characters.")).toBeTruthy();
        expect(submit.disabled).toBe(true);

        fireEvent.change(screen.getByLabelText("New password"), { target: { value: "longenough1" } });
        expect(submit.disabled).toBe(false);
    });

    it("sends the typed password", async () => {
        m.setPassword.mockResolvedValue({ data: { success: true, email_sent: true, message: "ok" } });
        open();
        fireEvent.click(screen.getByText("I will type one"));
        fireEvent.change(screen.getByLabelText("New password"), { target: { value: "longenough1" } });
        fireEvent.click(screen.getByRole("button", { name: /Change & email password/ }));

        await waitFor(() => expect(m.setPassword).toHaveBeenCalledTimes(1));
        expect(m.setPassword.mock.calls[0][0].body).toEqual({ password: "longenough1" });
    });

    it("shows the password to the admin when the email could not be sent", async () => {
        m.setPassword.mockResolvedValue({
            data: {
                success: true,
                email_sent: false,
                message: "Password changed, but the email could not be sent.",
                temporary_password: "Gen3rated9Pass",
            },
        });
        const onOpenChange = open();
        fireEvent.click(screen.getByRole("button", { name: /Change & email password/ }));

        expect(await screen.findByText("Gen3rated9Pass")).toBeTruthy();
        expect(screen.getByText(/the email was not sent/i)).toBeTruthy();
        expect(m.toastWarning).toHaveBeenCalled();
        // The dialog stays open until the admin has seen the password.
        expect(onOpenChange).not.toHaveBeenCalled();
    });

    it("shows the server's reason when it fails", async () => {
        m.setPassword.mockResolvedValue({ error: { detail: "This user has no email address" } });
        open();
        fireEvent.click(screen.getByRole("button", { name: /Change & email password/ }));
        await waitFor(() => expect(m.toastError).toHaveBeenCalledWith("This user has no email address"));
    });
});
