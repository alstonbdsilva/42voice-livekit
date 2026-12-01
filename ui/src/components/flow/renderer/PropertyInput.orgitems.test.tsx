import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PropertySpec } from "@/client/types.gen";

import { PropertyInput, type RendererContext } from "./PropertyInput";

const spec = (type: string, name: string, display_name: string) =>
    ({ name, type, display_name, description: "", required: false }) as unknown as PropertySpec;

const context = (hideOrganizationItems: boolean): RendererContext => ({
    tools: [],
    documents: [],
    recordings: [],
    hideOrganizationItems,
});

describe("another organization's agent (super admin editing)", () => {
    it.each([
        ["tool_refs", "tool_uuids", "Tools"],
        ["document_refs", "document_uuids", "Documents"],
        ["recording_ref", "greeting_recording_id", "Greeting recording"],
        ["credential_ref", "credential_uuid", "Credential"],
    ])("hides the %s picker and says why", (type, name, label) => {
        render(<PropertyInput spec={spec(type, name, label)} value={undefined} onChange={() => {}} context={context(true)} />);
        expect(screen.getByText(label)).toBeTruthy();
        expect(screen.getByText(/Managed by this agent's organization/)).toBeTruthy();
    });

    it("leaves ordinary agent settings editable", () => {
        render(
            <PropertyInput
                spec={spec("string", "name", "Name")}
                value="Hospital Booking"
                onChange={() => {}}
                context={context(true)}
            />,
        );
        expect(screen.queryByText(/Managed by this agent's organization/)).toBeNull();
        expect((screen.getByDisplayValue("Hospital Booking") as HTMLInputElement).disabled).toBe(false);
    });
});
