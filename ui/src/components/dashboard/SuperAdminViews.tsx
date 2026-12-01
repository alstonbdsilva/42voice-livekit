"use client";

import { Activity, Gauge, PhoneCall, ShieldCheck, Zap } from "lucide-react";

import { PARTNER_ACTIVITY, PLATFORM_ACTIVITY, SERVICES } from "./mock";
import { COLORS, MeterBar, Panel, StatCard } from "./primitives";
import { useLiveMetrics } from "./useLive";
import {
    ActivityFeed,
    LiveCallsTable,
    LiveLineChart,
    ServiceHealthPanel,
} from "./widgets";

const CAPACITY = 120;

export function SuperAdminRealtime() {
    const { series, current, calls, paused, setPaused } = useLiveMetrics({ scale: 40, capacity: CAPACITY });
    const errorsLastMin = series.slice(-30).reduce((s, p) => s + p.errors, 0);
    const providerSplit = [
        { name: "Twilio", value: Math.round((current?.activeCalls ?? 0) * 0.52) },
        { name: "Telnyx", value: Math.round((current?.activeCalls ?? 0) * 0.27) },
        { name: "Vonage", value: Math.round((current?.activeCalls ?? 0) * 0.14) },
        { name: "Plivo", value: Math.round((current?.activeCalls ?? 0) * 0.07) },
    ];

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
                <StatCard title="Active calls" value={String(current?.activeCalls ?? "—")} icon={PhoneCall} live hint={`${CAPACITY} max`} />
                <StatCard title="Calls / min" value={String(current?.callsPerMin ?? "—")} icon={Activity} live />
                <StatCard title="Avg latency" value={`${current?.latencyMs ?? 0} ms`} icon={Zap} live />
                <StatCard title="Errors (last min)" value={String(errorsLastMin)} icon={ShieldCheck} live invertDelta />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                <LiveLineChart series={series} dataKey="activeCalls" name="Active calls" color={COLORS.emerald} title="Concurrent calls" description="Platform-wide, last 2 minutes" area threshold={{ value: CAPACITY * 0.85, label: "85% capacity" }} yDomain={[0, CAPACITY]} />
                <LiveLineChart series={series} dataKey="latencyMs" name="Latency" color={COLORS.amber} title="Response latency" description="End-to-end bot response time" unit=" ms" threshold={{ value: 800, label: "SLO 800ms" }} />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <LiveLineChart series={series} dataKey="callsPerMin" name="Calls/min" color={COLORS.blue} title="Throughput" description="Calls started per minute" area height={200} />
                <LiveLineChart series={series} dataKey="tokensPerMin" name="Tokens/min" color={COLORS.violet} title="LLM token usage" description="Tokens consumed per minute" height={200} />
                <Panel title="Capacity" description="Concurrent call slots in use">
                    <div className="space-y-5">
                        <div>
                            <div className="mb-1.5 flex items-center justify-between text-xs">
                                <span className="flex items-center gap-1.5 text-muted-foreground">
                                    <Gauge className="h-3.5 w-3.5" /> Platform
                                </span>
                                <span className="font-mono">
                                    {current?.activeCalls ?? 0} / {CAPACITY}
                                </span>
                            </div>
                            <MeterBar value={current?.activeCalls ?? 0} max={CAPACITY} color={COLORS.emerald} />
                        </div>
                        {providerSplit.map((p) => (
                            <div key={p.name}>
                                <div className="mb-1.5 flex items-center justify-between text-xs">
                                    <span className="text-muted-foreground">{p.name}</span>
                                    <span className="font-mono">{p.value} calls</span>
                                </div>
                                <MeterBar value={p.value} max={CAPACITY * 0.6} color={COLORS.blue} />
                            </div>
                        ))}
                    </div>
                </Panel>
            </div>

            <LiveCallsTable calls={calls} title="Live calls across the platform" />

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
                <ServiceHealthPanel services={SERVICES} />
                <ActivityFeed items={[...PLATFORM_ACTIVITY.slice(0, 2), ...PARTNER_ACTIVITY.slice(0, 3)]} title="Event stream" />
            </div>
        </div>
    );
}

