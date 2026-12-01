"use client";

import { ArrowDownRight, ArrowUpRight, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Area, AreaChart, ResponsiveContainer } from "recharts";

import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";

// Chart palette — readable on both the light and dark surfaces.
export const COLORS = {
    emerald: "#10b981",
    blue: "#3b82f6",
    violet: "#8b5cf6",
    amber: "#f59e0b",
    rose: "#f43f5e",
    cyan: "#06b6d4",
    slate: "#64748b",
} as const;

export const AXIS_TICK = { fill: "currentColor", fontSize: 11, opacity: 0.6 } as const;
export const GRID_STROKE = "currentColor";

export function formatNumber(n: number): string {
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
    if (n >= 10_000) return `${(n / 1000).toFixed(1)}k`;
    return n.toLocaleString();
}

export function formatMoney(n: number): string {
    return `$${n.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}

export function formatDuration(seconds: number): string {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
}

// ---------------------------------------------------------------------------

export function LiveDot({ className }: { className?: string }) {
    return (
        <span className={cn("relative flex h-2 w-2", className)}>
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-500 opacity-60" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
        </span>
    );
}

export function LiveBadge({ label = "LIVE" }: { label?: string }) {
    return (
        <span className="inline-flex items-center gap-1.5 rounded-sm border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-600 dark:text-emerald-400">
            <LiveDot />
            {label}
        </span>
    );
}

export function DemoBadge() {
    return (
        <span
            title="This dashboard shows sample data until the backend is connected."
            className="inline-flex items-center rounded-sm border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-amber-600 dark:text-amber-400"
        >
            Sample data
        </span>
    );
}

// ---------------------------------------------------------------------------

interface StatCardProps {
    title: string;
    value: string;
    icon: LucideIcon;
    /** Percent change vs previous period; positive = up. */
    delta?: number;
    /** When a decrease is good (e.g. latency), flip the colouring. */
    invertDelta?: boolean;
    hint?: string;
    spark?: number[];
    sparkColor?: string;
    live?: boolean;
}

export function StatCard({
    title,
    value,
    icon: Icon,
    delta,
    invertDelta,
    hint,
    spark,
    sparkColor = COLORS.blue,
    live,
}: StatCardProps) {
    const good = delta === undefined ? true : invertDelta ? delta <= 0 : delta >= 0;
    return (
        <Card className="overflow-hidden">
            <CardContent className="p-5">
                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <p className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                            {title}
                            {live && <LiveDot />}
                        </p>
                        <p className="mt-1.5 truncate font-mono text-2xl font-bold tracking-tight">{value}</p>
                    </div>
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-zinc-200 bg-zinc-50 text-muted-foreground dark:border-zinc-800 dark:bg-zinc-900">
                        <Icon className="h-4 w-4" />
                    </span>
                </div>
                <div className="mt-3 flex items-end justify-between gap-3">
                    <div className="text-xs">
                        {delta !== undefined && (
                            <span
                                className={cn(
                                    "inline-flex items-center gap-0.5 font-semibold",
                                    good ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400",
                                )}
                            >
                                {delta >= 0 ? <ArrowUpRight className="h-3.5 w-3.5" /> : <ArrowDownRight className="h-3.5 w-3.5" />}
                                {Math.abs(delta).toFixed(1)}%
                            </span>
                        )}
                        {hint && <span className="ml-1.5 text-muted-foreground">{hint}</span>}
                    </div>
                    {spark && spark.length > 1 && (
                        <div className="h-8 w-24 shrink-0">
                            <ResponsiveContainer width="100%" height="100%">
                                <AreaChart data={spark.map((v, i) => ({ i, v }))} margin={{ top: 2, right: 0, bottom: 0, left: 0 }}>
                                    <Area
                                        type="monotone"
                                        dataKey="v"
                                        stroke={sparkColor}
                                        fill={sparkColor}
                                        fillOpacity={0.15}
                                        strokeWidth={1.5}
                                        dot={false}
                                        isAnimationActive={false}
                                    />
                                </AreaChart>
                            </ResponsiveContainer>
                        </div>
                    )}
                </div>
            </CardContent>
        </Card>
    );
}

// ---------------------------------------------------------------------------

interface PanelProps {
    title: string;
    description?: string;
    action?: ReactNode;
    className?: string;
    contentClassName?: string;
    children: ReactNode;
}

export function Panel({ title, description, action, className, contentClassName, children }: PanelProps) {
    return (
        <Card className={cn("overflow-hidden", className)}>
            <div className="flex items-start justify-between gap-3 border-b border-zinc-200 px-5 py-4 dark:border-zinc-800">
                <div className="min-w-0">
                    <h3 className="text-sm font-semibold">{title}</h3>
                    {description && <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>}
                </div>
                {action}
            </div>
            <CardContent className={cn("p-5", contentClassName)}>{children}</CardContent>
        </Card>
    );
}

// ---------------------------------------------------------------------------

interface TooltipPayload {
    name?: string;
    value?: number | string;
    color?: string;
    dataKey?: string;
}

export function ChartTooltip({
    active,
    payload,
    label,
    unit,
    prefix,
    labelFormatter,
}: {
    active?: boolean;
    payload?: TooltipPayload[];
    label?: string | number;
    unit?: string;
    prefix?: string;
    labelFormatter?: (label: string | number) => string;
}) {
    if (!active || !payload || payload.length === 0) return null;
    return (
        <div className="rounded-md border bg-background px-3 py-2 text-xs shadow-md">
            {label !== undefined && (
                <p className="mb-1 font-semibold">{labelFormatter ? labelFormatter(label) : label}</p>
            )}
            {payload.map((p) => (
                <p key={String(p.dataKey ?? p.name)} className="flex items-center gap-2">
                    <span className="h-2 w-2 rounded-full" style={{ background: p.color }} />
                    <span className="text-muted-foreground">{p.name}</span>
                    <span className="ml-auto pl-3 font-mono font-medium">
                        {prefix}
                        {typeof p.value === "number" ? p.value.toLocaleString() : p.value}
                        {unit}
                    </span>
                </p>
            ))}
        </div>
    );
}

export function ChartLegend({ items }: { items: { label: string; color: string }[] }) {
    return (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            {items.map((i) => (
                <span key={i.label} className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <span className="h-2 w-2 rounded-full" style={{ background: i.color }} />
                    {i.label}
                </span>
            ))}
        </div>
    );
}

export function StatusPill({
    tone,
    children,
}: {
    tone: "success" | "warning" | "danger" | "info" | "neutral";
    children: ReactNode;
}) {
    const toneClass = {
        success: "border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
        warning: "border-amber-500/30 bg-amber-500/10 text-amber-600 dark:text-amber-400",
        danger: "border-rose-500/30 bg-rose-500/10 text-rose-600 dark:text-rose-400",
        info: "border-blue-500/30 bg-blue-500/10 text-blue-600 dark:text-blue-400",
        neutral: "border-zinc-500/30 bg-zinc-500/10 text-zinc-600 dark:text-zinc-400",
    }[tone];
    return (
        <span
            className={cn(
                "inline-flex items-center rounded-sm border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide",
                toneClass,
            )}
        >
            {children}
        </span>
    );
}

export function MeterBar({
    value,
    max,
    color = COLORS.blue,
    className,
}: {
    value: number;
    max: number;
    color?: string;
    className?: string;
}) {
    const pct = Math.min(100, Math.max(0, (value / max) * 100));
    const barColor = pct > 90 ? COLORS.rose : pct > 75 ? COLORS.amber : color;
    return (
        <div className={cn("h-2 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800", className)}>
            <div className="h-full rounded-full transition-all duration-500" style={{ width: `${pct}%`, background: barColor }} />
        </div>
    );
}
