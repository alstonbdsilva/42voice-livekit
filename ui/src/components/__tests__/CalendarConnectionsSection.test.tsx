import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { GoogleConnectionStatus } from "@/client/types.gen";

import {
    CalendarConnectionsSection,
    GoogleCalendarCard,
    MicrosoftCalendarCard,
} from "../CalendarConnectionsSection";

const api = vi.hoisted(() => ({
    status: vi.fn(),
    connect: vi.fn(),
    calendars: vi.fn(),
    select: vi.fn(),
    test: vi.fn(),
    disconnect: vi.fn(),
    msStatus: vi.fn(),
    msConnect: vi.fn(),
    msCalendars: vi.fn(),
    msSelect: vi.fn(),
    msTest: vi.fn(),
    msDisconnect: vi.fn(),
    toastError: vi.fn(),
    toastSuccess: vi.fn(),
    replace: vi.fn(),
    search: new URLSearchParams(),
}));

// Same object every render, like the real provider, so effects don't re-run.
const auth = vi.hoisted(() => ({
    user: { id: "1" },
    loading: false,
    getAccessToken: async () => "tok",
}));
vi.mock("@/lib/auth", () => ({ useAuth: () => auth }));
vi.mock("next/navigation", () => ({
    useRouter: () => ({ replace: api.replace }),
    useSearchParams: () => api.search,
}));
vi.mock("sonner", () => ({ toast: { error: api.toastError, success: api.toastSuccess } }));
vi.mock("@/client/sdk.gen", () => ({
    getGoogleCalendarStatusApiV1CalendarConnectionsGoogleStatusGet: api.status,
    connectGoogleCalendarApiV1CalendarConnectionsGoogleConnectPost: api.connect,
    listGoogleCalendarsApiV1CalendarConnectionsGoogleCalendarsGet: api.calendars,
    selectGoogleCalendarApiV1CalendarConnectionsGoogleCalendarPut: api.select,
    testGoogleCalendarApiV1CalendarConnectionsGoogleTestPost: api.test,
    disconnectGoogleCalendarApiV1CalendarConnectionsGoogleDelete: api.disconnect,
    getMicrosoftCalendarStatusApiV1CalendarConnectionsMicrosoftStatusGet: api.msStatus,
    connectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftConnectPost: api.msConnect,
    listMicrosoftCalendarsApiV1CalendarConnectionsMicrosoftCalendarsGet: api.msCalendars,
    selectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftCalendarPut: api.msSelect,
    testMicrosoftCalendarApiV1CalendarConnectionsMicrosoftTestPost: api.msTest,
    disconnectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftDelete: api.msDisconnect,
}));

const base: GoogleConnectionStatus = {
    configured: true,
    connected: false,
    redirect_uri: "https://app.test/api/v1/calendar-connections/google/callback",
};

beforeEach(() => {
    Object.values(api).forEach((fn) => typeof fn === "function" && "mockReset" in fn && fn.mockReset());
    api.search = new URLSearchParams();
    api.calendars.mockResolvedValue({ data: [{ id: "me@x.com", name: "Me", primary: true, time_zone: "UTC" }] });
});

describe("Calendar connections (Google)", () => {
    it("tells the user the server is not set up and shows the redirect URI to register", async () => {
        api.status.mockResolvedValue({ data: { ...base, configured: false } });
        render(<GoogleCalendarCard />);

        await waitFor(() => expect(screen.getByText(/not set up on this server yet/i)).toBeTruthy());
        expect(screen.getByText(base.redirect_uri)).toBeTruthy();
        expect(screen.queryByText("Connect Google Calendar")).toBeNull();
    });

    it("offers Connect when nothing is connected and sends the user to Google", async () => {
        api.status.mockResolvedValue({ data: base });
        api.connect.mockResolvedValue({ data: { auth_url: "about:blank#google-consent" } });
        render(<GoogleCalendarCard />);

        const button = await screen.findByText("Connect Google Calendar");
        expect(screen.getByText("Not connected")).toBeTruthy();
        fireEvent.click(button);

        await waitFor(() => expect(api.connect).toHaveBeenCalledTimes(1));
        // The token is passed explicitly, like every other authenticated page.
        expect(api.connect.mock.calls[0][0].headers).toEqual({ Authorization: "Bearer tok" });
    });

    it("shows the connected account with test and disconnect actions", async () => {
        api.status.mockResolvedValue({
            data: {
                ...base,
                connected: true,
                status: "active",
                account_email: "owner@gmail.com",
                calendar_id: "me@x.com",
                calendar_name: "Me",
                time_zone: "Asia/Kolkata",
            },
        });
        api.test.mockResolvedValue({ data: { success: true, message: "Connection works." } });
        render(<GoogleCalendarCard />);

        expect(await screen.findByText("owner@gmail.com")).toBeTruthy();
        expect(screen.getByText("Connected")).toBeTruthy();
        expect(screen.getByText(/Asia\/Kolkata/)).toBeTruthy();

        fireEvent.click(screen.getByText("Send test event"));
        await waitFor(() => expect(api.toastSuccess).toHaveBeenCalledWith("Connection works."));
    });

    it("asks before disconnecting, then disconnects", async () => {
        api.status
            .mockResolvedValueOnce({
                data: { ...base, connected: true, status: "active", account_email: "o@g.com", calendar_id: "me@x.com" },
            })
            .mockResolvedValue({ data: base });
        api.disconnect.mockResolvedValue({ data: { success: true } });
        render(<GoogleCalendarCard />);

        fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
        expect(await screen.findByText("Disconnect Google Calendar?")).toBeTruthy();
        expect(api.disconnect).not.toHaveBeenCalled();

        const buttons = screen.getAllByRole("button", { name: "Disconnect" });
        fireEvent.click(buttons[buttons.length - 1]);
        await waitFor(() => expect(api.disconnect).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(screen.getByText("Not connected")).toBeTruthy());
    });

    it("asks to reconnect when Google revoked access, and says bookings are still saved", async () => {
        api.status.mockResolvedValue({
            data: {
                ...base,
                connected: true,
                status: "needs_reconnect",
                account_email: "o@g.com",
                last_error: "Token has been expired or revoked.",
            },
        });
        render(<GoogleCalendarCard />);

        expect(await screen.findByText("Needs reconnect")).toBeTruthy();
        expect(screen.getByText(/Token has been expired or revoked/)).toBeTruthy();
        expect(screen.getByText(/still saved in/i)).toBeTruthy();
        expect(screen.getByText("Reconnect Google Calendar")).toBeTruthy();
        // No calendar list is fetched for a dead connection.
        expect(api.calendars).not.toHaveBeenCalled();
    });

    it("reports the result when Google sends the user back", async () => {
        api.search = new URLSearchParams("calendar=error&reason=Google%20access%20was%20not%20granted.");
        api.status.mockResolvedValue({ data: base });
        render(<GoogleCalendarCard />);

        await waitFor(() => expect(api.toastError).toHaveBeenCalledWith("Google access was not granted."));
        expect(api.replace).toHaveBeenCalledWith("/settings?tab=calendar");
    });

    it("shows the error and a retry when the status cannot be loaded", async () => {
        api.status.mockResolvedValue({ error: { detail: "Not allowed" } });
        render(<GoogleCalendarCard />);
        await waitFor(() => expect(screen.getByText("Not allowed")).toBeTruthy());
        expect(screen.getByText("Try again")).toBeTruthy();
    });
});

