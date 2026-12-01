"use client";

import { Activity, Building2, CalendarCheck, CheckCircle2, Clock, Headset, Phone, PhoneCall, RefreshCw, ShieldCheck, Timer, Users } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useMemo } from "react";

import type { DashboardLeader, DashboardOverviewResponse } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import { formatClock, pctChange, toActivity, toDailyPoints, toHourlyPoints, toMeetings, toOutcomes, toWeek } from "./overviewAdapters";
import { COLORS, formatNumber, MeterBar, Panel, StatCard, StatusPill } from "./primitives";
import { useDashboardOverview } from "./useDashboardOverview";
import { ActivityFeed, CallVolumeChart, HorizontalBars, HourlyChart, OutcomeDonut, TodayAgenda, TrendAreaChart, WeekStrip } from "./widgets";

// ---------------------------------------------------------------------------
// Shell: loading / error / refresh footer
// ---------------------------------------------------------------------------

function OverviewSkeleton() {
    return (
        <div className="space-y-6" aria-busy="true" aria-label="Loading dashboard">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                {Array.from({ length: 8 }, (_, i) => (
                    <Skeleton key={i} className="h-32 rounded-sm" />
                ))}
            </div>
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <Skeleton className="h-80 rounded-sm xl:col-span-2" />
                <Skeleton className="h-80 rounded-sm" />
            </div>
            <Skeleton className="h-72 rounded-sm" />
        </div>
    );
}

export function OverviewDashboard({ range }: { range: number }) {
    const { data, loading, refreshing, error, refresh } = useDashboardOverview(range);

    if (loading && !data) return <OverviewSkeleton />;

    if (!data) {
        return (
            <Panel title="Couldn't load the dashboard" description={error ?? "Something went wrong."}>
                <Button size="sm" onClick={() => void refresh()} className="h-8 rounded-sm text-xs">
                    <RefreshCw className="mr-1.5 h-3.5 w-3.5" /> Try again
                </Button>
            </Panel>
        );
    }

    // The server decides the role, so what's shown always matches what it allowed.
    const body: ReactNode =
        data.role === "superadmin" ? <SuperAdminOverviewLive data={data} /> : data.role === "partner" ? <PartnerOverviewLive data={data} /> : <ClientOverviewLive data={data} />;

    return (
        <div className={cn("transition-opacity", loading && "opacity-60")}>
            {error && (
                <div className="mb-4 flex items-center justify-between gap-3 rounded-md border border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs text-amber-700 dark:text-amber-400">
                    <span>Showing the last loaded data — the latest refresh failed: {error}</span>
                    <Button size="sm" variant="ghost" onClick={() => void refresh()} className="h-7 text-xs">
                        Retry
                    </Button>
                </div>
            )}
            {body}
            <div className="mt-6 flex items-center justify-end gap-3 text-[11px] text-muted-foreground">
                <span>
                    Updated {new Date(data.generated_at).toLocaleTimeString()} • refreshes every 30s
                </span>
                <Button variant="outline" size="sm" onClick={() => void refresh()} className="h-7 rounded-sm text-xs" aria-label="Refresh now">
                    <RefreshCw className={cn("h-3 w-3", refreshing && "animate-spin")} />
                </Button>
            </div>
        </div>
    );
}

// ---------------------------------------------------------------------------
// Shared pieces
// ---------------------------------------------------------------------------

function useCommon(data: DashboardOverviewResponse) {
    return useMemo(() => {
        const daily = toDailyPoints(data);
        const k = data.kpis;
        const p = data.previous;
        return {
            daily,
            hourly: toHourlyPoints(data),
            outcomes: toOutcomes(data),
            meetings: toMeetings(data),
            week: toWeek(data),
            activity: toActivity(data, new Date(data.generated_at).getTime()),
            totalSpark: daily.map((d) => d.inbound + d.outbound),
            minutesSpark: daily.map((d) => d.minutes),
            successSpark: daily.map((d) => d.successRate),
            callsDelta: pctChange(k.total_calls, p.total_calls),
            successDelta: pctChange(k.success_rate, p.success_rate),
            minutesDelta: pctChange(k.total_minutes, p.total_minutes),
            avgDelta: pctChange(k.avg_duration_seconds, p.avg_duration_seconds),
        };
    }, [data]);
}

