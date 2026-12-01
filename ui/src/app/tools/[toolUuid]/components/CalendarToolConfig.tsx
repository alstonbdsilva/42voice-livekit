"use client";

import { Calendar as CalendarIcon, Check, Clock, Globe, Key, Link as LinkIcon, Loader2, Settings2 } from "lucide-react";
import { useEffect, useState } from "react";

import {
    getGoogleCalendarStatusApiV1CalendarConnectionsGoogleStatusGet,
    getMicrosoftCalendarStatusApiV1CalendarConnectionsMicrosoftStatusGet,
} from "@/client/sdk.gen";
import type { GoogleConnectionStatus } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/lib/auth";

import type { CalendarConfig } from "../../config";

export interface CalendarToolConfigProps {
    name: string;
    onNameChange: (name: string) => void;
    description: string;
    onDescriptionChange: (description: string) => void;
    config: CalendarConfig;
    onConfigChange: (config: CalendarConfig) => void;
}

interface ExternalCalendar {
    name: "Google Calendar" | "Microsoft Calendar";
    status: GoogleConnectionStatus;
}

const TIMEZONES = [
    { value: "UTC", label: "UTC (Coordinated Universal Time)" },
    { value: "America/New_York", label: "Eastern Time (US & Canada - ET)" },
    { value: "America/Chicago", label: "Central Time (US & Canada - CT)" },
    { value: "America/Denver", label: "Mountain Time (US & Canada - MT)" },
    { value: "America/Los_Angeles", label: "Pacific Time (US & Canada - PT)" },
    { value: "Europe/London", label: "London (GMT/BST)" },
    { value: "Europe/Paris", label: "Central European Time (CET/CEST)" },
    { value: "Asia/Kolkata", label: "India Standard Time (IST - +5:30)" },
    { value: "Asia/Dubai", label: "Gulf Standard Time (GST - +4:00)" },
    { value: "Asia/Singapore", label: "Singapore Time (SGT - +8:00)" },
    { value: "Asia/Tokyo", label: "Japan Standard Time (JST - +9:00)" },
    { value: "Australia/Sydney", label: "Australian Eastern Time (AEST/AEDT)" },
];

