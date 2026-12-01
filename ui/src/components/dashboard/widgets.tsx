"use client";

import { format } from "date-fns";
import {
    ArrowDownLeft,
    ArrowUpRight,
    CalendarDays,
    CheckCircle2,
    Clock,
    ExternalLink,
    Phone,
    Video,
} from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";
import {
    Area,
    AreaChart,
    Bar,
    BarChart,
    CartesianGrid,
    Cell,
    Line,
    LineChart,
    Pie,
    PieChart,
    ReferenceLine,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import {
    ActivityItem,
    buildMeetings,
    buildWeek,
    DailyPoint,
    HourlyPoint,
    Meeting,
    OutcomeSlice,
    ServiceHealth,
    WeekDay,
} from "./mock";
import {
    AXIS_TICK,
    ChartLegend,
    ChartTooltip,
    COLORS,
    formatDuration,
    formatNumber,
    GRID_STROKE,
    LiveDot,
    Panel,
    StatusPill,
} from "./primitives";
import { LiveCall, LivePoint, useNow } from "./useLive";

const GRID = <CartesianGrid strokeDasharray="3 3" stroke={GRID_STROKE} strokeOpacity={0.1} vertical={false} />;

// ---------------------------------------------------------------------------
// Charts
// ---------------------------------------------------------------------------

export function CallVolumeChart({ data, title = "Call volume", description }: { data: DailyPoint[]; title?: string; description?: string }) {
    return (
        <Panel
            title={title}
            description={description}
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
                    <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -12 }}>
                        {GRID}
                        <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval="preserveStartEnd" />
                        <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} tickFormatter={formatNumber} />
                        <Tooltip content={<ChartTooltip />} cursor={{ fill: "currentColor", opacity: 0.05 }} />
                        <Bar dataKey="outbound" name="Outbound" stackId="a" fill={COLORS.blue} />
                        <Bar dataKey="inbound" name="Inbound" stackId="a" fill={COLORS.emerald} radius={[3, 3, 0, 0]} />
                    </BarChart>
                </ResponsiveContainer>
            </div>
        </Panel>
    );
}

export function TrendAreaChart({
    data,
    dataKey,
    name,
    color,
    title,
    description,
    prefix = "",
    height = 240,
}: {
    data: DailyPoint[];
    dataKey: "minutes" | "cost" | "successRate";
    name: string;
    color: string;
    title: string;
    description?: string;
    prefix?: string;
    height?: number;
}) {
    const gradientId = `grad-${dataKey}`;
    return (
        <Panel title={title} description={description}>
            <div className="text-foreground" style={{ height }}>
                <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
                        <defs>
                            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                                <stop offset="5%" stopColor={color} stopOpacity={0.35} />
                                <stop offset="95%" stopColor={color} stopOpacity={0} />
                            </linearGradient>
                        </defs>
                        {GRID}
                        <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval="preserveStartEnd" />
                        <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} tickFormatter={(v) => `${prefix}${formatNumber(v)}`} />
                        <Tooltip content={<ChartTooltip unit="" />} />
                        <Area type="monotone" dataKey={dataKey} name={name} stroke={color} strokeWidth={2} fill={`url(#${gradientId})`} />
                    </AreaChart>
                </ResponsiveContainer>
            </div>
        </Panel>
    );
}

export function OutcomeDonut({ data, title = "Call outcomes", description }: { data: OutcomeSlice[]; title?: string; description?: string }) {
    const total = data.reduce((s, d) => s + d.value, 0);
    return (
        <Panel title={title} description={description}>
            <div className="flex flex-col items-center gap-4 sm:flex-row">
                <div className="relative h-48 w-48 shrink-0">
                    <ResponsiveContainer width="100%" height="100%">
                        <PieChart>
                            <Pie data={data} dataKey="value" nameKey="name" innerRadius={58} outerRadius={84} paddingAngle={2} stroke="none">
                                {data.map((d) => (
                                    <Cell key={d.name} fill={d.color} />
                                ))}
                            </Pie>
                            <Tooltip content={<ChartTooltip />} />
                        </PieChart>
                    </ResponsiveContainer>
                    <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                        <span className="font-mono text-2xl font-bold">{formatNumber(total)}</span>
                        <span className="text-[11px] text-muted-foreground">calls</span>
                    </div>
                </div>
                <ul className="w-full space-y-2">
                    {data.map((d) => (
                        <li key={d.name} className="flex items-center gap-2 text-xs">
                            <span className="h-2.5 w-2.5 rounded-sm" style={{ background: d.color }} />
                            <span className="text-muted-foreground">{d.name}</span>
                            <span className="ml-auto font-mono font-medium">{formatNumber(d.value)}</span>
                            <span className="w-10 text-right font-mono text-muted-foreground">{Math.round((d.value / total) * 100)}%</span>
                        </li>
                    ))}
                </ul>
            </div>
        </Panel>
    );
}

