"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { StatusBadge, TotalsTable } from "@/app/partner/commission/StatementView";
import { ConfirmDialog } from "@/app/superadmin/billing/shared";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useAuth } from "@/lib/auth";
import { bpsToPct, commissionApi, fmtMoney, type Preview, type Statement } from "@/lib/commissionApi";

const prevMonth = () => {
    const d = new Date();
    d.setUTCDate(1);
    d.setUTCMonth(d.getUTCMonth() - 1);
    return d.toISOString().slice(0, 7);
};

export function StatementsTab({ initialPartner }: { initialPartner?: string }) {
    const { getAccessToken } = useAuth();
    const [period, setPeriod] = useState("");
    const [status, setStatus] = useState("");
    const [partner, setPartner] = useState(initialPartner ?? "");
    const [rows, setRows] = useState<Statement[]>([]);
    const [error, setError] = useState<string | null>(null);

    const [pvPeriod, setPvPeriod] = useState(prevMonth());
    const [preview, setPreview] = useState<Preview | null>(null);

    const [closePeriod, setClosePeriod] = useState(prevMonth());
    const [closing, setClosing] = useState(false);
    const [closeMsg, setCloseMsg] = useState<string | null>(null);

    const load = useCallback(async () => {
        setError(null);
        try {
            const r = await commissionApi.adminStatements(await getAccessToken(), {
                period: period || undefined,
                status: status || undefined,
                partner_org_id: partner ? parseInt(partner, 10) : undefined,
            });
            setRows(r.statements);
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not load statements");
        }
    }, [getAccessToken, period, status, partner]);

    useEffect(() => {
        void load();
    }, [load]);

    const runPreview = async () => {
        setError(null);
        setPreview(null);
        const id = parseInt(partner, 10);
        if (isNaN(id)) return setError("Enter a partner org id to preview.");
        try {
            setPreview(await commissionApi.adminPreview(await getAccessToken(), id, pvPeriod));
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not load the preview");
        }
    };

    const doClose = async (): Promise<string | null> => {
        try {
            const id = parseInt(partner, 10);
            const r = await commissionApi.close(await getAccessToken(), closePeriod, isNaN(id) ? undefined : id);
            const failed = r.results.filter((x) => x.error);
            setCloseMsg(
                `Closed ${r.results.length - failed.length} statement(s) for ${r.period}.` +
                    failed.map((f) => ` Partner #${f.partner_org_id}: ${f.error}.`).join(""),
            );
            void load();
            return null;
        } catch (e) {
            return e instanceof Error ? e.message : "Could not close the month";
        }
    };

    return (
        <div className="space-y-6">
            {error && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">{error}</div>}
            {closeMsg && <div className="rounded-md border border-green-200 bg-green-50 p-3 text-sm text-green-800">{closeMsg}</div>}

            <Card>
                <CardHeader><CardTitle>Statements</CardTitle></CardHeader>
                <CardContent className="space-y-4">
                    <div className="flex flex-wrap items-end gap-3">
                        <div className="space-y-1.5">
                            <Label htmlFor="f-period">Month (YYYY-MM)</Label>
                            <Input id="f-period" value={period} onChange={(e) => setPeriod(e.target.value)} placeholder="all" className="w-32" />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="f-status">Status</Label>
                            <select
                                id="f-status"
                                className="h-9 rounded-md border bg-background px-2 text-sm"
                                value={status}
                                onChange={(e) => setStatus(e.target.value)}
                            >
                                <option value="">all</option>
                                <option value="closed">closed (unpaid)</option>
                                <option value="paid">paid</option>
                            </select>
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="f-partner">Partner org id</Label>
                            <Input id="f-partner" value={partner} onChange={(e) => setPartner(e.target.value)} placeholder="all" className="w-28" />
                        </div>
                    </div>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>Month</TableHead>
                                <TableHead>Partner</TableHead>
                                <TableHead>Tier</TableHead>
                                <TableHead>Payable</TableHead>
                                <TableHead>Status</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map((s) => (
                                <TableRow key={s.id}>
                                    <TableCell>
                                        <Link className="text-blue-600 hover:underline" href={`/superadmin/commission/statements/${s.id}`}>
                                            {s.period}
                                        </Link>
                                    </TableCell>
                                    <TableCell>#{s.partner_org_id}</TableCell>
                                    <TableCell>{s.tier_name}</TableCell>
                                    <TableCell>
                                        {Object.entries(s.totals).map(([c, t]) => fmtMoney(t.payable, c)).join(", ") || "—"}
                                    </TableCell>
                                    <TableCell><StatusBadge status={s.status} /></TableCell>
                                </TableRow>
                            ))}
                            {rows.length === 0 && (
                                <TableRow><TableCell colSpan={5} className="text-muted-foreground">No statements.</TableCell></TableRow>
                            )}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            <Card>
                <CardHeader><CardTitle>Preview a partner&apos;s month</CardTitle></CardHeader>
                <CardContent className="space-y-4">
                    <div className="flex flex-wrap items-end gap-3">
                        <div className="space-y-1.5">
                            <Label htmlFor="pv-period">Month</Label>
                            <Input id="pv-period" value={pvPeriod} onChange={(e) => setPvPeriod(e.target.value)} className="w-32" />
                        </div>
                        <Button variant="outline" onClick={runPreview}>Preview (uses the partner org id above)</Button>
                    </div>
                    {preview && (
                        <div className="space-y-3">
                            <p className="text-sm">
                                Tier {preview.tier_name}, {bpsToPct(preview.package_rate_bps)} packages / {bpsToPct(preview.topup_rate_bps)} top-ups
                                {preview.override_applied ? " (override)" : ""}; revenue {fmtMoney(preview.revenue_gbp_minor, "GBP")}.
                            </p>
                            {preview.fx_missing.length > 0 && (
                                <p className="text-sm text-red-600">FX rate missing for {preview.fx_missing.join(", ")}: closing will fail.</p>
                            )}
                            <TotalsTable totals={preview.totals} />
                        </div>
                    )}
                </CardContent>
            </Card>

            <Card>
                <CardHeader><CardTitle>Close a month</CardTitle></CardHeader>
                <CardContent className="flex flex-wrap items-end gap-3">
                    <div className="space-y-1.5">
                        <Label htmlFor="c-period">Month</Label>
                        <Input id="c-period" value={closePeriod} onChange={(e) => setClosePeriod(e.target.value)} className="w-32" />
                    </div>
                    <Button onClick={() => setClosing(true)} disabled={!/^\d{4}-\d{2}$/.test(closePeriod)}>
                        Close month
                    </Button>
                    <p className="text-sm text-muted-foreground">
                        {partner ? `Partner #${partner} only.` : "All partners with activity."} Months must be closed in order.
                    </p>
                </CardContent>
            </Card>

            <ConfirmDialog
                open={closing}
                onClose={() => setClosing(false)}
                title={`Close ${closePeriod}`}
                description={<p>Closed statements cannot be changed. Commission rates and FX are frozen into the statement.</p>}
                confirmLabel="Close month"
                phrase={`CLOSE ${closePeriod}`}
                destructive
                onConfirm={doClose}
            />
        </div>
    );
}
