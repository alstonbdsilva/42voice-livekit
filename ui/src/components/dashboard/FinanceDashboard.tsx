"use client";

import {
    AlertTriangle,
    BadgePercent,
    CircleDollarSign,
    Clock,
    Download,
    Hourglass,
    Landmark,
    PiggyBank,
    ShoppingCart,
    Timer,
    Wallet,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
    Bar,
    CartesianGrid,
    Cell,
    ComposedChart,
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
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import type { LocalUser } from "@/lib/auth";
import { useAuth } from "@/lib/auth";
import { type FinanceSummary, plansApi, type ServiceType } from "@/lib/plansApi";
import { cn } from "@/lib/utils";

import {
    AXIS_TICK,
    ChartLegend,
    ChartTooltip,
    COLORS,
    formatNumber,
    GRID_STROKE,
    Panel,
    StatCard,
    StatusPill,
} from "./primitives";

const GRID = <CartesianGrid strokeDasharray="3 3" stroke={GRID_STROKE} strokeOpacity={0.1} vertical={false} />;
type Period = 3 | 6 | 12;

const SERVICES: Record<ServiceType, { label: string; color: string }> = {
    llm: { label: "LLM", color: COLORS.violet },
    realtime: { label: "Realtime voice", color: COLORS.cyan },
    stt: { label: "Speech-to-Text", color: COLORS.amber },
    tts: { label: "Text-to-Speech", color: COLORS.emerald },
    telephony: { label: "Telephony", color: COLORS.blue },
};
const PLAN_COLORS = [COLORS.blue, COLORS.violet, COLORS.emerald, COLORS.amber, COLORS.cyan, COLORS.slate];

const usd = (n: number) =>
    `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const percent = (n: number | null) => (n === null ? "—" : `${n.toFixed(1)}%`);
const minutesText = (n: number) => `${n.toLocaleString("en-US", { maximumFractionDigits: 1 })} min`;
const monthLabel = (key: string) =>
    new Date(`${key}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone: "UTC" });
const dateText = (value: string | null) =>
    value ? new Date(value).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—";

/** CSV cell, quoted; a leading =+-@ is defused so spreadsheets do not run it. */
const cell = (value: string | number | null) => {
    const text = String(value ?? "");
    const safe = typeof value === "string" && /^[=+\-@]/.test(text) ? `'${text}` : text;
    return `"${safe.replaceAll('"', '""')}"`;
};

function toCsv(data: FinanceSummary): string {
    const rows: (string | number | null)[][] = [
        ["Month", "Revenue USD", "Estimated cost USD", "Profit USD", "Margin %"],
        ...data.monthly.map((m) => [m.month, m.revenue, m.cost, m.profit, m.margin_percent]),
        [],
        ["Partner", "Revenue USD", "Estimated cost USD", "Profit USD", "Margin %", "Call minutes"],
        ...data.organizations.map((o) => [o.name, o.revenue, o.cost, o.profit, o.margin_percent, o.minutes_used]),
    ];
    return rows.map((r) => r.map(cell).join(",")).join("\n");
}

const Empty = ({ children }: { children: string }) => (
    <p className="py-10 text-center text-sm text-muted-foreground">{children}</p>
);

const TH = "px-3 py-2.5 font-semibold first:px-5 last:px-5";
const TD = "px-3 py-3 text-xs first:px-5 last:px-5";

