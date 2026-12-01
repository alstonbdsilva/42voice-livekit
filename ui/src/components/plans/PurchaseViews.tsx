"use client";

import { AlertTriangle, CheckCircle2, Download, ExternalLink, Loader2, ReceiptText } from "lucide-react";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import type { Purchase } from "@/lib/plansApi";
import { formatDate, formatDateTime, formatMinutes, usd } from "@/lib/plansFormat";

export type PurchaseState = "active" | "expired" | "used up";

export function purchaseState(p: Pick<Purchase, "minutes_remaining" | "expires_at">): PurchaseState {
    if (p.expires_at && new Date(p.expires_at) < new Date()) return "expired";
    return p.minutes_remaining > 0 ? "active" : "used up";
}

export function StateBadge({ purchase }: { purchase: Purchase }) {
    const state = purchaseState(purchase);
    if (state === "active") {
        return <Badge className="bg-emerald-600 text-white hover:bg-emerald-600">Active</Badge>;
    }
    return <Badge variant="secondary">{state === "expired" ? "Expired" : "Used up"}</Badge>;
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
    return (
        <div className="min-w-0">
            <div className="text-xs uppercase tracking-wide text-muted-foreground">{label}</div>
            <div className="truncate font-medium">{value ?? "-"}</div>
        </div>
    );
}

/** Shown right after the buyer comes back from Stripe. */
export function PaymentSuccess({
    purchase,
    minutesLeft,
    downloading,
    onDownload,
    onView,
    onClose,
}: {
    purchase: Purchase;
    minutesLeft: number;
    downloading: boolean;
    onDownload: () => void;
    onView: () => void;
    onClose: () => void;
}) {
    return (
        <section
            aria-label="Payment successful"
            className="animate-in fade-in zoom-in-95 overflow-hidden rounded-xl border border-emerald-500/40 bg-gradient-to-b from-emerald-500/15 to-emerald-500/5 duration-500"
        >
            <div className="flex flex-col items-center gap-2 px-6 pt-8 pb-6 text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-full bg-emerald-500 text-white shadow-lg shadow-emerald-500/30">
                    <CheckCircle2 className="h-9 w-9" />
                </div>
                <h2 className="text-2xl font-bold text-emerald-700 dark:text-emerald-300">Payment successful</h2>
                <p className="text-sm text-muted-foreground">
                    Thank you! Your minutes have been added and are ready to use.
                </p>
                <div className="mt-2 text-4xl font-bold tabular-nums">{usd(purchase.amount_paid_usd)}</div>
                <div className="text-xs uppercase tracking-wide text-muted-foreground">paid</div>
            </div>

            <div className="grid gap-4 border-t border-emerald-500/20 bg-background/60 px-6 py-5 sm:grid-cols-2 lg:grid-cols-3">
                <Fact label="Plan" value={purchase.plan_name} />
                <Fact label="Minutes added" value={formatMinutes(purchase.minutes)} />
                <Fact label="Minutes available now" value={formatMinutes(minutesLeft)} />
                <Fact label="Valid until" value={formatDate(purchase.expires_at)} />
                <Fact label="Invoice number" value={purchase.invoice_number} />
                <Fact label="Payment method" value={purchase.payment_method ?? "Card (Stripe)"} />
            </div>

            <div className="flex flex-wrap items-center justify-center gap-2 border-t border-emerald-500/20 px-6 py-4">
                <Button className="bg-emerald-600 text-white hover:bg-emerald-700" onClick={onDownload} disabled={downloading}>
                    {downloading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Download className="mr-2 h-4 w-4" />}
                    Download invoice
                </Button>
                <Button variant="outline" onClick={onView}>
                    <ReceiptText className="mr-2 h-4 w-4" />
                    View details
                </Button>
                <Button variant="ghost" onClick={onClose}>
                    Done
                </Button>
            </div>
        </section>
    );
}

