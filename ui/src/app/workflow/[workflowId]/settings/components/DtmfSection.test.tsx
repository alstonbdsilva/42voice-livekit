import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { WorkflowConfigurations } from "@/types/workflow-configurations";

import { DtmfSection } from "./DtmfSection";

vi.mock("@/context/UnsavedChangesContext", () => ({
    useUnsavedChanges: () => undefined,
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

describe("DtmfSection", () => {
    it("describes the agent switches as master DTMF controls", () => {
        render(
            <DtmfSection
                workflowConfigurations={{
                    dtmf_send_enabled: false,
                    dtmf_receive_enabled: false,
                } as unknown as WorkflowConfigurations}
                workflowName="Garry"
                onSave={vi.fn()}
                publishReminder="Publish the agent to apply the changes."
            />,
        );

        expect(screen.getByText(/master DTMF controls/i)).toBeTruthy();
        expect(screen.getByText(/cannot turn a switch back on/i)).toBeTruthy();
    });
});
