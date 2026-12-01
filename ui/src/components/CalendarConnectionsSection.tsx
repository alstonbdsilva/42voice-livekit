"use client";

import {
    connectGoogleCalendarApiV1CalendarConnectionsGoogleConnectPost,
    connectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftConnectPost,
    disconnectGoogleCalendarApiV1CalendarConnectionsGoogleDelete,
    disconnectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftDelete,
    getGoogleCalendarStatusApiV1CalendarConnectionsGoogleStatusGet,
    getMicrosoftCalendarStatusApiV1CalendarConnectionsMicrosoftStatusGet,
    listGoogleCalendarsApiV1CalendarConnectionsGoogleCalendarsGet,
    listMicrosoftCalendarsApiV1CalendarConnectionsMicrosoftCalendarsGet,
    selectGoogleCalendarApiV1CalendarConnectionsGoogleCalendarPut,
    selectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftCalendarPut,
    testGoogleCalendarApiV1CalendarConnectionsGoogleTestPost,
    testMicrosoftCalendarApiV1CalendarConnectionsMicrosoftTestPost,
} from "@/client/sdk.gen";

import { CalendarProviderCard,type CalendarProviderConfig } from "./CalendarProviderCard";

function GoogleLogo() {
    return (
        <svg className="h-5 w-5" viewBox="0 0 24 24" aria-hidden>
            <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
            <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
            <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l2.85-2.22.81-.63z" />
            <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z" />
        </svg>
    );
}

function MicrosoftLogo() {
    return (
        <svg className="h-5 w-5" viewBox="0 0 24 24" aria-hidden>
            <path fill="#F25022" d="M2 2h9.5v9.5H2z" />
            <path fill="#7FBA00" d="M12.5 2H22v9.5h-9.5z" />
            <path fill="#00A4EF" d="M2 12.5h9.5V22H2z" />
            <path fill="#FFB900" d="M12.5 12.5H22V22h-9.5z" />
        </svg>
    );
}

const GOOGLE: CalendarProviderConfig = {
    id: "google",
    label: "Google",
    title: "Google Calendar",
    logo: <GoogleLogo />,
    description:
        "Connect your own Google Calendar. Every booking your voice agents make is added to it, and your busy times are checked so callers are never double-booked. Bookings are always saved in 42Voice too.",
    registerIn: "Google Cloud",
    envVars: ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"],
    api: {
        status: getGoogleCalendarStatusApiV1CalendarConnectionsGoogleStatusGet,
        connect: connectGoogleCalendarApiV1CalendarConnectionsGoogleConnectPost,
        calendars: listGoogleCalendarsApiV1CalendarConnectionsGoogleCalendarsGet,
        select: selectGoogleCalendarApiV1CalendarConnectionsGoogleCalendarPut,
        test: testGoogleCalendarApiV1CalendarConnectionsGoogleTestPost,
        disconnect: disconnectGoogleCalendarApiV1CalendarConnectionsGoogleDelete,
    },
};

const MICROSOFT: CalendarProviderConfig = {
    id: "microsoft",
    label: "Microsoft",
    title: "Microsoft Calendar",
    logo: <MicrosoftLogo />,
    description:
        "Connect your own Outlook / Microsoft 365 calendar. Every booking your voice agents make is added to it, and your busy times are checked so callers are never double-booked. Bookings are always saved in 42Voice too. If you also connect Google Calendar, bookings go to both.",
    registerIn: "Azure (App registration, Authentication, Web)",
    envVars: ["MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET"],
    disconnectNote:
        "To also remove 42Voice's access on the Microsoft side, remove it in your Microsoft account's app permissions.",
    api: {
        status: getMicrosoftCalendarStatusApiV1CalendarConnectionsMicrosoftStatusGet,
        connect: connectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftConnectPost,
        calendars: listMicrosoftCalendarsApiV1CalendarConnectionsMicrosoftCalendarsGet,
        select: selectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftCalendarPut,
        test: testMicrosoftCalendarApiV1CalendarConnectionsMicrosoftTestPost,
        disconnect: disconnectMicrosoftCalendarApiV1CalendarConnectionsMicrosoftDelete,
    },
};

export function GoogleCalendarCard() {
    return <CalendarProviderCard config={GOOGLE} />;
}

export function MicrosoftCalendarCard() {
    return <CalendarProviderCard config={MICROSOFT} />;
}

/** Settings > Calendar Connections: one card per supported calendar. */
export function CalendarConnectionsSection() {
    return (
        <div className="space-y-6">
            <GoogleCalendarCard />
            <MicrosoftCalendarCard />
        </div>
    );
}