export function HourlyChart({ data, title = "Today by hour", description }: { data: HourlyPoint[]; title?: string; description?: string }) {
    return (
        <Panel
            title={title}
            description={description}
            action={
                <ChartLegend
                    items={[
                        { label: "Calls", color: COLORS.blue },
                        { label: "Answered", color: COLORS.emerald },
                    ]}
                />
            }
        >
            <div className="h-64 text-foreground">
                <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                        <defs>
                            <linearGradient id="grad-calls" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="5%" stopColor={COLORS.blue} stopOpacity={0.3} />
                                <stop offset="95%" stopColor={COLORS.blue} stopOpacity={0} />
                            </linearGradient>
                            <linearGradient id="grad-answered" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="5%" stopColor={COLORS.emerald} stopOpacity={0.3} />
                                <stop offset="95%" stopColor={COLORS.emerald} stopOpacity={0} />
                            </linearGradient>
                        </defs>
                        {GRID}
                        <XAxis dataKey="hour" tick={AXIS_TICK} tickLine={false} axisLine={false} interval="preserveStartEnd" />
                        <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} />
                        <Tooltip content={<ChartTooltip />} />
                        <Area type="monotone" dataKey="calls" name="Calls" stroke={COLORS.blue} strokeWidth={2} fill="url(#grad-calls)" />
                        <Area type="monotone" dataKey="answered" name="Answered" stroke={COLORS.emerald} strokeWidth={2} fill="url(#grad-answered)" />
                    </AreaChart>
                </ResponsiveContainer>
            </div>
        </Panel>
    );
}

