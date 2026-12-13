"use client";

import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useAuth } from "@/lib/auth";
import { bpsToPct, commissionApi, currentPeriod, fmtMoney, type Preview, type Statement } from "@/lib/commissionApi";

import { StatusBadge, TotalsTable } from "./StatementView";

export default function PartnerCommissionPage() {
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const [summary, setSummary] = useState<Preview | null>(null);
    const [statements, setStatements] = useState<Statement[]>([]);
    const [error, setError] = useState<string | null>(null);
    const [loading, setLoading] = useState(true);
    const period = currentPeriod();

    const load = useCallback(async () => {
        try {
            const t = await getAccessToken();
            const [s, l] = await Promise.all([commissionApi.summary(t, period), commissionApi.statements(t)]);
            setSummary(s);
            setStatements(l.statements);
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not load commission");
        } finally {
            setLoading(false);
        }
    }, [getAccessToken, period]);

    useEffect(() => {
        if (authLoading || !user) return;
        void load();
    }, [authLoading, user, load]);

    if (authLoading || loading) {
        return (
            <main className="container mx-auto flex min-h-[400px] items-center justify-center px-4 py-8">
                <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </main>
        );
    }

    const next = summary?.next_tier;
    const toNext = summary?.revenue_to_next_tier_gbp_minor ?? null;
    const pct =
        next && toNext != null && next.min_gbp_minor > 0
            ? Math.max(0, Math.min(100, ((next.min_gbp_minor - toNext) / next.min_gbp_minor) * 100))
            : 100;

    return (
        <main className="container mx-auto max-w-5xl space-y-6 px-4 py-8">
            <div>
                <h1 className="text-2xl font-semibold">Commission</h1>
                <p className="text-sm text-muted-foreground">Earnings from your clients&apos; payments.</p>
            </div>
            {error && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">{error}</div>}

            {summary && (
                <Card>
                    <CardHeader>
                        <CardTitle>This month ({period}) - provisional</CardTitle>
                        <CardDescription>
                            Tier {summary.tier_name}: {bpsToPct(summary.package_rate_bps)} on packages,{" "}
                            {bpsToPct(summary.topup_rate_bps)} on top-ups{summary.override_applied ? " (fixed rate set for you)" : ""}.
                            Month revenue so far {fmtMoney(summary.revenue_gbp_minor, "GBP")}. Final figures are set when the month is closed.
                        </CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-4">
                        {next && toNext != null ? (
                            <div className="space-y-1.5">
                                <Progress value={pct} />
                                <p className="text-sm text-muted-foreground">
                                    {fmtMoney(toNext, "GBP")} more this month to reach {next.name} ({bpsToPct(next.package_bps)} packages,{" "}
                                    {bpsToPct(next.topup_bps)} top-ups).
                                </p>
                            </div>
                        ) : (
                            <p className="text-sm text-muted-foreground">You are on the top tier.</p>
                        )}
                        {summary.fx_missing.length > 0 && (
                            <p className="text-sm text-amber-700">Awaiting exchange rate for {summary.fx_missing.join(", ")}.</p>
                        )}
                        <TotalsTable totals={summary.totals} />
                    </CardContent>
                </Card>
            )}

            <Card>
                <CardHeader>
                    <CardTitle>Statements</CardTitle>
                </CardHeader>
                <CardContent>
                    {statements.length === 0 ? (
                        <p className="text-sm text-muted-foreground">No statements yet.</p>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead>Month</TableHead>
                                    <TableHead>Tier</TableHead>
                                    <TableHead>Payable</TableHead>
                                    <TableHead>Status</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {statements.map((s) => (
                                    <TableRow key={s.id}>
                                        <TableCell>
                                            <Link className="text-blue-600 hover:underline" href={`/partner/commission/statements/${s.id}`}>
                                                {s.period}
                                            </Link>
                                        </TableCell>
                                        <TableCell>{s.tier_name}</TableCell>
                                        <TableCell>
                                            {Object.entries(s.totals)
                                                .map(([c, t]) => fmtMoney(t.payable, c))
                                                .join(", ") || "—"}
                                        </TableCell>
                                        <TableCell><StatusBadge status={s.status} /></TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>
        </main>
    );
}