function Table({ head, rightFrom, children }: { head: string[]; rightFrom: number; children: React.ReactNode }) {
    return (
        <div className="overflow-x-auto">
            <table className="w-full text-sm">
                <thead>
                    <tr className="border-b border-zinc-200 text-left text-xs text-muted-foreground dark:border-zinc-800">
                        {head.map((h, i) => (
                            <th key={h} className={cn(TH, i >= rightFrom && "text-right")}>
                                {h}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">{children}</tbody>
            </table>
        </div>
    );
}

export function FinanceDashboard() {
    const { user, loading: authLoading, getAccessToken } = useAuth();
    const u = user as LocalUser | undefined;
    const isSuperAdmin = Boolean(u?.is_superuser || u?.role === "superadmin");
    const [period, setPeriod] = useState<Period>(12);
    const [data, setData] = useState<FinanceSummary | null>(null);
    const [error, setError] = useState<string | null>(null);

    // Read through a ref so a new function identity does not refetch.
    const tokenRef = useRef(getAccessToken);
    tokenRef.current = getAccessToken;
    // Only the newest request may fill the page.
    const latest = useRef(0);

    const load = useCallback(async (months: Period) => {
        const request = ++latest.current;
        setError(null);
        try {
            const summary = await plansApi.finance(await tokenRef.current(), months);
            if (request === latest.current) setData(summary);
        } catch (e) {
            if (request === latest.current) setError(e instanceof Error ? e.message : "Failed to load the financial figures");
        }
    }, []);

    const ready = !authLoading && Boolean(user) && isSuperAdmin;
    useEffect(() => {
        if (ready) void load(period);
    }, [ready, period, load]);

    if (authLoading) return null;

    if (!isSuperAdmin) {
        return (
            <div className="container mx-auto px-4 py-16 text-center">
                <Landmark className="mx-auto mb-3 h-8 w-8 text-muted-foreground" />
                <h1 className="text-xl font-bold">Restricted</h1>
                <p className="mt-1 text-sm text-muted-foreground">The Financial Dashboard is only available to Super Admins.</p>
            </div>
        );
    }

    // Figures of another period are not shown while this one loads.
    const shown = data?.months === period ? data : null;

    const exportCsv = () => {
        if (!shown) return;
        const url = URL.createObjectURL(new Blob([toCsv(shown)], { type: "text/csv" }));
        const a = document.createElement("a");
        a.href = url;
        a.download = `financial-summary-${period}m.csv`;
        a.click();
        URL.revokeObjectURL(url);
    };

    return (
        <div className="container mx-auto px-4 py-8">
            {/* Header */}
            <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
                <div>
                    <span className="mb-1.5 inline-block rounded-sm border border-zinc-200 bg-zinc-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground dark:border-zinc-800 dark:bg-zinc-900">
                        Super Admin only
                    </span>
                    <h1 className="text-2xl font-bold">Financial Dashboard</h1>
                    <p className="text-sm text-muted-foreground">
                        Plan sales, estimated provider costs and profit across the platform. All amounts in USD.
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <div className="flex items-center gap-1 rounded-sm border border-zinc-200 p-0.5 dark:border-zinc-800">
                        {([3, 6, 12] as Period[]).map((p) => (
                            <button
                                key={p}
                                type="button"
                                aria-pressed={p === period}
                                onClick={() => setPeriod(p)}
                                className={cn(
                                    "rounded-sm px-2.5 py-1 text-xs font-medium transition-colors",
                                    p === period ? "bg-zinc-950 text-white dark:bg-white dark:text-zinc-950" : "text-muted-foreground hover:bg-zinc-100 dark:hover:bg-zinc-900",
                                )}
                            >
                                {p}M
                            </button>
                        ))}
                    </div>
                    <Button variant="outline" size="sm" onClick={exportCsv} disabled={!shown} className="h-8 rounded-sm text-xs">
                        <Download className="mr-1.5 h-3.5 w-3.5" />
                        Export CSV
                    </Button>
                </div>
            </div>

            {error ? (
                <div role="alert" className="py-16 text-center">
                    <p className="mb-3 text-sm text-destructive">{error}</p>
                    <Button variant="outline" size="sm" onClick={() => void load(period)}>
                        Try again
                    </Button>
                </div>
            ) : !shown ? (
                <Empty>Loading financial figures…</Empty>
            ) : (
                <Figures data={shown} getToken={() => tokenRef.current()} />
            )}
        </div>
    );
}

function Figures({ data, getToken }: { data: FinanceSummary; getToken: () => Promise<string | null> }) {
    const { totals, minutes, months } = data;
    const monthly = data.monthly.map((m) => ({ ...m, label: monthLabel(m.month) }));
    const services = data.cost_by_service.map((s) => ({ ...SERVICES[s.service], value: s.cost }));
    const invoices = data.recent_purchases.filter((p) => p.status === "paid" && p.invoice_number);
    const versus = `vs previous ${months} months`;

    const download = async (purchase: FinanceSummary["recent_purchases"][number]) => {
        try {
            await plansApi.downloadInvoice(await getToken(), purchase);
        } catch (e) {
            toast.error(e instanceof Error ? e.message : "Could not download the invoice");
        }
    };

    return (
        <div className="space-y-6">
            {data.unpriced.length > 0 && (
                <div role="alert" className="flex gap-3 rounded-md border border-amber-500/30 bg-amber-500/10 px-4 py-3">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                    <div className="text-xs">
                        <p className="font-semibold">Costs are incomplete: the rate card has no price for some usage.</p>
                        <p className="mt-1 text-muted-foreground">
                            Add these in Plans &amp; Pricing → rate card:{" "}
                            {data.unpriced.map((x) => `${x.item} (${x.runs} runs)`).join("; ")}
                        </p>
                    </div>
                </div>
            )}

            {data.unrecorded_runs > 0 && (
                <p role="status" className="rounded-md border px-4 py-3 text-xs text-muted-foreground">
                    {data.unrecorded_runs} realtime {data.unrecorded_runs === 1 ? "call" : "calls"} recorded no token usage, so the
                    model cost of {data.unrecorded_runs === 1 ? "that call" : "those calls"} is not included. Nothing to add in the
                    rate card.
                </p>
            )}

            {(data.unconverted_currencies?.length ?? 0) > 0 && (
                <p role="status" className="rounded-md border px-4 py-3 text-xs text-muted-foreground">
                    No exchange rate is set for {data.unconverted_currencies?.join(", ")}, so those sales are left out of the USD
                    totals. Add a rate in Billing settings.
                </p>
            )}
            {(data.revenue_by_currency?.length ?? 0) > 0 && (
                <Panel title="Revenue by currency" description={`Charged amounts, last ${months} months; USD uses the fixed rates in Billing settings`}>
                    <ul className="space-y-2">
                        {data.revenue_by_currency?.map((r) => (
                            <li key={r.currency} className="flex items-center gap-2 text-xs">
                                <span className="font-medium">{r.currency}</span>
                                <span className="text-muted-foreground">{r.sales} sold</span>
                                <span className="ml-auto font-mono font-medium">
                                    {r.revenue.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {r.currency}
                                </span>
                                <span className="w-28 text-right font-mono text-muted-foreground">
                                    {r.rate_to_usd === null ? "no rate" : usd(r.revenue_usd)}
                                </span>
                            </li>
                        ))}
                    </ul>
                </Panel>
            )}

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <StatCard
                    title={`Revenue (${months}M)`}
                    value={usd(totals.revenue)}
                    icon={CircleDollarSign}
                    delta={totals.revenue_change_percent ?? undefined}
                    hint={totals.revenue_change_percent === null ? "Paid plan purchases" : versus}
                />
                <StatCard
                    title="Provider costs (estimate)"
                    value={usd(totals.cost)}
                    icon={Wallet}
                    delta={totals.cost_change_percent ?? undefined}
                    invertDelta
                    hint={totals.cost_change_percent === null ? "Call usage × rate card" : versus}
                />
                <StatCard title="Gross profit" value={usd(totals.profit)} icon={PiggyBank} hint="Before payment fees and tax" />
                <StatCard title="Gross margin" value={percent(totals.margin_percent)} icon={BadgePercent} hint="Profit ÷ revenue" />
                <StatCard title="Plans sold" value={formatNumber(totals.sales)} icon={ShoppingCart} hint={`In ${months} months`} />
                <StatCard title="Minutes sold" value={minutesText(minutes.sold)} icon={Timer} hint={`In ${months} months`} />
                <StatCard title="Plan minutes used" value={minutesText(minutes.used)} icon={Clock} hint={`In ${months} months`} />
                <StatCard title="Minutes still to deliver" value={minutesText(minutes.unused)} icon={Hourglass} hint="Bought, unused, not expired" />
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <Panel
                        title="Revenue, cost & profit"
                        description="Revenue counts on the purchase date, cost on the call date"
                        action={
                            <ChartLegend
                                items={[
                                    { label: "Revenue", color: COLORS.emerald },
                                    { label: "Cost", color: COLORS.rose },
                                    { label: "Profit", color: COLORS.violet },
                                ]}
                            />
                        }
                    >
                        <div className="h-80 text-foreground">
                            <ResponsiveContainer width="100%" height="100%">
                                <ComposedChart data={monthly} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
                                    {GRID}
                                    <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} />
                                    <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} tickFormatter={(v) => `${v < 0 ? "-" : ""}$${formatNumber(Math.abs(v))}`} />
                                    <Tooltip content={<ChartTooltip prefix="$" />} cursor={{ fill: "currentColor", opacity: 0.05 }} />
                                    <ReferenceLine y={0} stroke="currentColor" strokeOpacity={0.3} />
                                    <Bar dataKey="revenue" name="Revenue" fill={COLORS.emerald} radius={[3, 3, 0, 0]} barSize={18} />
                                    <Bar dataKey="cost" name="Cost" fill={COLORS.rose} radius={[3, 3, 0, 0]} barSize={18} />
                                    <Line type="monotone" dataKey="profit" name="Profit" stroke={COLORS.violet} strokeWidth={2.5} dot={{ r: 3 }} />
                                </ComposedChart>
                            </ResponsiveContainer>
                        </div>
                    </Panel>
                </div>
                <Panel title="Where the money goes" description="Estimated provider cost by service">
                    {services.length === 0 ? (
                        <Empty>No priced call usage yet.</Empty>
                    ) : (
                        <>
                            <div className="mx-auto h-48 w-48">
                                <ResponsiveContainer width="100%" height="100%">
                                    <PieChart>
                                        <Pie data={services} dataKey="value" nameKey="label" innerRadius={58} outerRadius={84} paddingAngle={2} stroke="none">
                                            {services.map((d) => (
                                                <Cell key={d.label} fill={d.color} />
                                            ))}
                                        </Pie>
                                        <Tooltip content={<ChartTooltip prefix="$" />} />
                                    </PieChart>
                                </ResponsiveContainer>
                            </div>
                            <ul className="mt-4 space-y-2">
                                {services.map((d) => (
                                    <li key={d.label} className="flex items-center gap-2 text-xs">
                                        <span className="h-2.5 w-2.5 rounded-sm" style={{ background: d.color }} />
                                        <span className="text-muted-foreground">{d.label}</span>
                                        <span className="ml-auto font-mono font-medium">{usd(d.value)}</span>
                                    </li>
                                ))}
                            </ul>
                        </>
                    )}
                </Panel>
            </div>

            <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="xl:col-span-2">
                    <Panel title="Gross margin trend" description="Months without sales have no margin">
                        <div className="h-60 text-foreground">
                            <ResponsiveContainer width="100%" height="100%">
                                <LineChart data={monthly} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
                                    {GRID}
                                    <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} />
                                    <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} tickFormatter={(v) => `${v}%`} />
                                    <Tooltip content={<ChartTooltip unit="%" />} />
                                    <Line type="monotone" dataKey="margin_percent" name="Margin" stroke={COLORS.cyan} strokeWidth={2.5} dot={{ r: 3 }} />
                                </LineChart>
                            </ResponsiveContainer>
                        </div>
                    </Panel>
                </div>
                <Panel title="Revenue by plan" description={`Last ${months} months`}>
                    {data.by_plan.length === 0 ? (
                        <Empty>No sales yet.</Empty>
                    ) : (
                        <ul className="space-y-3">
                            {data.by_plan.map((p, i) => (
                                <li key={p.plan} className="flex items-center gap-2 text-xs">
                                    <span className="h-2.5 w-2.5 rounded-sm" style={{ background: PLAN_COLORS[i % PLAN_COLORS.length] }} />
                                    <span className="font-medium">{p.plan}</span>
                                    <span className="text-muted-foreground">{p.sales} sold</span>
                                    <span className="ml-auto font-mono font-medium">{usd(p.revenue)}</span>
                                </li>
                            ))}
                        </ul>
                    )}
                </Panel>
            </div>

            <Panel title="Revenue & cost by partner" description={`Partner and their clients together, last ${months} months`} contentClassName="p-0">
                {data.organizations.length === 0 ? (
                    <Empty>No sales or calls yet.</Empty>
                ) : (
                    <Table head={["Partner", "Revenue", "Cost", "Profit", "Margin", "Call minutes"]} rightFrom={1}>
                        {data.organizations.map((o) => (
                            <tr key={o.organization_id}>
                                <td className={cn(TD, "text-sm font-semibold")}>{o.name}</td>
                                <td className={cn(TD, "text-right font-mono")}>{usd(o.revenue)}</td>
                                <td className={cn(TD, "text-right font-mono")}>{usd(o.cost)}</td>
                                <td className={cn(TD, "text-right font-mono font-semibold", o.profit < 0 && "text-rose-600 dark:text-rose-400")}>{usd(o.profit)}</td>
                                <td className={cn(TD, "text-right font-mono")}>{percent(o.margin_percent)}</td>
                                <td className={cn(TD, "text-right font-mono")}>{minutesText(o.minutes_used)}</td>
                            </tr>
                        ))}
                    </Table>
                )}
            </Panel>

            <Panel title="Invoices" description="Latest paid invoices" contentClassName="p-0">
                {invoices.length === 0 ? (
                    <Empty>No invoices yet.</Empty>
                ) : (
                    <Table head={["Invoice", "Customer", "Plan", "Paid on", "Amount", "PDF"]} rightFrom={4}>
                        {invoices.map((p) => (
                            <tr key={p.id}>
                                <td className={cn(TD, "font-mono")}>{p.invoice_number}</td>
                                <td className={cn(TD, "text-sm font-medium")}>{p.customer_name || p.customer_email || p.organization_name}</td>
                                <td className={TD}>{p.plan_name}</td>
                                <td className={cn(TD, "text-muted-foreground")}>{dateText(p.paid_at)}</td>
                                <td className={cn(TD, "text-right font-mono font-semibold")}>{usd(p.amount_paid_usd)}</td>
                                <td className={cn(TD, "text-right")}>
                                    <Button variant="ghost" size="sm" className="h-7" aria-label={`Download invoice ${p.invoice_number}`} onClick={() => void download(p)}>
                                        <Download className="h-3.5 w-3.5" />
                                    </Button>
                                </td>
                            </tr>
                        ))}
                    </Table>
                )}
            </Panel>

            <Panel title="Recent transactions" description="Latest plan checkouts, all time" contentClassName="p-0">
                {data.recent_purchases.length === 0 ? (
                    <Empty>No transactions yet.</Empty>
                ) : (
                    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
                        {data.recent_purchases.map((p) => (
                            <li key={p.id} className="flex items-center gap-4 px-5 py-3">
                                <div className="min-w-0 flex-1">
                                    <p className="text-sm font-medium">{p.plan_name} plan</p>
                                    <p className="truncate text-xs text-muted-foreground">{p.organization_name}</p>
                                </div>
                                <span className="hidden text-xs text-muted-foreground sm:block">{dateText(p.paid_at ?? p.created_at)}</span>
                                <span className="w-24 text-right font-mono text-sm font-semibold">{usd(p.status === "paid" ? p.amount_paid_usd : p.price_usd)}</span>
                                <StatusPill tone={p.status === "paid" ? "success" : p.status === "failed" ? "danger" : "warning"}>
                                    {p.status === "pending" ? "not completed" : p.status}
                                </StatusPill>
                            </li>
                        ))}
                    </ul>
                )}
            </Panel>
        </div>
    );
}
