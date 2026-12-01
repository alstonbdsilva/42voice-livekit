import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import EditCampaignPage from "./page";

const m = vi.hoisted(() => ({
    get: vi.fn(),
    patch: vi.fn(),
    // Stable identities: the page refetches when they change.
    auth: {
        user: { id: 1 },
        loading: false,
        getAccessToken: async () => "tok",
        redirectToLogin: () => {},
    },
    router: { push: vi.fn(), replace: vi.fn() },
}));

vi.mock("@/lib/auth", () => ({ useAuth: () => m.auth }));
vi.mock("next/navigation", () => ({
    useRouter: () => m.router,
    useParams: () => ({ campaignId: "7" }),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("../../CampaignAdvancedSettings", () => ({ default: () => null, getTimezoneValue: () => "UTC" }));
vi.mock("../../CsvUploadSelector", () => ({
    default: ({ onFileUploaded, selectedFileName }: { onFileUploaded: (id: string, name: string) => void; selectedFileName?: string }) => (
        <button type="button" onClick={() => onFileUploaded("campaigns/5/new.csv", "new.csv")}>
            Upload (current: {selectedFileName})
        </button>
    ),
}));
vi.mock("@/client/sdk.gen", () => ({
    getCampaignApiV1CampaignCampaignIdGet: m.get,
    updateCampaignApiV1CampaignCampaignIdPatch: m.patch,
    getCampaignDefaultsApiV1OrganizationsCampaignDefaultsGet: async () => ({
        data: { concurrent_call_limit: 5, from_numbers_count: 1 },
    }),
    listTelephonyConfigurationsApiV1OrganizationsTelephonyConfigsGet: async () => ({
        data: { configurations: [{ id: 10, name: "Twilio", provider: "twilio", phone_number_count: 2 }] },
    }),
    getWorkflowsSummaryApiV1WorkflowSummaryGet: async () => ({ data: [{ id: 1, name: "Front desk" }] }),
}));

const campaign = (state: string) => ({
    id: 7,
    name: "Follow up",
    state,
    workflow_id: 1,
    workflow_name: "Front desk",
    telephony_configuration_id: 10,
    source_id: "campaigns/5/old.csv",
    rate_limit_per_second: 1,
    max_concurrency: null,
    retry_config: { enabled: true, max_retries: 2, retry_delay_seconds: 120, retry_on_busy: true, retry_on_no_answer: true, retry_on_voicemail: true },
    schedule_config: null,
});

const save = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Save Changes" }));
    await waitFor(() => expect(m.patch).toHaveBeenCalled());
    return m.patch.mock.calls[0][0].body;
};

beforeEach(() => {
    m.get.mockReset();
    m.patch.mockReset();
    m.patch.mockResolvedValue({ data: {} });
});

describe("Edit campaign", () => {
    it("replaces the contact file before the campaign starts", async () => {
        m.get.mockResolvedValue({ data: campaign("created") });
        render(<EditCampaignPage />);

        fireEvent.click(await screen.findByRole("button", { name: "Upload (current: old.csv)" }));
        const body = await save();

        expect(body.source_id).toBe("campaigns/5/new.csv");
        // Untouched agent and carrier are not sent.
        expect(body).not.toHaveProperty("workflow_id");
        expect(body).not.toHaveProperty("telephony_configuration_id");
    });

    it("locks the agent, carrier and contacts once it has started", async () => {
        m.get.mockResolvedValue({ data: campaign("running") });
        render(<EditCampaignPage />);

        expect(await screen.findByText(/cannot be changed after the/)).toBeTruthy();
        expect(screen.queryByRole("button", { name: /Upload/ })).toBeNull();
        for (const box of screen.getAllByRole("combobox")) expect(box.hasAttribute("disabled")).toBe(true);

        const body = await save();
        expect(body.name).toBe("Follow up");
        expect(body).not.toHaveProperty("source_id");
    });
});