export function HorizontalBars({
    title,
    description,
    rows,
    color = COLORS.violet,
    unit = "",
}: {
    title: string;
    description?: string;
    rows: { name: string; value: number }[];
    color?: string;
    unit?: string;
}) {
    return (
        <Panel title={title} description={description}>
            <div style={{ height: Math.max(180, rows.length * 44) }} className="text-foreground">
                <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={rows} layout="vertical" margin={{ top: 0, right: 12, bottom: 0, left: 8 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke={GRID_STROKE} strokeOpacity={0.1} horizontal={false} />
                        <XAxis type="number" tick={AXIS_TICK} tickLine={false} axisLine={false} tickFormatter={formatNumber} />
                        <YAxis type="category" dataKey="name" tick={AXIS_TICK} tickLine={false} axisLine={false} width={120} />
                        <Tooltip content={<ChartTooltip unit={unit} />} cursor={{ fill: "currentColor", opacity: 0.05 }} />
                        <Bar dataKey="value" name={title} fill={color} radius={[0, 3, 3, 0]} barSize={16} />
                    </BarChart>
                </ResponsiveContainer>
            </div>
        </Panel>
    );
}

// ---------------------------------------------------------------------------
// Realtime charts
// ---------------------------------------------------------------------------

export function LiveLineChart({
    series,
    dataKey,
    name,
    color,
    title,
    description,
    unit = "",
    area = false,
    height = 220,
    threshold,
    yDomain,
}: {
    series: LivePoint[];
    dataKey: keyof Pick<LivePoint, "activeCalls" | "callsPerMin" | "latencyMs" | "errors" | "tokensPerMin">;
    name: string;
    color: string;
    title: string;
    description?: string;
    unit?: string;
    area?: boolean;
    height?: number;
    threshold?: { value: number; label: string };
    yDomain?: [number | "auto", number | "auto"];
}) {
    const last = series[series.length - 1];
    return (
        <Panel
            title={title}
            description={description}
            action={
                <div className="flex items-center gap-2">
                    {last && (
                        <span className="font-mono text-lg font-bold">
                            {Number(last[dataKey]).toLocaleString()}
                            <span className="ml-0.5 text-xs font-normal text-muted-foreground">{unit}</span>
                        </span>
                    )}
                    <LiveDot />
                </div>
            }
        >
            <div className="text-foreground" style={{ height }}>
                <ResponsiveContainer width="100%" height="100%">
                    {area ? (
                        <AreaChart data={series} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                            <defs>
                                <linearGradient id={`live-${dataKey}`} x1="0" y1="0" x2="0" y2="1">
                                    <stop offset="5%" stopColor={color} stopOpacity={0.35} />
                                    <stop offset="95%" stopColor={color} stopOpacity={0} />
                                </linearGradient>
                            </defs>
                            {GRID}
                            <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval={Math.max(0, Math.floor(series.length / 6))} />
                            <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} domain={yDomain} />
                            <Tooltip content={<ChartTooltip unit={unit} />} />
                            {threshold && (
                                <ReferenceLine y={threshold.value} stroke={COLORS.rose} strokeDasharray="4 4" label={{ value: threshold.label, fill: COLORS.rose, fontSize: 10, position: "insideTopRight" }} />
                            )}
                            <Area type="monotone" dataKey={dataKey} name={name} stroke={color} strokeWidth={2} fill={`url(#live-${dataKey})`} isAnimationActive={false} />
                        </AreaChart>
                    ) : (
                        <LineChart data={series} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                            {GRID}
                            <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} interval={Math.max(0, Math.floor(series.length / 6))} />
                            <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} domain={yDomain} />
                            <Tooltip content={<ChartTooltip unit={unit} />} />
                            {threshold && (
                                <ReferenceLine y={threshold.value} stroke={COLORS.rose} strokeDasharray="4 4" label={{ value: threshold.label, fill: COLORS.rose, fontSize: 10, position: "insideTopRight" }} />
                            )}
                            <Line type="monotone" dataKey={dataKey} name={name} stroke={color} strokeWidth={2} dot={false} isAnimationActive={false} />
                        </LineChart>
                    )}
                </ResponsiveContainer>
            </div>
        </Panel>
    );
}

