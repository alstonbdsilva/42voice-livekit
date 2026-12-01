'use client';

import React from 'react';

import { Card, CardContent } from '@/components/ui/card';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';

interface StatItemProps {
    label: string;
    value: string | number | null | undefined;
    formatter?: (val: number) => string;
    unit?: string;
}

function StatItem({ label, value, formatter, unit }: StatItemProps) {
    const isUntracked = value === null || value === undefined;

    let displayValue = '—';
    if (!isUntracked) {
        if (typeof value === 'number') {
            displayValue = formatter ? formatter(value) : value.toLocaleString();
            if (unit) displayValue += ` ${unit}`;
        } else {
            displayValue = String(value);
        }
    }

    return (
        <div className="flex flex-col px-4 py-3 min-w-[100px] flex-1">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1">
                {label}
            </span>
            {isUntracked ? (
                <TooltipProvider>
                    <Tooltip>
                        <TooltipTrigger asChild>
                            <span className="text-lg font-bold text-muted-foreground cursor-help select-none">
                                —
                            </span>
                        </TooltipTrigger>
                        <TooltipContent side="bottom" className="text-xs">
                            Not tracked for this run
                        </TooltipContent>
                    </Tooltip>
                </TooltipProvider>
            ) : (
                <span className="text-lg font-bold text-foreground tracking-tight">
                    {displayValue}
                </span>
            )}
        </div>
    );
}

function formatDurationSeconds(seconds: number): string {
    const mins = Math.floor(seconds / 60);
    const secs = Math.round(seconds % 60);
    if (mins === 0) return `${secs}s`;
    return `${mins}m ${secs}s`;
}

interface StatStripProps {
    durationSeconds?: number | null;
    userTurns?: number | null;
    botTurns?: number | null;
    avgLatencyMs?: number | null;
    toolCalls?: number | null;
    tokensUsed?: number | null;
    costUsd?: number | null;
}

export function StatStrip({
    durationSeconds,
    userTurns,
    botTurns,
    avgLatencyMs,
    toolCalls,
    tokensUsed,
    costUsd,
}: StatStripProps) {
    return (
        <Card className="border border-border bg-card shadow-sm overflow-hidden">
            <CardContent className="p-0">
                <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 divide-y sm:divide-y-0 sm:divide-x divide-border/60">
                    <StatItem
                        label="Duration"
                        value={durationSeconds}
                        formatter={formatDurationSeconds}
                    />
                    <StatItem
                        label="User Turns"
                        value={userTurns}
                    />
                    <StatItem
                        label="Bot Turns"
                        value={botTurns}
                    />
                    <StatItem
                        label="Avg Latency"
                        value={avgLatencyMs}
                        formatter={(val) => `${Math.round(val)}ms`}
                    />
                    <StatItem
                        label="Tool Calls"
                        value={toolCalls}
                    />
                    <StatItem
                        label="Tokens"
                        value={tokensUsed}
                    />
                    <StatItem
                        label="Cost"
                        value={costUsd}
                        formatter={(val) => `$${val.toFixed(4)}`}
                    />
                </div>
            </CardContent>
        </Card>
    );
}
