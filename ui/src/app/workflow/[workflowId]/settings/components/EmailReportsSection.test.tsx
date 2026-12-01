import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resolveWorkflowConfigurations, type WorkflowConfigurations } from "@/types/workflow-configurations";

import { EmailReportsSection, isValidReportEmail, splitEmails } from "./EmailReportsSection";

const m = vi.hoisted(() => ({
    toastSuccess: vi.fn(),
    unsaved: vi.fn(),
}));

vi.mock("sonner", () => ({ toast: { success: m.toastSuccess, error: vi.fn() } }));
vi.mock("@/context/UnsavedChangesContext", () => ({ useUnsavedChanges: m.unsaved }));

const REMINDER = "Publish the agent to apply the changes.";

function setup(saved: string[] = []) {
    const onSave = vi.fn().mockResolvedValue(undefined);
    const config = resolveWorkflowConfigurations({ call_report_emails: saved } as Partial<WorkflowConfigurations>);
    render(
        <EmailReportsSection
            workflowConfigurations={config}
            workflowName="Hospital Appointment Booking"
            onSave={onSave}
            publishReminder={REMINDER}
        />,
    );
    return { onSave, config };
}

const input = () => screen.getByLabelText("Send the same report to") as HTMLInputElement;
const add = (text: string) => {
    fireEvent.change(input(), { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: /Add/ }));
};

beforeEach(() => {
    m.toastSuccess.mockReset();
    m.unsaved.mockReset();
});

describe("email parsing", () => {
    it("splits pasted lists and lower-cases them", () => {
        expect(splitEmails("A@x.com, b@y.org;  c@z.in\nd@w.com")).toEqual(["a@x.com", "b@y.org", "c@z.in", "d@w.com"]);
        expect(splitEmails("   ")).toEqual([]);
    });

    it("accepts normal addresses and rejects obvious mistakes", () => {
        expect(isValidReportEmail("name@company.com")).toBe(true);
        expect(isValidReportEmail("first.last+tag@sub.company.co.in")).toBe(true);
        expect(isValidReportEmail("name@company")).toBe(false);
        expect(isValidReportEmail("name.company.com")).toBe(false);
        expect(isValidReportEmail("na me@company.com")).toBe(false);
    });
});

describe("Email Reports tab", () => {
    it("explains that the owner always gets the report and nobody extra is set by default", () => {
        setup();
        expect(screen.getByText(/always goes to the owner of this agent/i)).toBeTruthy();
        expect(screen.getByText(/No extra recipients/)).toBeTruthy();
        expect((screen.getByRole("button", { name: "Save Email Settings" }) as HTMLButtonElement).disabled).toBe(true);
    });

    it("adds addresses, keeps the config's other settings and saves the list", async () => {
        const { onSave, config } = setup();
        add("Sales@Company.com, boss@company.com");

        expect(screen.getByText("sales@company.com")).toBeTruthy();
        expect(screen.getByText("boss@company.com")).toBeTruthy();
        expect(screen.getByText("Unsaved changes")).toBeTruthy();
        expect(input().value).toBe("");

        fireEvent.click(screen.getByRole("button", { name: "Save Email Settings" }));
        await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
        const [saved, name] = onSave.mock.calls[0];
        expect(saved.call_report_emails).toEqual(["sales@company.com", "boss@company.com"]);
        // Everything else on the agent is passed through untouched.
        expect(saved.max_call_duration).toBe(config.max_call_duration);
        expect(name).toBe("Hospital Appointment Booking");
        await waitFor(() => expect(m.toastSuccess).toHaveBeenCalledWith(`Email settings saved. ${REMINDER}`));
    });

    it("adds on Enter and ignores duplicates", () => {
        setup(["sales@company.com"]);
        fireEvent.change(input(), { target: { value: "SALES@company.com" } });
        fireEvent.keyDown(input(), { key: "Enter" });
        expect(screen.getAllByText("sales@company.com")).toHaveLength(1);
        expect(screen.queryByText("Unsaved changes")).toBeNull();
    });

    it("refuses an invalid address and says which one", () => {
        setup();
        add("good@company.com, not-an-email");
        expect(screen.getByText('"not-an-email" is not a valid email address.')).toBeTruthy();
        // Nothing from that paste was added.
        expect(screen.queryByText("good@company.com")).toBeNull();
    });

    it("shows saved addresses and removes one", async () => {
        const { onSave } = setup(["a@x.com", "b@x.com"]);
        expect(screen.getByText("a@x.com")).toBeTruthy();

        fireEvent.click(screen.getByRole("button", { name: "Remove a@x.com" }));
        expect(screen.queryByText("a@x.com")).toBeNull();

        fireEvent.click(screen.getByRole("button", { name: "Save Email Settings" }));
        await waitFor(() => expect(onSave).toHaveBeenCalled());
        expect(onSave.mock.calls[0][0].call_report_emails).toEqual(["b@x.com"]);
    });

    it("limits the list to 10 addresses", () => {
        const ten = Array.from({ length: 10 }, (_, i) => `user${i}@x.com`);
        setup(ten);
        add("one-more@x.com");
        expect(screen.getByText("You can add up to 10 email addresses.")).toBeTruthy();
        expect(screen.queryByText("one-more@x.com")).toBeNull();
    });

    it("keeps outbound reports off until switched on, and saves the choice", async () => {
        const { onSave } = setup();
        const toggle = screen.getByRole("switch", { name: "Also email reports for outbound calls" });
        expect(toggle.getAttribute("aria-checked")).toBe("false");

        fireEvent.click(toggle);
        fireEvent.click(screen.getByRole("button", { name: "Save Email Settings" }));
        await waitFor(() => expect(onSave).toHaveBeenCalled());
        expect(onSave.mock.calls[0][0].call_report_outbound).toBe(true);
    });

    it("marks the tab as having unsaved changes", () => {
        setup();
        expect(m.unsaved).toHaveBeenLastCalledWith("email", false);
        add("a@x.com");
        expect(m.unsaved).toHaveBeenLastCalledWith("email", true);
    });
});