describe("Calendar connections (Microsoft)", () => {
    const msBase: GoogleConnectionStatus = {
        configured: true,
        connected: false,
        redirect_uri: "https://app.test/api/v1/calendar-connections/microsoft/callback",
    };

    beforeEach(() => {
        api.msCalendars.mockResolvedValue({
            data: [{ id: "cal-1", name: "Calendar", primary: true, time_zone: null }],
        });
    });

    it("tells the user it is not set up and names the Microsoft settings to add", async () => {
        api.msStatus.mockResolvedValue({ data: { ...msBase, configured: false } });
        render(<MicrosoftCalendarCard />);

        await waitFor(() => expect(screen.getByText(/not set up on this server yet/i)).toBeTruthy());
        expect(screen.getByText("MICROSOFT_CLIENT_ID")).toBeTruthy();
        expect(screen.getByText(msBase.redirect_uri)).toBeTruthy();
        expect(screen.getByText(/Azure/)).toBeTruthy();
    });

    it("offers Connect and uses the Microsoft endpoint with the user's token", async () => {
        api.msStatus.mockResolvedValue({ data: msBase });
        api.msConnect.mockResolvedValue({ data: { auth_url: "about:blank#ms-consent" } });
        render(<MicrosoftCalendarCard />);

        fireEvent.click(await screen.findByText("Connect Microsoft Calendar"));
        await waitFor(() => expect(api.msConnect).toHaveBeenCalledTimes(1));
        expect(api.msConnect.mock.calls[0][0].headers).toEqual({ Authorization: "Bearer tok" });
        expect(api.connect).not.toHaveBeenCalled();
    });

    it("shows the connected Outlook account, tests it and disconnects it", async () => {
        api.msStatus
            .mockResolvedValueOnce({
                data: {
                    ...msBase,
                    connected: true,
                    status: "active",
                    account_email: "me@corp.com",
                    calendar_id: "cal-1",
                    calendar_name: "Calendar",
                    time_zone: "Asia/Kolkata",
                },
            })
            .mockResolvedValue({ data: msBase });
        api.msTest.mockResolvedValue({ data: { success: true, message: "Connection works." } });
        api.msDisconnect.mockResolvedValue({ data: { success: true } });
        render(<MicrosoftCalendarCard />);

        expect(await screen.findByText("me@corp.com")).toBeTruthy();
        fireEvent.click(screen.getByText("Send test event"));
        await waitFor(() => expect(api.msTest).toHaveBeenCalledTimes(1));
        expect(api.test).not.toHaveBeenCalled();

        fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
        expect(await screen.findByText("Disconnect Microsoft Calendar?")).toBeTruthy();
        const buttons = screen.getAllByRole("button", { name: "Disconnect" });
        fireEvent.click(buttons[buttons.length - 1]);
        await waitFor(() => expect(api.msDisconnect).toHaveBeenCalledTimes(1));
        expect(api.disconnect).not.toHaveBeenCalled();
    });

    it("only the card for the returning provider reacts to the redirect result", async () => {
        api.search = new URLSearchParams("calendar=connected&provider=microsoft");
        api.status.mockResolvedValue({ data: base });
        api.msStatus.mockResolvedValue({ data: msBase });
        render(<CalendarConnectionsSection />);

        await waitFor(() => expect(api.toastSuccess).toHaveBeenCalledWith("Microsoft Calendar connected."));
        expect(api.toastSuccess).toHaveBeenCalledTimes(1);
        expect(screen.getByText("Connect Google Calendar")).toBeTruthy();
    });
});
