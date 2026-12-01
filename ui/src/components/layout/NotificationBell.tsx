"use client";

import { formatDistanceToNow } from "date-fns";
import { Bell, CheckCheck, Megaphone, PhoneCall, PhoneOff, RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
    getCampaignsApiV1CampaignGet,
    getOrganizationConcurrentCallsApiV1OrganizationsConcurrentCallsGet,
    getUsageHistoryApiV1OrganizationsUsageRunsGet,
} from "@/client/sdk.gen";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useAuth } from "@/lib/auth";
import { type BlockedCall, plansApi } from "@/lib/plansApi";
import { cn } from "@/lib/utils";

const POLL_INTERVAL_MS = 15_000;
const LAST_SEEN_KEY = "notifications:lastSeen";
const MAX_ITEMS = 15;

type Tone = "success" | "danger" | "info" | "warning";

interface NotificationItem {
    id: string;
    title: string;
    description: string;
    time: number;
    href: string;
    tone: Tone;
    kind: "call" | "campaign" | "blocked";
}

const BLOCKED_TITLES: Record<BlockedCall["channel"], string> = {
    inbound: "Incoming call not answered",
    outbound: "Outbound call not placed",
    campaign: "Campaign call not placed",
    web: "Web call did not start",
    chat: "Test chat did not start",
};

function blockedItem(c: BlockedCall): NotificationItem {
    const times = c.count > 1 ? ` (${c.count} times)` : "";
    return {
        id: `blocked-${c.id}`,
        title: `${BLOCKED_TITLES[c.channel]}${times}`,
        description: [c.workflow_name, c.phone_number, "No plan minutes"].filter(Boolean).join(" · "),
        time: new Date(c.last_at).getTime(),
        href: "/plans",
        tone: "danger",
        kind: "blocked",
    };
}

const TONE_CLASS: Record<Tone, string> = {
    success: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
    danger: "bg-rose-500/15 text-rose-600 dark:text-rose-400",
    info: "bg-blue-500/15 text-blue-600 dark:text-blue-400",
    warning: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
};

