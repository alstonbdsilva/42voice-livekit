"use client";

import { AlertTriangle, CalendarCheck, Check, Copy, Loader2, ShieldCheck } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import type { GoogleCalendarItem, GoogleConnectionStatus } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

type Headers = { headers?: { Authorization?: string | null } };
type Result<T> = Promise<{ data?: T; error?: unknown }>;

/** The calls a provider card needs. Google and Microsoft expose the same set. */
export interface CalendarProviderApi {
    status: (o: Headers) => Result<GoogleConnectionStatus>;
    connect: (o: Headers) => Result<{ auth_url: string }>;
    calendars: (o: Headers) => Result<GoogleCalendarItem[]>;
    select: (o: Headers & { body: { calendar_id: string } }) => Result<GoogleConnectionStatus>;
    test: (o: Headers) => Result<{ success: boolean; message: string }>;
    disconnect: (o: Headers) => Result<{ success: boolean }>;
}

export interface CalendarProviderConfig {
    /** Matches the `provider` value Settings is sent back with. */
    id: "google" | "microsoft";
    /** "Google" */
    label: string;
    /** "Google Calendar" */
    title: string;
    logo: ReactNode;
    description: string;
    /** Where the redirect URI is registered, e.g. "Google Cloud". */
    registerIn: string;
    envVars: [string, string];
    /** Extra sentence in the disconnect dialog. */
    disconnectNote?: string;
    api: CalendarProviderApi;
}

type Action = "connect" | "disconnect" | "test" | "select" | null;