export function ConfirmingPayment() {
    return (
        <section
            aria-label="Confirming your payment"
            className="flex items-center gap-3 rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-5"
        >
            <Loader2 className="h-5 w-5 animate-spin text-emerald-600" />
            <div>
                <div className="font-medium">Confirming your payment...</div>
                <div className="text-sm text-muted-foreground">This only takes a moment. Please do not close this page.</div>
            </div>
        </section>
    );
}

export function PaymentNotConfirmed({ onRetry }: { onRetry: () => void }) {
    return (
        <section
            aria-label="Payment not confirmed yet"
            className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-5"
        >
            <AlertTriangle className="h-5 w-5 text-amber-600" />
            <div className="flex-1">
                <div className="font-medium">We could not confirm your payment yet</div>
                <div className="text-sm text-muted-foreground">
                    If you were charged, your minutes will appear shortly. You can check again now.
                </div>
            </div>
            <Button variant="outline" onClick={onRetry}>
                Check again
            </Button>
        </section>
    );
}

export function PurchaseDetailsDialog({
    purchase,
    downloading,
    onDownload,
    onClose,
}: {
    purchase: Purchase;
    downloading: boolean;
    onDownload: () => void;
    onClose: () => void;
}) {
    const used = Math.max(0, purchase.minutes - purchase.minutes_remaining);
    const percentUsed = purchase.minutes > 0 ? Math.min(100, Math.round((used / purchase.minutes) * 100)) : 0;
    const rows: [string, ReactNode][] = [
        ["Invoice number", purchase.invoice_number],
        ["Plan", purchase.plan_name],
        ["Amount paid", usd(purchase.amount_paid_usd)],
        ["Paid on", formatDateTime(purchase.paid_at)],
        ["Payment method", purchase.payment_method ?? "Card (Stripe)"],
        ["Payment reference", <span key="ref" className="break-all font-mono text-xs">{purchase.payment_reference ?? "-"}</span>],
        ["Billed to", [purchase.customer_name, purchase.customer_email].filter(Boolean).join(" - ") || "-"],
        ["Billing address", <span key="address" className="whitespace-pre-line">{purchase.customer_address || "-"}</span>],
        ["Valid for", `${purchase.validity_days} days`],
        ["Valid until", formatDate(purchase.expires_at)],
    ];

    return (
        <Dialog open onOpenChange={(open) => !open && onClose()}>
            <DialogContent className="max-w-lg">
                <DialogHeader>
                    <DialogTitle className="flex items-center gap-2">
                        Purchase details <StateBadge purchase={purchase} />
                    </DialogTitle>
                    <DialogDescription>{purchase.plan_name}</DialogDescription>
                </DialogHeader>

                <div className="rounded-lg border bg-muted/30 p-4">
                    <div className="mb-2 flex items-baseline justify-between text-sm">
                        <span className="text-muted-foreground">Minutes used</span>
                        <span className="font-medium tabular-nums">
                            {formatMinutes(used)} of {formatMinutes(purchase.minutes)} ({formatMinutes(purchase.minutes_remaining)} left)
                        </span>
                    </div>
                    <Progress value={percentUsed} />
                </div>

                <dl className="divide-y text-sm">
                    {rows.map(([label, value]) => (
                        <div key={label} className="flex items-start justify-between gap-4 py-2">
                            <dt className="text-muted-foreground">{label}</dt>
                            <dd className="text-right font-medium">{value ?? "-"}</dd>
                        </div>
                    ))}
                </dl>

                <DialogFooter className="gap-2 sm:justify-between">
                    {purchase.receipt_url ? (
                        <Button variant="ghost" asChild>
                            <a href={purchase.receipt_url} target="_blank" rel="noreferrer">
                                <ExternalLink className="mr-2 h-4 w-4" />
                                Stripe receipt
                            </a>
                        </Button>
                    ) : (
                        <span />
                    )}
                    <Button className="bg-emerald-600 text-white hover:bg-emerald-700" onClick={onDownload} disabled={downloading}>
                        {downloading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Download className="mr-2 h-4 w-4" />}
                        Download invoice
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
