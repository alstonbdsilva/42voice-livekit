"use client";

import { Activity, CircleDollarSign, Clock, PhoneCall } from "lucide-react";

import { AGENTS, CLIENT_ACTIVITY, PLAN_QUOTA } from "./mock";
import { COLORS, LiveDot, Panel, StatCard, StatusPill } from "./primitives";
import { useLiveMetrics } from "./useLive";
import {
    ActivityFeed,
    LiveCallsTable,
    LiveLineChart,
    TodayAgenda,
} from "./widgets";

const CAPACITY = 10;

export function ClientRealtime() {
    const { series, current, calls, paused, setPaused } = useLiveMetrics({ scale: 4, capacity: CAPACITY });
    const statusTone = { live: "success", idle: "neutral", paused: "warning" } as const;

    return (
        <div className="space-y-6">
            <div className="flex items-center justify-end">
                <button
                    type="button"
                    onClick={() => setPaused(!paused)}
                    className="rounded-sm border border-zinc-200 px-3 py-1.5 text-xs font-medium hover:bg-zinc-100 dark:border-zinc-800 dark:hover:bg-zinc-900"
                >
                    {paused ? "Resume stream" : "Pause stream"}
                </button>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <StatCard title="Active calls" value={String(current?.activeCalls ?? "—")} icon={PhoneCall} live hint={`${CAPACITY} slots`} />
                <StatCard title="Calls / min" value={String(current?.callsPerMin ?? "—")} icon={Activity} live />
                <StatCard title="Avg latency" value={`${current?.latencyMs ?? 0} ms`} icon={Clock} live />
                <StatCard title="Credits left" value={`$${PLAN_QUOTA.credits}`} icon={CircleDollarSign} hint="burning ~$0.04/min" />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                <LiveLineChart series={series} dataKey="activeCalls" name="Active calls" color={COLORS.emerald} title="My concurrent calls" description="Last 2 minutes" area threshold={{ value: CAPACITY * 0.85, label: "85% of slots" }} yDomain={[0, CAPACITY]} />
                <LiveLineChart series={series} dataKey="callsPerMin" name="Calls/min" color={COLORS.blue} title="Calls per minute" area />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <LiveCallsTable calls={calls} showOrg={false} title="My live calls" />
                </div>
                <Panel title="Agent status" description="Live view of each agent">
                    <ul className="space-y-3">
                        {AGENTS.map((a) => (
                            <li key={a.id} className="flex items-center justify-between gap-3">
                                <span className="flex min-w-0 items-center gap-2 text-sm font-medium">
                                    {a.status === "live" && <LiveDot />}
                                    <span className="truncate">{a.name}</span>
                                </span>
                                <StatusPill tone={statusTone[a.status]}>{a.status === "live" ? "on call" : a.status}</StatusPill>
                            </li>
                        ))}
                    </ul>
                </Panel>
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                <TodayAgenda />
                <ActivityFeed items={CLIENT_ACTIVITY} title="Live events" />
            </div>
        </div>
    );
}