function StatePill({ tone, children }: { tone: "ok" | "warn" | "off"; children: ReactNode }) {
    const styles = {
        ok: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300",
        warn: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300",
        off: "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300",
    }[tone];
    return (
        <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${styles}`}>
            {children}
        </span>
    );
}

export function CalendarProviderCard({ config }: { config: CalendarProviderConfig }) {
    const { id, label, title, logo, description, registerIn, envVars, disconnectNote, api } = config;
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const router = useRouter();
    const searchParams = useSearchParams();

    const [status, setStatus] = useState<GoogleConnectionStatus | null>(null);
    const [calendars, setCalendars] = useState<GoogleCalendarItem[]>([]);
    const [loading, setLoading] = useState(true);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [action, setAction] = useState<Action>(null);
    const [confirmDisconnect, setConfirmDisconnect] = useState(false);
    const [copied, setCopied] = useState(false);
    const handledReturn = useRef(false);

    const authHeaders = useCallback(async () => {
        const token = await getAccessToken();
        return token ? { Authorization: `Bearer ${token}` } : undefined;
    }, [getAccessToken]);

    const load = useCallback(async () => {
        setLoadError(null);
        try {
            const headers = await authHeaders();
            const res = await api.status({ headers });
            if (res.error || !res.data) {
                setLoadError(detailFromError(res.error, "Could not load calendar connection"));
                return;
            }
            setStatus(res.data);
            if (res.data.connected && res.data.status === "active") {
                const list = await api.calendars({ headers });
                setCalendars(list.data ?? []);
            } else {
                setCalendars([]);
            }
        } catch (err) {
            setLoadError(detailFromError(err, "Could not load calendar connection"));
        } finally {
            setLoading(false);
        }
    }, [authHeaders, api]);

    useEffect(() => {
        if (authLoading || !user) return;
        load();
    }, [authLoading, user, load]);

    // The provider sends the browser back here with ?calendar=connected|error&provider=<id>.
    // A missing provider means Google (links from before Microsoft existed).
    useEffect(() => {
        const result = searchParams.get("calendar");
        if (!result || handledReturn.current) return;
        if ((searchParams.get("provider") || "google") !== id) return;
        handledReturn.current = true;
        if (result === "connected") {
            toast.success(`${title} connected.`);
        } else {
            toast.error(searchParams.get("reason") || `Could not connect ${title}.`);
        }
        router.replace("/settings?tab=calendar");
    }, [searchParams, router, id, title]);

    const run = async (name: Exclude<Action, null>, task: () => Promise<void>) => {
        setAction(name);
        try {
            await task();
        } catch (err) {
            toast.error(detailFromError(err, "Something went wrong. Please try again."));
        } finally {
            setAction(null);
        }
    };

    const handleConnect = () =>
        run("connect", async () => {
            const res = await api.connect({ headers: await authHeaders() });
            if (res.error || !res.data) {
                toast.error(detailFromError(res.error, `Could not start the ${label} connection`));
                return;
            }
            window.location.href = res.data.auth_url;
        });

    const handleSelect = (calendarId: string) =>
        run("select", async () => {
            const res = await api.select({
                headers: await authHeaders(),
                body: { calendar_id: calendarId },
            });
            if (res.error || !res.data) {
                toast.error(detailFromError(res.error, "Could not change the calendar"));
                return;
            }
            setStatus(res.data);
            toast.success("Bookings will now go to this calendar.");
        });

    const handleTest = () =>
        run("test", async () => {
            const res = await api.test({ headers: await authHeaders() });
            if (res.error) {
                toast.error(detailFromError(res.error, "The test failed"));
                await load();
                return;
            }
            toast.success(res.data?.message ?? "Connection works.");
        });

    const handleDisconnect = () =>
        run("disconnect", async () => {
            const res = await api.disconnect({ headers: await authHeaders() });
            if (res.error) {
                toast.error(detailFromError(res.error, "Could not disconnect"));
                return;
            }
            setConfirmDisconnect(false);
            toast.success(`${title} disconnected.`);
            await load();
        });

    const copyRedirectUri = async () => {
        if (!status) return;
        try {
            await navigator.clipboard.writeText(status.redirect_uri);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
        } catch {
            toast.error("Could not copy. Select the text and copy it manually.");
        }
    };

    const busy = action !== null;
    const selectId = `calendar-select-${id}`;

    return (
        <Card className="border border-zinc-200 dark:border-zinc-800">
            <CardHeader>
                <CardTitle className="flex items-center gap-2">
                    {logo} {title}
                </CardTitle>
                <CardDescription>{description}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
                {loading ? (
                    <div className="flex justify-center py-8">
                        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                    </div>
                ) : loadError ? (
                    <div className="space-y-3">
                        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600 dark:border-red-900/60 dark:bg-red-950/20 dark:text-red-400">
                            {loadError}
                        </div>
                        <Button variant="outline" size="sm" onClick={() => { setLoading(true); load(); }}>
                            Try again
                        </Button>
                    </div>
                ) : status && !status.configured ? (
                    <div className="space-y-3">
                        <div className="flex items-start gap-2.5 rounded-md border border-amber-200/80 bg-amber-50/60 p-3.5 text-sm text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
                            <div>
                                <p className="font-semibold">{title} is not set up on this server yet</p>
                                <p className="mt-0.5 text-amber-700 dark:text-amber-300">
                                    An administrator needs to add <code>{envVars[0]}</code> and{" "}
                                    <code>{envVars[1]}</code> to the server settings, then restart the API.
                                </p>
                            </div>
                        </div>
                        <div className="space-y-1.5">
                            <p className="text-xs font-medium text-muted-foreground">
                                Authorized redirect URI to register in {registerIn}
                            </p>
                            <div className="flex items-center gap-2">
                                <code className="min-w-0 flex-1 truncate rounded-md border bg-muted px-2.5 py-1.5 text-xs">
                                    {status.redirect_uri}
                                </code>
                                <Button variant="outline" size="sm" onClick={copyRedirectUri} aria-label="Copy redirect URI">
                                    {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                                </Button>
                            </div>
                        </div>
                    </div>
                ) : status && status.connected ? (
                    <div className="space-y-5">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                            <div className="min-w-0">
                                <div className="flex items-center gap-2">
                                    {status.status === "active" ? (
                                        <StatePill tone="ok">Connected</StatePill>
                                    ) : (
                                        <StatePill tone="warn">Needs reconnect</StatePill>
                                    )}
                                    <span className="truncate text-sm font-medium">{status.account_email ?? `${label} account`}</span>
                                </div>
                                {status.time_zone && status.status === "active" && (
                                    <p className="mt-1 text-xs text-muted-foreground">Time zone: {status.time_zone}</p>
                                )}
                            </div>
                        </div>

                        {status.status !== "active" ? (
                            <div className="space-y-3">
                                <div className="flex items-start gap-2.5 rounded-md border border-amber-200/80 bg-amber-50/60 p-3.5 text-sm text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200">
                                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
                                    <div>
                                        <p className="font-semibold">{label} no longer accepts this connection</p>
                                        <p className="mt-0.5 text-amber-700 dark:text-amber-300">
                                            {status.last_error || "Access was removed or expired."} New bookings are still saved in
                                            42Voice, but are not added to {label} until you reconnect.
                                        </p>
                                    </div>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                    <Button onClick={handleConnect} disabled={busy}>
                                        {action === "connect" && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                                        Reconnect {title}
                                    </Button>
                                    <Button variant="outline" onClick={() => setConfirmDisconnect(true)} disabled={busy}>
                                        Disconnect
                                    </Button>
                                </div>
                            </div>
                        ) : (
                            <>
                                <div className="max-w-md space-y-1.5">
                                    <label className="text-xs font-medium text-muted-foreground" htmlFor={selectId}>
                                        Add bookings to this calendar
                                    </label>
                                    <Select
                                        value={status.calendar_id ?? undefined}
                                        onValueChange={handleSelect}
                                        disabled={busy || calendars.length === 0}
                                    >
                                        <SelectTrigger id={selectId}>
                                            <SelectValue placeholder="Choose a calendar" />
                                        </SelectTrigger>
                                        <SelectContent>
                                            {calendars.map((c) => (
                                                <SelectItem key={c.id} value={c.id}>
                                                    {c.name}
                                                    {c.primary ? " (primary)" : ""}
                                                </SelectItem>
                                            ))}
                                        </SelectContent>
                                    </Select>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                    <Button variant="outline" onClick={handleTest} disabled={busy}>
                                        {action === "test" ? (
                                            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                                        ) : (
                                            <CalendarCheck className="mr-2 h-4 w-4" />
                                        )}
                                        Send test event
                                    </Button>
                                    <Button
                                        variant="outline"
                                        className="text-red-600 hover:text-red-700"
                                        onClick={() => setConfirmDisconnect(true)}
                                        disabled={busy}
                                    >
                                        Disconnect
                                    </Button>
                                </div>
                            </>
                        )}
                    </div>
                ) : (
                    <div className="space-y-4">
                        <StatePill tone="off">Not connected</StatePill>
                        <ul className="space-y-1.5 text-sm text-muted-foreground">
                            <li>• New bookings from your voice agents appear in your {title}.</li>
                            <li>• A time you are already busy at is offered to callers as unavailable.</li>
                            <li>• Cancelling or moving a booking here updates the {label} event too.</li>
                        </ul>
                        <Button onClick={handleConnect} disabled={busy}>
                            {action === "connect" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : logo}
                            <span className="ml-2">Connect {title}</span>
                        </Button>
                        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            <ShieldCheck className="h-3.5 w-3.5" />
                            42Voice only creates and edits its own booking events and checks when you are busy. You can
                            disconnect at any time.
                        </p>
                    </div>
                )}
            </CardContent>

            <Dialog open={confirmDisconnect} onOpenChange={setConfirmDisconnect}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>Disconnect {title}?</DialogTitle>
                        <DialogDescription>
                            New bookings will only be saved in 42Voice. Events already in your {title} stay there.
                            {disconnectNote ? ` ${disconnectNote}` : ""}
                        </DialogDescription>
                    </DialogHeader>
                    <DialogFooter>
                        <Button variant="ghost" onClick={() => setConfirmDisconnect(false)}>
                            Cancel
                        </Button>
                        <Button variant="destructive" onClick={handleDisconnect} disabled={busy}>
                            {action === "disconnect" && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                            Disconnect
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </Card>
    );
}