export function LiveCallsTable({ calls, showOrg = true, title = "Live calls" }: { calls: LiveCall[]; showOrg?: boolean; title?: string }) {
    return (
        <Panel
            title={title}
            description="Calls in progress right now"
            action={
                <span className="flex items-center gap-2 text-xs text-muted-foreground">
                    <LiveDot />
                    {calls.length} active
                </span>
            }
            contentClassName="p-0"
        >
            {calls.length === 0 ? (
                <p className="px-5 py-10 text-center text-sm text-muted-foreground">No calls in progress.</p>
            ) : (
                <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                        <thead>
                            <tr className="border-b border-zinc-200 text-left text-xs text-muted-foreground dark:border-zinc-800">
                                <th className="px-5 py-2.5 font-semibold">Contact</th>
                                <th className="px-3 py-2.5 font-semibold">Agent</th>
                                {showOrg && <th className="px-3 py-2.5 font-semibold">Client</th>}
                                <th className="px-3 py-2.5 font-semibold">Type</th>
                                <th className="px-3 py-2.5 font-semibold">Sentiment</th>
                                <th className="px-5 py-2.5 text-right font-semibold">Duration</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                            {calls.map((c) => (
                                <tr key={c.id}>
                                    <td className="px-5 py-2.5 font-mono text-xs">{c.who}</td>
                                    <td className="px-3 py-2.5 text-xs font-medium">{c.agent}</td>
                                    {showOrg && <td className="px-3 py-2.5 text-xs text-muted-foreground">{c.org}</td>}
                                    <td className="px-3 py-2.5">
                                        <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                                            {c.direction === "inbound" ? <ArrowDownLeft className="h-3.5 w-3.5 text-emerald-500" /> : <ArrowUpRight className="h-3.5 w-3.5 text-blue-500" />}
                                            {c.direction}
                                        </span>
                                    </td>
                                    <td className="px-3 py-2.5">
                                        <StatusPill tone={c.sentiment === "positive" ? "success" : c.sentiment === "negative" ? "danger" : "neutral"}>
                                            {c.sentiment}
                                        </StatusPill>
                                    </td>
                                    <td className="px-5 py-2.5 text-right font-mono text-xs tabular-nums">{formatDuration(c.seconds)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </Panel>
    );
}

// ---------------------------------------------------------------------------
// Calendar widgets
// ---------------------------------------------------------------------------

function toMinutes(hhmm: string): number {
    const [h, m] = hhmm.split(":").map(Number);
    return h * 60 + m;
}

function meetingPhase(m: Meeting, nowMin: number): "done" | "now" | "upcoming" {
    const start = toMinutes(m.time);
    if (nowMin >= start + m.durationMin) return "done";
    if (nowMin >= start) return "now";
    return "upcoming";
}

export function TodayAgenda({ meetings: provided }: { meetings?: Meeting[] }) {
    const now = useNow(30_000);
    const meetings = useMemo(() => provided ?? buildMeetings(), [provided]);
    const nowMin = now.getHours() * 60 + now.getMinutes();
    const next = meetings.find((m) => meetingPhase(m, nowMin) !== "done");
    const done = meetings.filter((m) => meetingPhase(m, nowMin) === "done").length;

    const untilNext = next ? toMinutes(next.time) - nowMin : null;
    const nextLabel =
        untilNext === null
            ? "All done for today"
            : untilNext <= 0
              ? "In progress now"
              : untilNext < 60
                ? `Starts in ${untilNext} min`
                : `Starts in ${Math.floor(untilNext / 60)}h ${untilNext % 60}m`;

    return (
        <Panel
            title="Today's meetings"
            description={`${format(now, "EEEE, d MMMM")} • ${done}/${meetings.length} done`}
            action={
                <Button asChild variant="outline" size="sm" className="h-8 rounded-sm text-xs">
                    <Link href="/calendar">
                        Open calendar <ExternalLink className="ml-1.5 h-3 w-3" />
                    </Link>
                </Button>
            }
            contentClassName="space-y-4"
        >
            {next && (
                <div className="rounded-md border border-blue-500/30 bg-blue-500/10 p-3">
                    <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-blue-600 dark:text-blue-400">
                        <Clock className="h-3.5 w-3.5" /> Next up • {nextLabel}
                    </p>
                    <p className="mt-1 text-sm font-semibold">{next.title}</p>
                    <p className="text-xs text-muted-foreground">
                        {next.who} • {next.time} • {next.durationMin} min
                    </p>
                </div>
            )}

            {meetings.length === 0 && (
                <p className="rounded-md border border-dashed border-zinc-300 px-4 py-8 text-center text-sm text-muted-foreground dark:border-zinc-700">
                    No meetings scheduled for today.
                </p>
            )}

            <ol className="relative space-y-3 border-l border-zinc-200 pl-5 dark:border-zinc-800">
                {meetings.map((m) => {
                    const phase = meetingPhase(m, nowMin);
                    return (
                        <li key={m.id} className={cn("relative", phase === "done" && "opacity-60")}>
                            <span
                                className={cn(
                                    "absolute -left-[26px] top-1.5 flex h-3 w-3 items-center justify-center rounded-full border-2 border-background",
                                    phase === "done" ? "bg-emerald-500" : phase === "now" ? "animate-pulse bg-blue-500" : "bg-zinc-400 dark:bg-zinc-600",
                                )}
                            />
                            <div className="flex items-start justify-between gap-3">
                                <div className="min-w-0">
                                    <p className="truncate text-sm font-medium">{m.title}</p>
                                    <p className="truncate text-xs text-muted-foreground">
                                        {m.who} • {m.phone}
                                    </p>
                                    <p className="mt-0.5 flex items-center gap-1 text-[11px] text-muted-foreground">
                                        {m.source === "AI booked" ? <Video className="h-3 w-3" /> : <Phone className="h-3 w-3" />}
                                        {m.source} • {m.agent}
                                    </p>
                                </div>
                                <div className="shrink-0 text-right">
                                    <p className="font-mono text-xs font-semibold">{m.time}</p>
                                    <p className="text-[11px] text-muted-foreground">{m.durationMin} min</p>
                                    <div className="mt-1">
                                        {phase === "done" ? (
                                            <StatusPill tone="success">
                                                <CheckCircle2 className="mr-1 h-3 w-3" />
                                                Done
                                            </StatusPill>
                                        ) : phase === "now" ? (
                                            <StatusPill tone="info">Live</StatusPill>
                                        ) : (
                                            <StatusPill tone={m.status === "pending" ? "warning" : "neutral"}>{m.status}</StatusPill>
                                        )}
                                    </div>
                                </div>
                            </div>
                        </li>
                    );
                })}
            </ol>
        </Panel>
    );
}

export function WeekStrip({ week: provided }: { week?: WeekDay[] }) {
    const week = useMemo(() => provided ?? buildWeek(), [provided]);
    return (
        <Panel title="This week" description="Booked appointments per day" action={<CalendarDays className="h-4 w-4 text-muted-foreground" />}>
            <div className="grid grid-cols-7 gap-2">
                {week.map((d) => (
                    <Link
                        key={d.label + d.day}
                        href="/calendar"
                        className={cn(
                            "flex flex-col items-center rounded-md border px-1 py-2 transition-colors hover:bg-muted/50",
                            d.isToday ? "border-blue-500/50 bg-blue-500/10" : "border-zinc-200 dark:border-zinc-800",
                        )}
                    >
                        <span className="text-[10px] uppercase text-muted-foreground">{d.label}</span>
                        <span className="text-base font-bold">{d.day}</span>
                        <span
                            className={cn(
                                "mt-1 rounded-full px-1.5 text-[10px] font-semibold",
                                d.count > 0 ? "bg-blue-500/15 text-blue-600 dark:text-blue-400" : "text-muted-foreground",
                            )}
                        >
                            {d.count > 0 ? d.count : "—"}
                        </span>
                    </Link>
                ))}
            </div>
        </Panel>
    );
}

// ---------------------------------------------------------------------------
// Lists
// ---------------------------------------------------------------------------

export function ActivityFeed({ items, title = "Recent activity" }: { items: ActivityItem[]; title?: string }) {
    const dot = {
        success: "bg-emerald-500",
        warning: "bg-amber-500",
        danger: "bg-rose-500",
        info: "bg-blue-500",
    } as const;
    const ago = (m: number) => (m < 1 ? "just now" : m < 60 ? `${m}m ago` : m < 1440 ? `${Math.floor(m / 60)}h ago` : `${Math.floor(m / 1440)}d ago`);
    return (
        <Panel title={title} description="Latest events" contentClassName="p-0">
            {items.length === 0 && (
                <p className="px-5 py-8 text-center text-sm text-muted-foreground">Nothing has happened yet.</p>
            )}
            <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
                {items.map((a) => (
                    <li key={a.id} className="flex items-start gap-3 px-5 py-3">
                        <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", dot[a.tone])} />
                        <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium">{a.text}</p>
                            <p className="truncate text-xs text-muted-foreground">{a.detail}</p>
                        </div>
                        <span className="shrink-0 text-[11px] text-muted-foreground">{ago(a.minutesAgo)}</span>
                    </li>
                ))}
            </ul>
        </Panel>
    );
}

export function ServiceHealthPanel({ services }: { services: ServiceHealth[] }) {
    const tone = { operational: "success", degraded: "warning", down: "danger" } as const;
    return (
        <Panel title="System health" description="Providers and infrastructure" contentClassName="p-0">
            <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
                {services.map((s) => (
                    <li key={s.name} className="flex items-center gap-3 px-5 py-3">
                        <div className="min-w-0 flex-1">
                            <p className="text-sm font-medium">{s.name}</p>
                            <p className="truncate text-xs text-muted-foreground">{s.detail}</p>
                        </div>
                        <div className="text-right">
                            <p className="font-mono text-xs">{s.latencyMs} ms</p>
                            <p className="text-[11px] text-muted-foreground">{s.uptime}% uptime</p>
                        </div>
                        <StatusPill tone={tone[s.status]}>{s.status}</StatusPill>
                    </li>
                ))}
            </ul>
        </Panel>
    );
}
