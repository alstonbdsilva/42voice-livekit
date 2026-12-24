import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DEFAULT_DTMF_TOOL_CONFIG, DtmfToolConfig } from "./DtmfToolConfig";

describe("DtmfToolConfig", () => {
    it("renders send and receive controls with default aggregation settings", () => {
        render(
            <DtmfToolConfig
                name="Send DTMF"
                onNameChange={vi.fn()}
                description="Press keys"
                onDescriptionChange={vi.fn()}
                config={DEFAULT_DTMF_TOOL_CONFIG}
                onConfigChange={vi.fn()}
            />,
        );

        expect(screen.getByDisplayValue("Send DTMF")).toBeTruthy();
        expect(screen.getByLabelText("Send keypad digits")).toBeTruthy();
        expect(screen.getByLabelText("Receive caller keypad input")).toBeTruthy();
        expect(screen.getByLabelText("Inter-digit timeout (seconds)")).toHaveProperty("value", "2");
        expect(screen.getByLabelText("End key")).toHaveProperty("value", "#");
        expect(screen.getByLabelText("Received input prefix")).toHaveProperty("value", "DTMF: ");
    });
});