function liveHint(data: DashboardOverviewResponse): string | undefined {
    const { current, capacity } = data.active_calls;
    if (current == null) return "unavailable";
    return capacity ? `of ${capacity} slots` : "in progress";
}

function newThisMonth(n: number | undefined, noun: string): string | undefined {
    return n ? `${n} new in 30 days` : `no new ${noun} in 30 days`;
}

function UsagePlan({ data }: { data: DashboardOverviewResponse }) {
    const plan = data.plan;
    if (!plan) return null;
    const pct = plan.included_minutes ? Math.round((plan.used_minutes / plan.included_minutes) * 100) : 0;
    return (
        <Panel title="Plan & usage" description={`${plan.name} plan${plan.period_end ? ` • renews ${new Date(plan.period_end).toLocaleDateString()}` : ""}`}>
            <div className="space-y-4">
                <div>
                    <div className="mb-1.5 flex items-center justify-between text-xs">
                        <span className="text-muted-foreground">Minutes this period</span>
                        <span className="font-mono">
                            {formatNumber(Math.round(plan.used_minutes))} / {formatNumber(plan.included_minutes)} ({pct}%)
                        </span>
                    </div>
                    <MeterBar value={plan.used_minutes} max={Math.max(1, plan.included_minutes)} />
                </div>
                <Button asChild size="sm" variant="outline" className="h-8 w-full rounded-sm text-xs">
                    <Link href="/billing">Billing</Link>
                </Button>
            </div>
        </Panel>
    );
}

function EmptyTable({ children }: { children: ReactNode }) {
    return <p className="px-5 py-10 text-center text-sm text-muted-foreground">{children}</p>;
}