function formatDuration(seconds: number): string {
    if (!seconds || seconds < 1) return "0s";
    const m = Math.floor(seconds / 60);
    const s = Math.round(seconds % 60);
    return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

function readLastSeen(): number {
    try {
        return Number(window.localStorage.getItem(LAST_SEEN_KEY)) || 0;
    } catch {
        return 0;
    }
}

export function NotificationBell() {
    const router = useRouter();
    const { user, loading: authLoading, getAccessToken } = useAuth();
    // Read through a ref so a new function identity does not restart polling.
    const tokenRef = useRef(getAccessToken);
    tokenRef.current = getAccessToken;
    // Set while calls are refused: shown on top until a plan is bought.
    const [planWarning, setPlanWarning] = useState<string | null>(null);

    const [open, setOpen] = useState(false);
    const [items, setItems] = useState<NotificationItem[]>([]);
    const [activeCalls, setActiveCalls] = useState(0);
    const [lastSeen, setLastSeen] = useState(0);
    const [refreshing, setRefreshing] = useState(false);
    const [loaded, setLoaded] = useState(false);
    const inFlight = useRef(false);

    useEffect(() => {
        setLastSeen(readLastSeen());
    }, []);

    const fetchAll = useCallback(async () => {
        if (inFlight.current) return;
        inFlight.current = true;
        setRefreshing(true);
        try {
            const token = tokenRef.current ? await tokenRef.current().catch(() => null) : null;
            const [callsRes, runsRes, campaignsRes, blockedRes, walletRes] = await Promise.allSettled([
                getOrganizationConcurrentCallsApiV1OrganizationsConcurrentCallsGet(),
                getUsageHistoryApiV1OrganizationsUsageRunsGet({ query: { page: 1, limit: 10 } }),
                getCampaignsApiV1CampaignGet(),
                plansApi.blockedCalls(token),
                plansApi.myWallet(token),
            ]);

            const next: NotificationItem[] = [];

            if (callsRes.status === "fulfilled" && callsRes.value.data) {
                setActiveCalls(callsRes.value.data.active_calls ?? 0);
            }

            if (runsRes.status === "fulfilled" && runsRes.value.data) {
                for (const run of runsRes.value.data.runs) {
                    next.push({
                        id: `run-${run.id}`,
                        title: run.workflow_name || run.name,
                        description: `Call completed · ${formatDuration(run.call_duration_seconds)}`,
                        time: new Date(run.created_at).getTime(),
                        href: `/workflow/${run.workflow_id}/run/${run.id}`,
                        tone: "success",
                        kind: "call",
                    });
                }
            }

            if (campaignsRes.status === "fulfilled" && campaignsRes.value.data) {
                for (const c of campaignsRes.value.data.campaigns) {
                    const stamp = c.completed_at || c.started_at || c.created_at;
                    const progress =
                        c.total_rows != null ? `${c.processed_rows}/${c.total_rows} processed` : `${c.processed_rows} processed`;
                    const failed = c.failed_rows > 0 ? ` · ${c.failed_rows} failed` : "";
                    const tone: Tone =
                        c.state === "completed" ? "success" : c.state === "failed" ? "danger" : c.state === "paused" ? "warning" : "info";
                    next.push({
                        id: `campaign-${c.id}-${c.state}`,
                        title: `Campaign: ${c.name}`,
                        description: `${c.state.charAt(0).toUpperCase()}${c.state.slice(1)} · ${progress}${failed}`,
                        time: new Date(stamp).getTime(),
                        href: `/campaigns/${c.id}`,
                        tone,
                        kind: "campaign",
                    });
                }
            }

            if (blockedRes.status === "fulfilled") {
                for (const call of blockedRes.value?.calls ?? []) next.push(blockedItem(call));
            }

            if (walletRes.status === "fulfilled" && walletRes.value) {
                const wallet = walletRes.value;
                setPlanWarning(
                    wallet.plan_required && wallet.minutes_remaining <= 0
                        ? wallet.has_purchased
                            ? "Your plan minutes are finished. Calls are stopped."
                            : "You have no plan yet. Calls will not start."
                        : null,
                );
            }

            next.sort((a, b) => b.time - a.time);
            setItems(next.slice(0, MAX_ITEMS));
            setLoaded(true);
        } finally {
            inFlight.current = false;
            setRefreshing(false);
        }
    }, []);

    // Poll while signed in; pause while the tab is hidden, refresh on return.
    useEffect(() => {
        if (authLoading || !user) return;
        fetchAll();
        const timer = window.setInterval(() => {
            if (document.visibilityState === "visible") fetchAll();
        }, POLL_INTERVAL_MS);
        const onVisible = () => {
            if (document.visibilityState === "visible") fetchAll();
        };
        document.addEventListener("visibilitychange", onVisible);
        return () => {
            window.clearInterval(timer);
            document.removeEventListener("visibilitychange", onVisible);
        };
    }, [authLoading, user, fetchAll]);

    const unreadCount = useMemo(() => items.filter((i) => i.time > lastSeen).length, [items, lastSeen]);

    const markAllRead = useCallback(() => {
        const now = Date.now();
        setLastSeen(now);
        try {
            window.localStorage.setItem(LAST_SEEN_KEY, String(now));
        } catch {
            /* storage unavailable — badge simply resets on reload */
        }
    }, []);

    if (authLoading || !user) return null;

    return (
        <Popover open={open} onOpenChange={setOpen}>
            <PopoverTrigger asChild>
                <Button
                    variant="ghost"
                    size="icon"
                    aria-label={unreadCount > 0 ? `Notifications (${unreadCount} new)` : "Notifications"}
                    className="relative rounded-sm hover:bg-zinc-100 dark:hover:bg-zinc-900"
                >
                    <Bell className="h-[18px] w-[18px]" />
                    {planWarning && unreadCount === 0 && (
                        <span className="absolute right-1.5 top-1.5 h-2.5 w-2.5 rounded-full bg-amber-500" />
                    )}
                    {unreadCount > 0 && (
                        <span className="absolute right-1 top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-semibold leading-none text-white">
                            {unreadCount > 9 ? "9+" : unreadCount}
                        </span>
                    )}
                </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-[360px] p-0">
                <div className="flex items-center justify-between border-b px-4 py-3">
                    <div>
                        <p className="text-sm font-semibold">Notifications</p>
                        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            <span
                                className={cn(
                                    "h-1.5 w-1.5 rounded-full",
                                    activeCalls > 0 ? "animate-pulse bg-emerald-500" : "bg-zinc-400",
                                )}
                            />
                            {activeCalls > 0
                                ? `${activeCalls} live call${activeCalls === 1 ? "" : "s"} right now`
                                : "No live calls"}
                        </p>
                    </div>
                    <div className="flex items-center gap-1">
                        <Button
                            variant="ghost"
                            size="icon"
                            className="h-8 w-8"
                            aria-label="Refresh notifications"
                            onClick={() => void fetchAll()}
                        >
                            <RefreshCw className={cn("h-4 w-4", refreshing && "animate-spin")} />
                        </Button>
                        <Button
                            variant="ghost"
                            size="icon"
                            className="h-8 w-8"
                            aria-label="Mark all as read"
                            title="Mark all as read"
                            disabled={unreadCount === 0}
                            onClick={markAllRead}
                        >
                            <CheckCheck className="h-4 w-4" />
                        </Button>
                    </div>
                </div>

                {planWarning && (
                    <div role="alert" className="flex items-center gap-3 border-b bg-amber-500/10 px-4 py-3">
                        <PhoneOff className="h-4 w-4 shrink-0 text-amber-600" />
                        <p className="flex-1 text-xs font-medium">{planWarning}</p>
                        <Button
                            size="sm"
                            className="h-7 text-xs"
                            onClick={() => {
                                setOpen(false);
                                router.push("/plans");
                            }}
                        >
                            Buy plan
                        </Button>
                    </div>
                )}

                <div className="max-h-[420px] overflow-y-auto">
                    {!loaded ? (
                        <p className="px-4 py-10 text-center text-sm text-muted-foreground">Loading…</p>
                    ) : items.length === 0 ? (
                        <div className="flex flex-col items-center gap-2 px-4 py-10 text-center text-muted-foreground">
                            <Bell className="h-6 w-6 opacity-40" />
                            <p className="text-sm">You&apos;re all caught up</p>
                            <p className="text-xs">Completed calls and campaign updates will show up here.</p>
                        </div>
                    ) : (
                        <ul className="divide-y">
                            {items.map((item) => {
                                const unread = item.time > lastSeen;
                                const Icon =
                                    item.kind === "campaign" ? Megaphone : item.tone === "danger" ? PhoneOff : PhoneCall;
                                return (
                                    <li key={item.id}>
                                        <button
                                            type="button"
                                            onClick={() => {
                                                setOpen(false);
                                                router.push(item.href);
                                            }}
                                            className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-muted/50"
                                        >
                                            <span
                                                className={cn(
                                                    "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full",
                                                    TONE_CLASS[item.tone],
                                                )}
                                            >
                                                <Icon className="h-4 w-4" />
                                            </span>
                                            <span className="min-w-0 flex-1">
                                                <span className="flex items-center gap-2">
                                                    <span className="truncate text-sm font-medium">{item.title}</span>
                                                    {unread && <span className="h-2 w-2 shrink-0 rounded-full bg-blue-500" />}
                                                </span>
                                                <span className="block truncate text-xs text-muted-foreground">
                                                    {item.description}
                                                </span>
                                                <span className="mt-0.5 block text-[11px] text-muted-foreground/70">
                                                    {formatDistanceToNow(item.time, { addSuffix: true })}
                                                </span>
                                            </span>
                                        </button>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </div>
            </PopoverContent>
        </Popover>
    );
}
