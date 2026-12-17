"use client";

import { useEffect, useState } from "react";

import { getWorkflowLatencyApiV1WorkflowWorkflowIdLatencyGet } from "@/client/sdk.gen";
import type { LatencyStat, LatencyTurnGroup, WorkflowLatencyResponse } from "@/client/types.gen";
import { Panel } from "@/components/dashboard/primitives";
import { detailFromError } from "@/lib/apiError";

function stageName(key: string): string {
    return key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function ms(value: number | null): string {
    return value === null ? "—" : `${value.toLocaleString("en-US")} ms`;
}

function Row({ name, stat, strong }: { name: string; stat: LatencyStat; strong?: boolean }) {
    return (
        <tr className={strong ? "font-semibold" : undefined}>
            <td className="px-5 py-2.5">{name}</td>
            <td className="px-3 py-2.5 text-right tabular-nums">{ms(stat.p50_ms)}</td>
            <td className="px-3 py-2.5 text-right tabular-nums">{ms(stat.p95_ms)}</td>
            <td className="px-5 py-2.5 text-right tabular-nums text-muted-foreground">{stat.count}</td>
        </tr>
    );
}

function GroupTable({ title, group }: { title: string; group: LatencyTurnGroup }) {
    if (group.total.count === 0) return null;
    return (
        <div className="overflow-x-auto">
            <table className="w-full text-sm">
                <thead>
                    <tr className="border-b border-zinc-200 text-left text-xs text-muted-foreground dark:border-zinc-800">
                        <th className="px-5 py-2.5 font-semibold">{title}</th>
                        <th className="px-3 py-2.5 text-right font-semibold">Typical (p50)</th>
                        <th className="px-3 py-2.5 text-right font-semibold">Slow (p95)</th>
                        <th className="px-5 py-2.5 text-right font-semibold">Turns</th>
                    </tr>
                </thead>
                <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                    <Row name="Total response time" stat={group.total} strong />
                    <Row name="Deciding the caller has finished" stat={group.turn_end} strong />
                    {group.stages.map((s) => (
                        <Row key={s.key} name={stageName(s.key)} stat={s} />
                    ))}
                </tbody>
            </table>
        </div>
    );
}

export function LatencyPanel({ workflowId }: { workflowId: number }) {
    const [data, setData] = useState<WorkflowLatencyResponse | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        let active = true;
        getWorkflowLatencyApiV1WorkflowWorkflowIdLatencyGet({ path: { workflow_id: workflowId } })
            .then((res) => {
                if (!active) return;
                if (res.error || !res.data) setError(detailFromError(res.error, "Failed to load response times"));
                else setData(res.data);
            })
            .catch((err) => active && setError(detailFromError(err, "Failed to load response times")));
        return () => {
            active = false;
        };
    }, [workflowId]);

    return (
        <Panel
            title="Response time"
            description="From the caller going silent to the agent speaking, over the last 100 calls"
            contentClassName="p-0"
        >
            {data && data.calls > 0 ? (
                <>
                    <GroupTable title="Normal turns" group={data.turns} />
                    <GroupTable title="Turns that used a tool" group={data.tool_turns} />
                </>
            ) : (
                <p className="px-5 py-4 text-sm text-muted-foreground">
                    {error ?? (data ? "No response times recorded yet. They appear after the next voice call." : "Loading…")}
                </p>
            )}
        </Panel>
    );
}
