"use client";

import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { bpsToPct, clientLabel, fmtMoney, type Line, type Statement, type Totals } from "@/lib/commissionApi";

/** What is owed, one row per currency (commission is paid in the currency of the payment). */
export function TotalsTable({ totals }: { totals: Totals }) {
    const rows = Object.entries(totals);
    if (rows.length === 0) return <p className="text-sm text-muted-foreground">Nothing earned yet.</p>;
    return (
        <Table>
            <TableHeader>
                <TableRow>
                    <TableHead>Currency</TableHead>
                    <TableHead className="text-right">Earned</TableHead>
                    <TableHead className="text-right">Clawed back</TableHead>
                    <TableHead className="text-right">Reinstated</TableHead>
                    <TableHead className="text-right">Adjustments</TableHead>
                    <TableHead className="text-right">Payable</TableHead>
                </TableRow>
            </TableHeader>
            <TableBody>
                {rows.map(([cur, t]) => (
                    <TableRow key={cur}>
                        <TableCell className="font-medium">{cur}</TableCell>
                        <TableCell className="text-right">{fmtMoney(t.earned, cur)}</TableCell>
                        <TableCell className="text-right">{fmtMoney(t.clawed_back, cur)}</TableCell>
                        <TableCell className="text-right">{fmtMoney(t.reinstated, cur)}</TableCell>
                        <TableCell className="text-right">{fmtMoney(t.adjustments, cur)}</TableCell>
                        <TableCell className="text-right font-semibold">{fmtMoney(t.payable, cur)}</TableCell>
                    </TableRow>
                ))}
            </TableBody>
        </Table>
    );
}

export function LinesTable({ lines }: { lines: Line[] }) {
    if (lines.length === 0) return <p className="text-sm text-muted-foreground">No lines.</p>;
    return (
        <Table>
            <TableHeader>
                <TableRow>
                    <TableHead>Date</TableHead>
                    <TableHead>Kind</TableHead>
                    <TableHead>Category</TableHead>
                    <TableHead>Client</TableHead>
                    <TableHead className="text-right">Net</TableHead>
                    <TableHead className="text-right">Rate</TableHead>
                    <TableHead className="text-right">Commission</TableHead>
                    <TableHead>Memo</TableHead>
                </TableRow>
            </TableHeader>
            <TableBody>
                {lines.map((l) => (
                    <TableRow key={l.id}>
                        <TableCell>{l.paid_at ? new Date(l.paid_at).toLocaleDateString() : "—"}</TableCell>
                        <TableCell>{l.kind}</TableCell>
                        <TableCell>{l.category}</TableCell>
                        <TableCell>{clientLabel(l.client_org_id)}</TableCell>
                        <TableCell className="text-right">{fmtMoney(l.net_minor, l.currency)}</TableCell>
                        <TableCell className="text-right">{bpsToPct(l.rate_bps)}</TableCell>
                        <TableCell className="text-right">{fmtMoney(l.commission_minor, l.currency)}</TableCell>
                        <TableCell className="max-w-[240px] truncate">{l.memo ?? ""}</TableCell>
                    </TableRow>
                ))}
            </TableBody>
        </Table>
    );
}

export const StatusBadge = ({ status }: { status: Statement["status"] }) => (
    <Badge variant={status === "paid" ? "default" : "secondary"}>{status}</Badge>
);

/** Rates + tier + paid info shared by the partner and super admin statement pages. */
export function StatementSummary({ s }: { s: Statement }) {
    return (
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <div>
                <dt className="text-muted-foreground">Tier</dt>
                <dd className="font-medium">{s.tier_name}{s.override_applied ? " (override)" : ""}</dd>
            </div>
            <div>
                <dt className="text-muted-foreground">Package / top-up rate</dt>
                <dd className="font-medium">{bpsToPct(s.package_rate_bps)} / {bpsToPct(s.topup_rate_bps)}</dd>
            </div>
            <div>
                <dt className="text-muted-foreground">Month revenue</dt>
                <dd className="font-medium">{fmtMoney(s.revenue_gbp_minor, "GBP")}</dd>
            </div>
            <div>
                <dt className="text-muted-foreground">Status</dt>
                <dd><StatusBadge status={s.status} /></dd>
            </div>
            {s.status === "paid" && (
                <div className="col-span-2 sm:col-span-4">
                    <dt className="text-muted-foreground">Paid</dt>
                    <dd className="font-medium">
                        {s.paid_at ? new Date(s.paid_at).toLocaleDateString() : ""} · ref {s.paid_reference}
                        {s.paid_note ? ` · ${s.paid_note}` : ""}
                    </dd>
                </div>
            )}
        </dl>
    );
}
