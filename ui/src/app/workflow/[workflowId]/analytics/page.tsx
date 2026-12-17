"use client";

import {
    Activity,
    ArrowLeft,
    ArrowRight,
    Clock,
    Coins,
    ExternalLink,
    Loader2,
    PhoneCall,
    PhoneIncoming,
    PhoneOutgoing,
    RefreshCw,
    Settings,
    ShieldCheck,
    Timer,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
    Area,
    AreaChart,
    Bar,
    BarChart,
    CartesianGrid,
    Cell,
    Pie,
    PieChart,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from "recharts";
import { toast } from "sonner";

import { getWorkflowAnalyticsApiV1WorkflowWorkflowIdAnalyticsGet } from "@/client/sdk.gen";
import type { AnalyticsKpisResponse, WorkflowAnalyticsResponse } from "@/client/types.gen";
import {
    AXIS_TICK,
    ChartLegend,
    ChartTooltip,
    COLORS,
    formatDuration,
    formatNumber,
    GRID_STROKE,
    LiveBadge,
    LiveDot,
    Panel,
    StatCard,
    StatusPill,
} from "@/components/dashboard/primitives";
import { Button } from "@/components/ui/button";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";

import { LatencyPanel } from "./LatencyPanel";

const RANGES = [7, 14, 30, 90] as const;
const REFRESH_MS = 15_000;
const GRID = <CartesianGrid strokeDasharray="3 3" stroke={GRID_STROKE} strokeOpacity={0.1} vertical={false} />;
const PALETTE = [COLORS.emerald, COLORS.blue, COLORS.amber, COLORS.violet, COLORS.cyan, COLORS.rose, COLORS.slate];

function pctChange(current: number, previous: number): number | undefined {
    if (!previous) return current ? 100 : undefined;
    return ((current - previous) / previous) * 100;
}

function prettyDisposition(name: string): string {
    return name.replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function shortDate(iso: string): string {
    return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatHour(h: number): string {
    return `${h.toString().padStart(2, "0")}:00`;
}

export default function WorkflowAnalyticsPage() {
    const params = useParams<{ workflowId: string }>();
    const router = useRouter();
    const workflowId = Number(params.workflowId);
    const { user, loading: authLoading } = useAuth();

    const [days, setDays] = useState<(typeof RANGES)[number]>(14);
    const [data, setData] = useState<WorkflowAnalyticsResponse | null>(null);
    const [loading, setLoading] = useState(true);
    const [refreshing, setRefreshing] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [auto, setAuto] = useState(true);
    const inFlight = useRef(false);

    const load = useCallback(
        async (silent = false) => {
            if (inFlight.current || Number.isNaN(workflowId)) return;
            inFlight.current = true;
            if (silent) setRefreshing(true);
            try {
                const res = await getWorkflowAnalyticsApiV1WorkflowWorkflowIdAnalyticsGet({
                    path: { workflow_id: workflowId },
                    // JS offset is minutes *behind* UTC; the API wants minutes east.
                    query: { days, tz_offset_minutes: -new Date().getTimezoneOffset() },
                });
                if (res.error || !res.data) {
                    const msg = detailFromError(res.error, "Failed to load agent analytics");
                    setError(msg);
                    if (!silent) toast.error(msg);
                    return;
                }
                setData(res.data);
                setError(null);
            } catch (err) {
                const msg = detailFromError(err, "Network error loading agent analytics");
                setError(msg);
                if (!silent) toast.error(msg);
            } finally {
                inFlight.current = false;
                setLoading(false);
                setRefreshing(false);
            }
        },
        [workflowId, days],
    );

    // Initial load + reload when the range changes (auth must be ready first).
    useEffect(() => {
        if (authLoading || !user) return;
        setLoading(true);
        load();
    }, [authLoading, user, load]);

    // Live refresh while the tab is visible.
    useEffect(() => {
        if (authLoading || !user || !auto) return;
        const timer = window.setInterval(() => {
            if (document.visibilityState === "visible") load(true);
        }, REFRESH_MS);
        return () => window.clearInterval(timer);
    }, [authLoading, user, auto, load]);

    const dailyChart = useMemo(
        () =>
            (data?.daily ?? []).map((d) => ({
                ...d,
                label: shortDate(d.date),
                answerRate: d.inbound + d.outbound ? Math.round((d.completed / (d.inbound + d.outbound)) * 100) : 0,
            })),
        [data],
    );

    const dispositionChart = useMemo(
        () => (data?.dispositions ?? []).map((d, i) => ({ name: prettyDisposition(d.name), value: d.count, color: PALETTE[i % PALETTE.length] })),
        [data],
    );
    const dispositionTotal = dispositionChart.reduce((s, d) => s + d.value, 0);

    const peakHour = useMemo(() => {
        const hourly = data?.hourly ?? [];
        const best = hourly.reduce((a, b) => (b.calls > a.calls ? b : a), { hour: 0, calls: 0 });
        return best.calls > 0 ? best : null;
    }, [data]);

    const topDisposition = dispositionChart[0];

    if (loading && !data) {
        return (
            <div className="flex min-h-[60vh] items-center justify-center">
                <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </div>
        );
    }

    if (error && !data) {
        return (
            <div className="container mx-auto px-4 py-8">
                <Link href="/workflow" className="mb-4 inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
                    <ArrowLeft className="mr-1.5 h-4 w-4" /> Back to agents
                </Link>
                <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-600">{error}</div>
            </div>
        );
    }

    if (!data) return null;

    const k: AnalyticsKpisResponse = data.kpis;
    const p: AnalyticsKpisResponse = data.previous;
    const hasData = k.total_calls > 0;
    const spark = (key: "minutes" | "completed") => dailyChart.map((d) => d[key]);
    const totalSpark = dailyChart.map((d) => d.inbound + d.outbound);

    return (
        <div className="container mx-auto px-4 py-8">
            {/* Header */}
            <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                <div>
                    <Link href="/workflow" className="mb-3 inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
                        <ArrowLeft className="mr-1.5 h-4 w-4" /> Back to agents
                    </Link>
                    <div className="flex flex-wrap items-center gap-2">
                        <h1 className="text-2xl font-bold">{data.workflow_name}</h1>
                        <StatusPill tone={data.workflow_status === "active" ? "success" : "neutral"}>{data.workflow_status}</StatusPill>
                        {(k.active_now ?? 0) > 0 && <LiveBadge label={`${k.active_now} on call`} />}
                    </div>
                    <p className="mt-1 text-sm text-muted-foreground">
                        Performance, call outcomes and recent conversations for this agent • Agent #{data.workflow_id}
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-1 rounded-sm border border-zinc-200 p-0.5 dark:border-zinc-800">
                        {RANGES.map((d) => (
                            <button
                                key={d}
                                type="button"
                                onClick={() => setDays(d)}
                                className={cn(
                                    "rounded-sm px-2.5 py-1 text-xs font-medium transition-colors",
                                    d === days ? "bg-zinc-950 text-white dark:bg-white dark:text-zinc-950" : "text-muted-foreground hover:bg-zinc-100 dark:hover:bg-zinc-900",
                                )}
                            >
                                {d}d
                            </button>
                        ))}
                    </div>
                    <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setAuto((a) => !a)}
                        className={cn("h-8 rounded-sm text-xs", auto && "border-emerald-500/40 text-emerald-600 dark:text-emerald-400")}
                        title="Refresh automatically every 15 seconds"
                    >
                        <span className="mr-1.5">{auto ? <LiveDot /> : <span className="block h-2 w-2 rounded-full bg-zinc-400" />}</span>
                        Auto-refresh {auto ? "on" : "off"}
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => load(true)} className="h-8 rounded-sm text-xs" aria-label="Refresh now">
                        <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
                    </Button>
                    <Button variant="outline" size="sm" asChild className="h-8 rounded-sm text-xs">
                        <Link href={`/workflow/${data.workflow_id}/settings`}>
                            <Settings className="mr-1.5 h-3.5 w-3.5" /> Settings
                        </Link>
                    </Button>
                    <Button size="sm" asChild className="h-8 rounded-sm text-xs">
                        <Link href={`/workflow/${data.workflow_id}`}>Edit agent</Link>
                    </Button>
                </div>
            </div>

            <div className="space-y-6">
                {/* KPI cards */}
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    <StatCard title={`Calls (${days}d)`} value={formatNumber(k.total_calls)} icon={PhoneCall} delta={pctChange(k.total_calls, p.total_calls)} hint="vs prev period" spark={totalSpark} />
                    <StatCard title="Success rate" value={`${k.success_rate}%`} icon={ShieldCheck} delta={pctChange(k.success_rate, p.success_rate)} hint={`${k.completed_calls} completed`} spark={spark("completed")} sparkColor={COLORS.emerald} />
                    <StatCard title="Talk time" value={`${formatNumber(Math.round(k.total_minutes))} min`} icon={Clock} delta={pctChange(k.total_minutes, p.total_minutes)} hint="vs prev period" spark={spark("minutes")} sparkColor={COLORS.cyan} />
                    <StatCard title="Avg call length" value={formatDuration(k.avg_duration_seconds)} icon={Timer} delta={pctChange(k.avg_duration_seconds, p.avg_duration_seconds)} hint="answered calls" />
                    <StatCard title="Inbound" value={formatNumber(k.inbound_calls)} icon={PhoneIncoming} delta={undefined} hint={k.total_calls ? `${Math.round((k.inbound_calls / k.total_calls) * 100)}% of calls` : undefined} sparkColor={COLORS.emerald} />
                    <StatCard title="Outbound" value={formatNumber(k.outbound_calls)} icon={PhoneOutgoing} hint={k.total_calls ? `${Math.round((k.outbound_calls / k.total_calls) * 100)}% of calls` : undefined} />
                    <StatCard title="Answered calls" value={formatNumber(k.answered_calls)} icon={Activity} hint={k.total_calls ? `${Math.round((k.answered_calls / k.total_calls) * 100)}% pickup` : undefined} />
                    <StatCard title="Spend" value={k.total_cost_usd ? `$${k.total_cost_usd.toFixed(2)}` : "—"} icon={Coins} delta={k.total_cost_usd ? pctChange(k.total_cost_usd, p.total_cost_usd) : undefined} invertDelta hint={k.total_cost_usd ? "vs prev period" : "no billing data"} />
                </div>

                {!hasData ? (
                    <Panel title="No calls yet" description={`This agent has no calls in the last ${days} days.`}>
                        <div className="flex flex-col items-center gap-3 py-8 text-center">
                            <PhoneCall className="h-8 w-8 text-muted-foreground/50" />
                            <p className="max-w-md text-sm text-muted-foreground">
                                Place a test call or assign this agent to a phone number. Calls, outcomes and charts will appear here automatically.
                            </p>
                            <Button asChild size="sm" className="h-8 rounded-sm text-xs">
                                <Link href={`/workflow/${data.workflow_id}`}>Open the agent</Link>
                            </Button>
                        </div>
                    </Panel>
                ) : (
                    <>
                        {/* Volume + outcomes */}
                        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                            <div className="xl:col-span-2">
                                <Panel
                                    title="Call volume"
                                    description={`Inbound vs outbound • last ${days} days`}
                                    action={
                                        <ChartLegend
                                            items={[
                                                { label: "Outbound", color: COLORS.blue },
                                                { label: "Inbound", color: COLORS.emerald },
                                            ]}
                                        />
                                    }
                                >
                                    <div className="h-72 text-foreground">
                                        <ResponsiveContainer width="100%" height="100%">
                                            <BarChart data={dailyChart} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                                                {GRID}
                                                <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval="preserveStartEnd" />
                                                <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} />
                                                <Tooltip content={<ChartTooltip />} cursor={{ fill: "currentColor", opacity: 0.05 }} />
                                                <Bar dataKey="outbound" name="Outbound" stackId="a" fill={COLORS.blue} />
                                                <Bar dataKey="inbound" name="Inbound" stackId="a" fill={COLORS.emerald} radius={[3, 3, 0, 0]} />
                                            </BarChart>
                                        </ResponsiveContainer>
                                    </div>
                                </Panel>
                            </div>

                            <Panel title="Call outcomes" description="How calls ended">
                                {dispositionChart.length === 0 ? (
                                    <p className="py-10 text-center text-sm text-muted-foreground">No outcomes recorded yet.</p>
                                ) : (
                                    <div className="space-y-4">
                                        <div className="relative mx-auto h-44 w-44">
                                            <ResponsiveContainer width="100%" height="100%">
                                                <PieChart>
                                                    <Pie data={dispositionChart} dataKey="value" nameKey="name" innerRadius={52} outerRadius={78} paddingAngle={2} stroke="none">
                                                        {dispositionChart.map((d) => (
                                                            <Cell key={d.name} fill={d.color} />
                                                        ))}
                                                    </Pie>
                                                    <Tooltip content={<ChartTooltip />} />
                                                </PieChart>
                                            </ResponsiveContainer>
                                            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                                                <span className="font-mono text-2xl font-bold">{formatNumber(dispositionTotal)}</span>
                                                <span className="text-[11px] text-muted-foreground">calls</span>
                                            </div>
                                        </div>
                                        <ul className="space-y-1.5">
                                            {dispositionChart.slice(0, 6).map((d) => (
                                                <li key={d.name} className="flex items-center gap-2 text-xs">
                                                    <span className="h-2.5 w-2.5 rounded-sm" style={{ background: d.color }} />
                                                    <span className="truncate text-muted-foreground">{d.name}</span>
                                                    <span className="ml-auto font-mono font-medium">{d.value}</span>
                                                    <span className="w-9 text-right font-mono text-muted-foreground">{Math.round((d.value / dispositionTotal) * 100)}%</span>
                                                </li>
                                            ))}
                                        </ul>
                                    </div>
                                )}
                            </Panel>
                        </div>

                        {/* Hourly + duration */}
                        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                            <Panel
                                title="Busiest hours"
                                description={peakHour ? `Peak at ${formatHour(peakHour.hour)} with ${peakHour.calls} calls` : "When people call"}
                            >
                                <div className="h-60 text-foreground">
                                    <ResponsiveContainer width="100%" height="100%">
                                        <BarChart data={data.hourly.map((h) => ({ ...h, label: formatHour(h.hour) }))} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                                            {GRID}
                                            <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval={2} />
                                            <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} />
                                            <Tooltip content={<ChartTooltip />} cursor={{ fill: "currentColor", opacity: 0.05 }} />
                                            <Bar dataKey="calls" name="Calls" radius={[3, 3, 0, 0]}>
                                                {data.hourly.map((h) => (
                                                    <Cell key={h.hour} fill={peakHour && h.hour === peakHour.hour ? COLORS.amber : COLORS.violet} />
                                                ))}
                                            </Bar>
                                        </BarChart>
                                    </ResponsiveContainer>
                                </div>
                            </Panel>

                            <Panel title="Call length" description="Distribution of call durations">
                                <div className="h-60 text-foreground">
                                    <ResponsiveContainer width="100%" height="100%">
                                        <BarChart data={data.duration_buckets} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                                            {GRID}
                                            <XAxis dataKey="bucket" tick={AXIS_TICK} tickLine={false} axisLine={false} />
                                            <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} />
                                            <Tooltip content={<ChartTooltip />} cursor={{ fill: "currentColor", opacity: 0.05 }} />
                                            <Bar dataKey="count" name="Calls" fill={COLORS.cyan} radius={[3, 3, 0, 0]} />
                                        </BarChart>
                                    </ResponsiveContainer>
                                </div>
                            </Panel>
                        </div>

                        {/* Success trend + insights */}
                        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                            <div className="xl:col-span-2">
                                <Panel title="Success rate trend" description="Share of calls that completed, per day">
                                    <div className="h-56 text-foreground">
                                        <ResponsiveContainer width="100%" height="100%">
                                            <AreaChart data={dailyChart} margin={{ top: 4, right: 4, bottom: 0, left: -12 }}>
                                                <defs>
                                                    <linearGradient id="grad-success" x1="0" y1="0" x2="0" y2="1">
                                                        <stop offset="5%" stopColor={COLORS.emerald} stopOpacity={0.35} />
                                                        <stop offset="95%" stopColor={COLORS.emerald} stopOpacity={0} />
                                                    </linearGradient>
                                                </defs>
                                                {GRID}
                                                <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval="preserveStartEnd" />
                                                <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} domain={[0, 100]} tickFormatter={(v) => `${v}%`} />
                                                <Tooltip content={<ChartTooltip unit="%" />} />
                                                <Area type="monotone" dataKey="answerRate" name="Success" stroke={COLORS.emerald} strokeWidth={2} fill="url(#grad-success)" />
                                            </AreaChart>
                                        </ResponsiveContainer>
                                    </div>
                                </Panel>
                            </div>
                            <Panel title="Insights" description="Highlights from this period">
                                <ul className="space-y-3 text-sm">
                                    {peakHour && (
                                        <li className="flex gap-2">
                                            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" />
                                            Most calls arrive around <strong>{formatHour(peakHour.hour)}</strong>.
                                        </li>
                                    )}
                                    {topDisposition && (
                                        <li className="flex gap-2">
                                            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
                                            Top outcome is <strong>{topDisposition.name}</strong> ({Math.round((topDisposition.value / dispositionTotal) * 100)}% of calls).
                                        </li>
                                    )}
                                    <li className="flex gap-2">
                                        <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500" />
                                        Average answered call lasts <strong>{formatDuration(k.avg_duration_seconds)}</strong>.
                                    </li>
                                    {k.total_calls - k.answered_calls > 0 && (
                                        <li className="flex gap-2">
                                            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-rose-500" />
                                            <strong>{k.total_calls - k.answered_calls}</strong> calls were never answered or lasted 0 seconds.
                                        </li>
                                    )}
                                </ul>
                            </Panel>
                        </div>

                        <LatencyPanel workflowId={data.workflow_id} />

                        {/* Recent calls */}
                        <Panel
                            title="Recent calls"
                            description="Latest conversations — click one to see the transcript and recording"
                            contentClassName="p-0"
                            action={
                                <Button variant="outline" size="sm" asChild className="h-8 rounded-sm text-xs">
                                    <Link href={`/workflow/${data.workflow_id}/runs`}>
                                        All runs <ArrowRight className="ml-1.5 h-3 w-3" />
                                    </Link>
                                </Button>
                            }
                        >
                            <div className="overflow-x-auto">
                                <table className="w-full text-sm">
                                    <thead>
                                        <tr className="border-b border-zinc-200 text-left text-xs text-muted-foreground dark:border-zinc-800">
                                            <th className="px-5 py-2.5 font-semibold">Run</th>
                                            <th className="px-3 py-2.5 font-semibold">Contact</th>
                                            <th className="px-3 py-2.5 font-semibold">Type</th>
                                            <th className="px-3 py-2.5 font-semibold">Outcome</th>
                                            <th className="px-3 py-2.5 text-right font-semibold">Duration</th>
                                            <th className="px-3 py-2.5 font-semibold">When</th>
                                            <th className="px-5 py-2.5 text-right font-semibold" />
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                                        {data.recent_runs.map((r) => (
                                            <tr
                                                key={r.id}
                                                className="cursor-pointer transition-colors hover:bg-muted/40"
                                                onClick={() => router.push(`/workflow/${data.workflow_id}/run/${r.id}`)}
                                            >
                                                <td className="px-5 py-3 font-mono text-xs text-muted-foreground">#{r.id}</td>
                                                <td className="px-3 py-3 font-mono text-xs">{r.phone_number || "—"}</td>
                                                <td className="px-3 py-3">
                                                    <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                                                        {r.call_type === "inbound" ? <PhoneIncoming className="h-3.5 w-3.5 text-emerald-500" /> : <PhoneOutgoing className="h-3.5 w-3.5 text-blue-500" />}
                                                        {r.call_type}
                                                    </span>
                                                </td>
                                                <td className="px-3 py-3">
                                                    <StatusPill tone={r.state === "running" ? "info" : r.is_completed ? "success" : "neutral"}>
                                                        {r.state === "running" ? "live" : prettyDisposition(r.disposition)}
                                                    </StatusPill>
                                                </td>
                                                <td className="px-3 py-3 text-right font-mono text-xs tabular-nums">{formatDuration(r.duration_seconds)}</td>
                                                <td className="px-3 py-3 text-xs text-muted-foreground">{new Date(r.created_at).toLocaleString()}</td>
                                                <td className="px-5 py-3 text-right">
                                                    <ExternalLink className="ml-auto h-3.5 w-3.5 text-muted-foreground" />
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </Panel>
                    </>
                )}

                <p className="text-right text-[11px] text-muted-foreground">
                    Updated {new Date(data.generated_at).toLocaleTimeString()}
                    {auto && " • refreshes every 15s"}
                </p>
            </div>
        </div>
    );
}
