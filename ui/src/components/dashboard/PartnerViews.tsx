"use client";

import { Activity, Gauge, Phone, PhoneCall } from "lucide-react";

import { CLIENTS, PARTNER_ACTIVITY } from "./mock";
import { COLORS, MeterBar, Panel, StatCard } from "./primitives";
import { useLiveMetrics } from "./useLive";
import {
    ActivityFeed,
    LiveCallsTable,
    LiveLineChart,
} from "./widgets";

const CAPACITY = 25;
const MY_CLIENTS = CLIENTS.slice(0, 5);

export function PartnerRealtime() {
    const { series, current, calls, paused, setPaused } = useLiveMetrics({ scale: 9, capacity: CAPACITY });
    const perClient = MY_CLIENTS.map((c, i) => ({
        name: c.name,
        live: Math.max(0, Math.round((current?.activeCalls ?? 0) * [0.32, 0.22, 0.18, 0.1, 0.18][i])),
    }));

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
                <StatCard title="Avg latency" value={`${current?.latencyMs ?? 0} ms`} icon={Gauge} live />
                <StatCard title="Free slots" value={String(Math.max(0, CAPACITY - (current?.activeCalls ?? 0)))} icon={Phone} live />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                <LiveLineChart series={series} dataKey="activeCalls" name="Active calls" color={COLORS.emerald} title="Concurrent calls" description="Across your clients, last 2 minutes" area threshold={{ value: CAPACITY * 0.85, label: "85% of slots" }} yDomain={[0, CAPACITY]} />
                <LiveLineChart series={series} dataKey="callsPerMin" name="Calls/min" color={COLORS.blue} title="Throughput" description="Calls started per minute" area />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <LiveLineChart series={series} dataKey="latencyMs" name="Latency" color={COLORS.amber} title="Response latency" unit=" ms" height={200} />
                <LiveLineChart series={series} dataKey="tokensPerMin" name="Tokens/min" color={COLORS.violet} title="Token usage" height={200} />
                <Panel title="Live calls by client" description="Who is on a call right now">
                    <div className="space-y-4">
                        {perClient.map((c) => (
                            <div key={c.name}>
                                <div className="mb-1.5 flex items-center justify-between text-xs">
                                    <span className="font-medium">{c.name}</span>
                                    <span className="font-mono text-muted-foreground">{c.live} live</span>
                                </div>
                                <MeterBar value={c.live} max={Math.max(6, CAPACITY / 2)} color={COLORS.blue} />
                            </div>
                        ))}
                    </div>
                </Panel>
            </div>

            <LiveCallsTable calls={calls} title="Live calls" />
            <ActivityFeed items={PARTNER_ACTIVITY} title="Event stream" />
        </div>
    );
}
