import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { WorkflowConfigurations } from "@/types/workflow-configurations";

import { VoiceConfigurationSection } from "./VoiceConfigurationSection";

const getVoices = vi.hoisted(() => vi.fn());

vi.mock("@/client/sdk.gen", () => ({
    getAgentVoicesApiV1UserConfigurationsAgentVoicesGet: getVoices,
}));
vi.mock("@/lib/auth", () => {
    const user = { id: 1 };
    return { useAuth: () => ({ user, loading: false }) };
});
vi.mock("@/context/UnsavedChangesContext", () => ({ useUnsavedChanges: () => {} }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const VOICES = [
    { voice_id: "abc", name: "Anika", gender: "female", accent: "indian" },
    { voice_id: "def", name: "George", gender: "male", accent: "british" },
];

function setup(configurations: Record<string, unknown> = {}) {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
        <VoiceConfigurationSection
            workflowConfigurations={{ max_call_duration: 300, ...configurations } as unknown as WorkflowConfigurations}
            workflowName="Agent"
            onSave={onSave}
            publishReminder="Publish."
        />,
    );
    return { onSave };
}

const save = () => screen.getByRole("button", { name: "Save Voice" }) as HTMLButtonElement;

beforeEach(() => {
    getVoices.mockResolvedValue({ data: { available: true, voices: VOICES } });
});
afterEach(() => {
    cleanup();
    vi.clearAllMocks();
});

describe("VoiceConfigurationSection", () => {
    it("starts on the default voice with nothing to save", () => {
        setup();
        expect(screen.getByRole("radio", { name: "Default voice" }).getAttribute("aria-checked")).toBe("true");
        expect(save().disabled).toBe(true);
    });

    it("saves the picked voice and keeps the other settings", async () => {
        const { onSave } = setup();
        fireEvent.click(screen.getByRole("radio", { name: "ElevenLabs voice" }));
        expect(save().disabled).toBe(true); // no voice picked yet

        fireEvent.click(await screen.findByText("George"));
        fireEvent.click(save());

        await waitFor(() => expect(onSave).toHaveBeenCalled());
        expect(onSave.mock.calls[0][0]).toEqual({
            max_call_duration: 300,
            agent_voice: { provider: "elevenlabs", voice_id: "def", voice_name: "George", speed: 1 },
        });
    });

    it("removes the voice when going back to default", async () => {
        const { onSave } = setup({ agent_voice: { provider: "elevenlabs", voice_id: "abc", voice_name: "Anika" } });
        fireEvent.click(screen.getByRole("radio", { name: "Default voice" }));
        fireEvent.click(save());

        await waitFor(() => expect(onSave).toHaveBeenCalled());
        expect(onSave.mock.calls[0][0]).toEqual({ max_call_duration: 300 });
    });

    it("saves the chosen speed, limited to the supported range", async () => {
        const { onSave } = setup();
        fireEvent.click(screen.getByRole("radio", { name: "ElevenLabs voice" }));
        fireEvent.click(await screen.findByText("Anika"));
        const slider = screen.getByLabelText("Speaking speed") as HTMLInputElement;
        expect([slider.min, slider.max]).toEqual(["0.7", "1.2"]);
        fireEvent.change(slider, { target: { value: "1.15" } });
        fireEvent.click(save());
        await waitFor(() => expect(onSave).toHaveBeenCalled());
        expect(onSave.mock.calls[0][0].agent_voice.speed).toBe(1.15);
    });

    it("filters voices by gender", async () => {
        setup();
        fireEvent.click(screen.getByRole("radio", { name: "ElevenLabs voice" }));
        await screen.findByText("George");
        fireEvent.click(screen.getByRole("button", { name: "female" }));
        expect(screen.queryByText("George")).toBeNull();
        expect(screen.getByText("Anika")).toBeTruthy();
    });

    it("filters voices by the search text", async () => {
        setup();
        fireEvent.click(screen.getByRole("radio", { name: "ElevenLabs voice" }));
        await screen.findByText("George");
        fireEvent.change(screen.getByLabelText("Search voices"), { target: { value: "indian" } });
        expect(screen.queryByText("George")).toBeNull();
        expect(screen.getByText("Anika")).toBeTruthy();
    });

    it("explains when the server has no key", async () => {
        getVoices.mockResolvedValue({ data: { available: false, voices: [] } });
        setup();
        fireEvent.click(screen.getByRole("radio", { name: "ElevenLabs voice" }));
        expect(await screen.findByText(/not set up on this server/)).toBeTruthy();
    });

    it("shows the reason when voices cannot be loaded", async () => {
        getVoices.mockResolvedValue({ error: { detail: "ElevenLabs refused the API key." } });
        setup();
        fireEvent.click(screen.getByRole("radio", { name: "ElevenLabs voice" }));
        expect(await screen.findByText("ElevenLabs refused the API key.")).toBeTruthy();
    });
});