export function CalendarToolConfig({
    name,
    onNameChange,
    description,
    onDescriptionChange,
    config,
    onConfigChange,
}: CalendarToolConfigProps) {
    const { user, getAccessToken, loading: authLoading } = useAuth();
    // The user's connected external calendars (none, one or both); "unknown" if they could not be read.
    const [external, setExternal] = useState<ExternalCalendar[] | "loading" | "unknown">("loading");

    // Read-only look at the signed-in user's connected calendars (Google, Microsoft), for display.
    useEffect(() => {
        if (authLoading || !user) return;
        let cancelled = false;
        (async () => {
            try {
                const token = await getAccessToken();
                const headers = token ? { Authorization: `Bearer ${token}` } : undefined;
                const [g, m] = await Promise.all([
                    getGoogleCalendarStatusApiV1CalendarConnectionsGoogleStatusGet({ headers }),
                    getMicrosoftCalendarStatusApiV1CalendarConnectionsMicrosoftStatusGet({ headers }),
                ]);
                if (cancelled) return;
                const found: ExternalCalendar[] = [];
                if (g.data?.connected) found.push({ name: "Google Calendar", status: g.data });
                if (m.data?.connected) found.push({ name: "Microsoft Calendar", status: m.data });
                setExternal(found.length === 0 && !g.data && !m.data ? "unknown" : found);
            } catch {
                if (!cancelled) setExternal("unknown");
            }
        })();
        return () => {
            cancelled = true;
        };
    }, [authLoading, user, getAccessToken]);

    const provider = config.provider || "built_in";
    // Cal.com / webhook are kept only for tools that already use them.
    const isLegacyProvider = provider === "cal_com" || provider === "webhook";
    const workingHoursStart = config.workingHoursStart || "09:00";
    const workingHoursEnd = config.workingHoursEnd || "17:00";
    const slotDuration = config.slotDurationMinutes || 30;
    const timezone = config.timezone || "UTC";

    const updateConfig = (updates: Partial<CalendarConfig>) => {
        onConfigChange({
            ...config,
            ...updates,
        });
    };

    return (
        <div className="space-y-6">
            {/* General Info Card */}
            <Card>
                <CardHeader>
                    <CardTitle className="text-lg flex items-center gap-2">
                        <Settings2 className="w-5 h-5 text-primary" />
                        General Information
                    </CardTitle>
                    <CardDescription>
                        Configure basic details for the calendar & scheduling tool.
                    </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                    <div className="space-y-2">
                        <Label htmlFor="calendar-tool-name">Tool Name</Label>
                        <Input
                            id="calendar-tool-name"
                            value={name}
                            onChange={(e) => onNameChange(e.target.value)}
                            placeholder="e.g. Schedule Appointment"
                        />
                    </div>

                    <div className="space-y-2">
                        <Label htmlFor="calendar-tool-description">Description for AI</Label>
                        <p className="text-xs text-muted-foreground">
                            Instruct the AI agent on when and how to invoke this calendar tool.
                        </p>
                        <Textarea
                            id="calendar-tool-description"
                            value={description}
                            onChange={(e) => onDescriptionChange(e.target.value)}
                            placeholder="Use this tool to check available calendar slots and book appointments for the caller."
                            rows={3}
                        />
                    </div>
                </CardContent>
            </Card>

            {/* Where bookings are saved */}
            <Card>
                <CardHeader>
                    <CardTitle className="text-lg flex items-center gap-2">
                        <CalendarIcon className="w-5 h-5 text-primary" />
                        Where bookings are saved
                    </CardTitle>
                    <CardDescription>
                        Every booking is always saved in your 42voice calendar. If you connect Google or Microsoft
                        Calendar, it is added there too.
                    </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                    {!isLegacyProvider && (
                        <>
                            <div className="p-4 rounded-lg bg-zinc-950/5 dark:bg-zinc-900/40 border border-zinc-200 dark:border-zinc-800 text-sm space-y-1">
                                <p className="font-medium text-foreground flex items-center gap-1.5">
                                    <Check className="w-4 h-4 text-emerald-600" />
                                    42voice Workspace Calendar
                                </p>
                                <p className="text-muted-foreground text-xs">
                                    All booked appointments are visible and manageable on your{" "}
                                    <a href="/calendar" className="underline font-medium hover:text-foreground">
                                        Calendar dashboard (/calendar)
                                    </a>
                                    . Always on.
                                </p>
                            </div>

                            <div className="p-4 rounded-lg bg-zinc-950/5 dark:bg-zinc-900/40 border border-zinc-200 dark:border-zinc-800 text-sm space-y-1">
                                {external === "loading" ? (
                                    <p className="text-muted-foreground text-xs flex items-center gap-1.5">
                                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                        Checking your connected calendars...
                                    </p>
                                ) : external !== "unknown" && external.length > 0 ? (
                                    <>
                                        {external.map((cal) =>
                                            cal.status.status === "active" ? (
                                                <div key={cal.name} className="space-y-0.5">
                                                    <p className="font-medium text-foreground flex items-center gap-1.5">
                                                        <Check className="w-4 h-4 text-emerald-600" />
                                                        {cal.name} connected
                                                    </p>
                                                    <p className="text-muted-foreground text-xs">
                                                        New bookings are also added to{" "}
                                                        {cal.status.account_email ?? `your ${cal.name}`}
                                                        {cal.status.calendar_name ? ` (${cal.status.calendar_name})` : ""}, and
                                                        your busy times there are respected.
                                                    </p>
                                                </div>
                                            ) : (
                                                <div key={cal.name} className="space-y-0.5">
                                                    <p className="font-medium text-foreground">{cal.name} needs to be reconnected</p>
                                                    <p className="text-muted-foreground text-xs">
                                                        Bookings are still saved in 42voice.
                                                    </p>
                                                </div>
                                            ),
                                        )}
                                        <p className="text-xs">
                                            <a
                                                href="/settings?tab=calendar"
                                                className="underline font-medium hover:text-foreground"
                                            >
                                                Manage in Settings &rarr; Calendar Connections
                                            </a>
                                        </p>
                                    </>
                                ) : (
                                    <>
                                        <p className="font-medium text-foreground">No external calendar connected</p>
                                        <p className="text-muted-foreground text-xs">
                                            Want bookings in your Google or Microsoft (Outlook) calendar too?{" "}
                                            <a
                                                href="/settings?tab=calendar"
                                                className="underline font-medium hover:text-foreground"
                                            >
                                                Connect it in Settings &rarr; Calendar Connections
                                            </a>
                                            .
                                        </p>
                                    </>
                                )}
                            </div>
                        </>
                    )}

                    {isLegacyProvider && (
                        <div className="p-3 rounded-lg border border-amber-200/80 bg-amber-50/60 dark:border-amber-900/60 dark:bg-amber-950/20 text-xs text-amber-900 dark:text-amber-200 flex flex-wrap items-center justify-between gap-2">
                            <span>
                                This tool uses an older{" "}
                                {provider === "cal_com" ? "Cal.com" : "custom webhook"} setup. It keeps working as it is.
                            </span>
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                onClick={() => updateConfig({ provider: "built_in" })}
                            >
                                Use 42voice calendar instead
                            </Button>
                        </div>
                    )}

                    {provider === "cal_com" && (
                        <div className="space-y-4 pt-2 border-t border-border">
                            <div className="space-y-2">
                                <Label htmlFor="calcom-api-key" className="flex items-center gap-1.5">
                                    <Key className="w-3.5 h-3.5 text-muted-foreground" />
                                    Cal.com API Key
                                </Label>
                                <Input
                                    id="calcom-api-key"
                                    type="password"
                                    value={config.calComApiKey || ""}
                                    onChange={(e) => updateConfig({ calComApiKey: e.target.value })}
                                    placeholder="cal_live_xxxxxxxx..."
                                />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="calcom-event-type">Event Type ID / Slug</Label>
                                <Input
                                    id="calcom-event-type"
                                    value={config.calComEventTypeId || ""}
                                    onChange={(e) => updateConfig({ calComEventTypeId: e.target.value })}
                                    placeholder="e.g. 123456 or 30min-consultation"
                                />
                            </div>
                        </div>
                    )}

                    {provider === "webhook" && (
                        <div className="space-y-4 pt-2 border-t border-border">
                            <div className="space-y-2">
                                <Label htmlFor="calendar-webhook-url" className="flex items-center gap-1.5">
                                    <LinkIcon className="w-3.5 h-3.5 text-muted-foreground" />
                                    Booking Webhook URL
                                </Label>
                                <Input
                                    id="calendar-webhook-url"
                                    type="url"
                                    value={config.webhookUrl || ""}
                                    onChange={(e) => updateConfig({ webhookUrl: e.target.value })}
                                    placeholder="https://api.yourdomain.com/appointments/book"
                                />
                                <p className="text-xs text-muted-foreground">
                                    42voice will send a POST payload with caller details, time, and agent metadata to this URL when booked.
                                </p>
                            </div>
                        </div>
                    )}
                </CardContent>
            </Card>

            {/* Availability & Slot Rules */}
            <Card>
                <CardHeader>
                    <CardTitle className="text-lg flex items-center gap-2">
                        <Clock className="w-5 h-5 text-primary" />
                        Availability & Working Hours
                    </CardTitle>
                    <CardDescription>
                        Define default working hours and appointment durations for AI agents.
                    </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <div className="space-y-2">
                            <Label htmlFor="start-time">Working Hours Start</Label>
                            <Input
                                id="start-time"
                                type="time"
                                value={workingHoursStart}
                                onChange={(e) => updateConfig({ workingHoursStart: e.target.value })}
                            />
                        </div>
                        <div className="space-y-2">
                            <Label htmlFor="end-time">Working Hours End</Label>
                            <Input
                                id="end-time"
                                type="time"
                                value={workingHoursEnd}
                                onChange={(e) => updateConfig({ workingHoursEnd: e.target.value })}
                            />
                        </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <div className="space-y-2">
                            <Label>Slot Duration</Label>
                            <Select
                                value={String(slotDuration)}
                                onValueChange={(val) => updateConfig({ slotDurationMinutes: Number(val) })}
                            >
                                <SelectTrigger>
                                    <SelectValue placeholder="Select duration" />
                                </SelectTrigger>
                                <SelectContent>
                                    <SelectItem value="15">15 Minutes</SelectItem>
                                    <SelectItem value="30">30 Minutes</SelectItem>
                                    <SelectItem value="45">45 Minutes</SelectItem>
                                    <SelectItem value="60">60 Minutes (1 Hour)</SelectItem>
                                </SelectContent>
                            </Select>
                        </div>

                        <div className="space-y-2">
                            <Label className="flex items-center gap-1.5">
                                <Globe className="w-3.5 h-3.5 text-muted-foreground" />
                                Timezone
                            </Label>
                            <Select
                                value={timezone}
                                onValueChange={(val) => updateConfig({ timezone: val })}
                            >
                                <SelectTrigger>
                                    <SelectValue placeholder="Select timezone" />
                                </SelectTrigger>
                                <SelectContent>
                                    {TIMEZONES.map((tz) => (
                                        <SelectItem key={tz.value} value={tz.value}>
                                            {tz.label}
                                        </SelectItem>
                                    ))}
                                </SelectContent>
                            </Select>
                        </div>
                    </div>
                </CardContent>
            </Card>
        </div>
    );
}
