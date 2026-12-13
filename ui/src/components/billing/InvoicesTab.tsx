"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { billingApi, type BillingInvoice, formatMoney } from "@/lib/billingApi";
import { formatDate } from "@/lib/plansFormat";

/** Rendered only when `GET /billing/invoices` exists (slice 12); the page probes it. */
export function InvoicesTab({ invoices }: { invoices: BillingInvoice[] }) {
    const [busy, setBusy] = useState<string | null>(null);

    const download = async (inv: BillingInvoice) => {
        setBusy(inv.payment_id);
        try {
            await billingApi.downloadInvoice(inv.payment_id, inv.invoice_number);
        } catch (e) {
            toast.error(e instanceof Error ? e.message : "Could not download the invoice");
        } finally {
            setBusy(null);
        }
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>Invoices</CardTitle>
                <CardDescription>Receipts for your payments.</CardDescription>
            </CardHeader>
            <CardContent>
                {invoices.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No invoices yet.</p>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>Date</TableHead>
                                <TableHead>Description</TableHead>
                                <TableHead>Invoice</TableHead>
                                <TableHead className="text-right">Amount</TableHead>
                                <TableHead />
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {invoices.map((inv) => (
                                <TableRow key={inv.payment_id}>
                                    <TableCell>{formatDate(inv.paid_at)}</TableCell>
                                    <TableCell>{inv.description ?? "-"}</TableCell>
                                    <TableCell>{inv.invoice_number ?? "-"}</TableCell>
                                    <TableCell className="text-right">
                                        {formatMoney(inv.amount_minor, inv.currency)}
                                        {inv.tax_minor > 0 && (
                                            <span className="block text-xs text-muted-foreground">
                                                incl. {formatMoney(inv.tax_minor, inv.currency)} tax
                                            </span>
                                        )}
                                    </TableCell>
                                    <TableCell className="text-right">
                                        {inv.invoice_url ? (
                                            <Button asChild variant="outline" size="sm">
                                                <a href={inv.invoice_url} target="_blank" rel="noreferrer">
                                                    View
                                                </a>
                                            </Button>
                                        ) : (
                                            <Button variant="outline" size="sm" disabled={busy === inv.payment_id} onClick={() => download(inv)}>
                                                PDF
                                            </Button>
                                        )}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
            </CardContent>
        </Card>
    );
}