function LeaderTable({
    title,
    description,
    leaders,
    columns,
    empty,
    action,
}: {
    title: string;
    description: string;
    leaders: DashboardLeader[];
    columns: { header: string; align?: "right"; cell: (l: DashboardLeader) => ReactNode }[];
    empty: string;
    action?: ReactNode;
}) {
    return (
        <Panel title={title} description={description} contentClassName="p-0" action={action}>
            {leaders.length === 0 ? (
                <EmptyTable>{empty}</EmptyTable>
            ) : (
                <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                        <thead>
                            <tr className="border-b border-zinc-200 text-left text-xs text-muted-foreground dark:border-zinc-800">
                                <th className="px-5 py-2.5 font-semibold">Name</th>
                                {columns.map((c) => (
                                    <th key={c.header} className={cn("px-3 py-2.5 font-semibold", c.align === "right" && "text-right")}>
                                        {c.header}
                                    </th>
                                ))}
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                            {leaders.map((l) => (
                                <tr key={l.id}>
                                    <td className="px-5 py-3">
                                        <p className="text-sm font-semibold">{l.name}</p>
                                        {l.subtitle && <p className="text-xs text-muted-foreground">{l.subtitle}</p>}
                                    </td>
                                    {columns.map((c) => (
                                        <td key={c.header} className={cn("px-3 py-3", c.align === "right" && "text-right")}>
                                            {c.cell(l)}
                                        </td>
                                    ))}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </Panel>
    );
}

const num = (v: number) => <span className="font-mono text-xs">{v.toLocaleString()}</span>;
const successCell = (l: DashboardLeader) => (
    <div className="flex w-32 items-center gap-2">
        <MeterBar value={l.success_rate} max={100} color={COLORS.emerald} />
        <span className="font-mono text-xs">{l.success_rate}%</span>
    </div>
);

// ---------------------------------------------------------------------------
// Super admin
// ---------------------------------------------------------------------------

function SuperAdminOverviewLive({ data }: { data: DashboardOverviewResponse }) {
    const c = useCommon(data);
    const k = data.kpis;
    const days = data.days;
    const partnersCount = data.counts.partners ?? 0;
    const clientsCount = data.counts.clients ?? 0;

    return (
        <div className="space-y-6">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <StatCard title="Live calls right now" value={data.active_calls.current == null ? "—" : String(data.active_calls.current)} icon={PhoneCall} live hint={liveHint(data)} spark={c.totalSpark} sparkColor={COLORS.emerald} />
                <StatCard title={`Calls (${days}d)`} value={formatNumber(k.total_calls)} icon={Phone} delta={c.callsDelta} hint="vs prev period" spark={c.totalSpark} />
                <StatCard title="Success rate" value={`${k.success_rate}%`} icon={ShieldCheck} delta={c.successDelta} hint={`${formatNumber(k.completed_calls)} completed`} spark={c.successSpark} sparkColor={COLORS.emerald} />
                <StatCard title={`Minutes (${days}d)`} value={formatNumber(Math.round(k.total_minutes))} icon={Clock} delta={c.minutesDelta} hint="vs prev period" spark={c.minutesSpark} sparkColor={COLORS.cyan} />
                <StatCard title="Avg call length" value={formatClock(k.avg_duration_seconds)} icon={Timer} delta={c.avgDelta} hint="answered calls" />
                <StatCard title="Answered calls" value={formatNumber(k.answered_calls)} icon={Activity} hint={k.total_calls ? `${Math.round((k.answered_calls / k.total_calls) * 100)}% pickup` : undefined} />
                <StatCard title="Partners" value={String(partnersCount)} icon={Building2} hint={newThisMonth(data.counts.new_partners_30d, "partners")} />
                <StatCard title="Clients" value={String(clientsCount)} icon={Users} hint={newThisMonth(data.counts.new_clients_30d, "clients")} />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <CallVolumeChart data={c.daily} title="Platform call volume" description={`Inbound vs outbound • last ${days} days`} />
                </div>
                <OutcomeDonut data={c.outcomes} description="All partners combined" />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <HourlyChart data={c.hourly} title="Today by hour" description="Calls placed and answered so far today" />
                </div>
                <TodayAgenda meetings={c.meetings} />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                <TrendAreaChart data={c.daily} dataKey="minutes" name="Minutes" color={COLORS.cyan} title="Minutes used" description={`Talk time per day • last ${days} days`} />
                {data.leaders.length > 0 ? (
                    <HorizontalBars title="Top partners by calls" description={`Last ${days} days`} rows={data.leaders.map((l) => ({ name: l.name, value: l.calls }))} color={COLORS.blue} />
                ) : (
                    <Panel title="Top partners by calls" description={`Last ${days} days`}>
                        <EmptyTable>No partners yet.</EmptyTable>
                    </Panel>
                )}
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <LeaderTable
                        title="Partner leaderboard"
                        description={`Usage by partner • last ${days} days`}
                        leaders={data.leaders}
                        empty="No partners yet."
                        action={
                            <Button asChild variant="outline" size="sm" className="h-8 rounded-sm text-xs">
                                <Link href="/superadmin/partners">All partners</Link>
                            </Button>
                        }
                        columns={[
                            { header: "Clients", align: "right", cell: (l) => num(l.clients ?? 0) },
                            { header: "Calls", align: "right", cell: (l) => num(l.calls) },
                            { header: "Minutes", align: "right", cell: (l) => num(Math.round(l.minutes)) },
                            { header: "Success", cell: successCell },
                        ]}
                    />
                </div>
                <div className="space-y-6">
                    <WeekStrip week={c.week} />
                    <ActivityFeed items={c.activity} title="Platform activity" />
                </div>
            </div>
        </div>
    );
}

// ---------------------------------------------------------------------------
// Partner admin
// ---------------------------------------------------------------------------

function PartnerOverviewLive({ data }: { data: DashboardOverviewResponse }) {
    const c = useCommon(data);
    const k = data.kpis;
    const days = data.days;
    const plan = data.plan;

    return (
        <div className="space-y-6">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <StatCard title="Live calls right now" value={data.active_calls.current == null ? "—" : String(data.active_calls.current)} icon={PhoneCall} live hint={liveHint(data)} spark={c.totalSpark} sparkColor={COLORS.emerald} />
                <StatCard title={`Calls (${days}d)`} value={formatNumber(k.total_calls)} icon={Phone} delta={c.callsDelta} hint="vs prev period" spark={c.totalSpark} />
                <StatCard title="My clients" value={String(data.counts.clients ?? 0)} icon={Users} hint={newThisMonth(data.counts.new_clients_30d, "clients")} />
                <StatCard title="Success rate" value={`${k.success_rate}%`} icon={ShieldCheck} delta={c.successDelta} hint={`${formatNumber(k.completed_calls)} completed`} spark={c.successSpark} sparkColor={COLORS.emerald} />
                <StatCard title={`Minutes (${days}d)`} value={formatNumber(Math.round(k.total_minutes))} icon={Clock} delta={c.minutesDelta} hint="vs prev period" spark={c.minutesSpark} sparkColor={COLORS.cyan} />
                <StatCard title="Avg call length" value={formatClock(k.avg_duration_seconds)} icon={Timer} delta={c.avgDelta} hint="answered calls" />
                <StatCard title="Answered calls" value={formatNumber(k.answered_calls)} icon={Activity} hint={k.total_calls ? `${Math.round((k.answered_calls / k.total_calls) * 100)}% pickup` : undefined} />
                <StatCard
                    title="Plan minutes used"
                    value={plan ? `${formatNumber(Math.round(plan.used_minutes))}` : "—"}
                    icon={Headset}
                    hint={plan ? `of ${formatNumber(plan.included_minutes)} (${plan.name})` : "no plan set"}
                />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <CallVolumeChart data={c.daily} title="Calls across my clients" description={`Inbound vs outbound • last ${days} days`} />
                </div>
                <OutcomeDonut data={c.outcomes} description="All my clients" />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <HourlyChart data={c.hourly} />
                </div>
                <TodayAgenda meetings={c.meetings} />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                {data.leaders.length > 0 ? (
                    <HorizontalBars title="Calls by client" description={`Last ${days} days`} rows={data.leaders.map((l) => ({ name: l.name, value: l.calls }))} color={COLORS.blue} />
                ) : (
                    <Panel title="Calls by client" description={`Last ${days} days`}>
                        <EmptyTable>No clients yet.</EmptyTable>
                    </Panel>
                )}
                <TrendAreaChart data={c.daily} dataKey="minutes" name="Minutes" color={COLORS.cyan} title="Minutes consumed" description="Across all clients" height={Math.max(180, data.leaders.length * 44)} />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <LeaderTable
                        title="Client usage"
                        description={`Per client • last ${days} days`}
                        leaders={data.leaders}
                        empty="No clients yet. Add one from the Clients page."
                        action={
                            <Button asChild variant="outline" size="sm" className="h-8 rounded-sm text-xs">
                                <Link href="/superadmin/users">All clients</Link>
                            </Button>
                        }
                        columns={[
                            { header: "Agents", align: "right", cell: (l) => num(l.agents ?? 0) },
                            { header: "Calls", align: "right", cell: (l) => num(l.calls) },
                            { header: "Minutes", align: "right", cell: (l) => num(Math.round(l.minutes)) },
                            { header: "Success", cell: successCell },
                        ]}
                    />
                </div>
                <div className="space-y-6">
                    <UsagePlan data={data} />
                    <WeekStrip week={c.week} />
                </div>
            </div>

            <ActivityFeed items={c.activity} title="Client activity" />
        </div>
    );
}

// ---------------------------------------------------------------------------
// Client
// ---------------------------------------------------------------------------

function ClientOverviewLive({ data }: { data: DashboardOverviewResponse }) {
    const c = useCommon(data);
    const k = data.kpis;
    const days = data.days;
    const statusTone = { live: "success", idle: "neutral", paused: "warning" } as const;

    return (
        <div className="space-y-6">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <StatCard title="Live calls right now" value={String(data.active_calls.current ?? 0)} icon={PhoneCall} live hint={liveHint(data)} spark={c.totalSpark} sparkColor={COLORS.emerald} />
                <StatCard title={`Calls (${days}d)`} value={formatNumber(k.total_calls)} icon={Phone} delta={c.callsDelta} hint="vs prev period" spark={c.totalSpark} />
                <StatCard title="Appointments today" value={String(c.meetings.length)} icon={CalendarCheck} hint={`${c.meetings.filter((m) => m.status === "completed").length} completed`} />
                <StatCard title="Success rate" value={`${k.success_rate}%`} icon={ShieldCheck} delta={c.successDelta} hint={`${formatNumber(k.completed_calls)} completed`} spark={c.successSpark} sparkColor={COLORS.emerald} />
                <StatCard title={`Minutes (${days}d)`} value={formatNumber(Math.round(k.total_minutes))} icon={Clock} delta={c.minutesDelta} hint="vs prev period" spark={c.minutesSpark} sparkColor={COLORS.cyan} />
                <StatCard title="Avg call length" value={formatClock(k.avg_duration_seconds)} icon={Timer} delta={c.avgDelta} hint="answered calls" />
                <StatCard title="Active agents" value={String(data.counts.agents ?? 0)} icon={Headset} hint={`${data.leaders.length} total`} />
                <StatCard title="Answered calls" value={formatNumber(k.answered_calls)} icon={CheckCircle2} hint={k.total_calls ? `${Math.round((k.answered_calls / k.total_calls) * 100)}% pickup` : undefined} />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="space-y-6 xl:col-span-2">
                    <HourlyChart data={c.hourly} title="Today's calls" description="Placed vs answered by hour" />
                    <CallVolumeChart data={c.daily} title="Call volume" description={`Inbound vs outbound • last ${days} days`} />
                </div>
                <div className="space-y-6">
                    <TodayAgenda meetings={c.meetings} />
                    <WeekStrip week={c.week} />
                </div>
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <OutcomeDonut data={c.outcomes} description="How your calls ended" />
                <div className="xl:col-span-2">
                    <TrendAreaChart data={c.daily} dataKey="minutes" name="Minutes" color={COLORS.cyan} title="Minutes used" description="Daily talk time" height={250} />
                </div>
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <LeaderTable
                        title="My agents"
                        description={`Performance • last ${days} days`}
                        leaders={data.leaders}
                        empty="You don't have any agents yet."
                        action={
                            <Button asChild variant="outline" size="sm" className="h-8 rounded-sm text-xs">
                                <Link href="/workflow">Manage agents</Link>
                            </Button>
                        }
                        columns={[
                            { header: "Calls", align: "right", cell: (l) => num(l.calls) },
                            { header: "Avg length", align: "right", cell: (l) => <span className="font-mono text-xs">{formatClock(l.avg_duration_seconds)}</span> },
                            { header: "Success", cell: successCell },
                            {
                                header: "Status",
                                align: "right",
                                cell: (l) => {
                                    const s = (l.status ?? "idle") as keyof typeof statusTone;
                                    return <StatusPill tone={statusTone[s] ?? "neutral"}>{s === "live" ? "on call" : s}</StatusPill>;
                                },
                            },
                        ]}
                    />
                </div>
                <UsagePlan data={data} />
            </div>

            <ActivityFeed items={c.activity} title="Recent activity" />
        </div>
    );
}
