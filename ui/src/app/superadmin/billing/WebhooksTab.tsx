"use client";

import { Loader2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import {
    clearReviewApiV1BillingAdminPaymentsPaymentIdClearReviewPost,
    paymentsNeedingAttentionApiV1BillingAdminPaymentsGet,
    retryWebhookEventApiV1BillingAdminWebhookEventsEventIdRetryPost,
    webhookEventsApiV1BillingAdminWebhookEventsGet,
} from "@/client/sdk.gen";
import type { BillingAdminPaymentRow, BillingAdminWebhookEvent } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { ConfirmDialog, errText, fmtDate, toMajor, unwrap, useBillingAdmin } from "./shared";

const STATUSES = ["failed", "needs_review"] as const;

export function WebhooksTab() {
    const { ready, headers } = useBillingAdmin();
    const hasFetched = useRef(false);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [events, setEvents] = useState<BillingAdminWebhookEvent[]>([]);
    const [payments, setPayments] = useState<BillingAdminPaymentRow[]>([]);
    const [busyId, setBusyId] = useState<number | null>(null);
    const [clearing, setClearing] = useState<{ id: string; status: "succeeded" | "failed" } | null>(null);

    const load = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const h = await headers();
            const ev = unwrap(await webhookEventsApiV1BillingAdminWebhookEventsGet({ query: { status: "failed" }, headers: h }), "Failed to load events");
            const pay = await Promise.all(
                STATUSES.map(async (status) =>
                    unwrap(await paymentsNeedingAttentionApiV1BillingAdminPaymentsGet({ query: { status }, headers: h }), "Failed to load payments"),
                ),
            );
            setEvents(ev);
            setPayments(pay.flat());
        } catch (e) {
            setError(errText(e, "Failed to load"));
        } finally {
            setLoading(false);
        }
    }, [headers]);

    useEffect(() => {
        if (!ready || hasFetched.current) return;
        hasFetched.current = true;
        load();
    }, [ready, load]);

    const retry = async (id: number) => {
        setBusyId(id);
        try {
            const { outcome } = unwrap(
                await retryWebhookEventApiV1BillingAdminWebhookEventsEventIdRetryPost({ path: { event_id: id }, headers: await headers() }),
                "Retry failed",
            );
            toast.success(`Retried: ${outcome}`);
            await load();
        } catch (e) {
            toast.error(errText(e, "Retry failed"));
        } finally {
            setBusyId(null);
        }
    };

    const clear = async (reason: string) => {
        if (!clearing) return null;
        try {
            const res = await clearReviewApiV1BillingAdminPaymentsPaymentIdClearReviewPost({
                path: { payment_id: clearing.id },
                body: { status: clearing.status, reason },
                headers: await headers(),
            });
            unwrap(res, "Could not clear");
            toast.success("Cleared");
            load();
            return null;
        } catch (e) {
            return errText(e, "Could not clear");
        }
    };

    if (loading) return <Loader2 className="mx-auto my-12 h-6 w-6 animate-spin text-muted-foreground" />;

    return (
        <div className="space-y-6">
            {error && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">{error}</div>}
            <div className="flex justify-end">
                <Button variant="outline" size="sm" onClick={load}>
                    <RefreshCw className="mr-1.5 h-4 w-4" />Refresh
                </Button>
            </div>

            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Failed webhook events</CardTitle>
                </CardHeader>
                <CardContent>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>Received</TableHead>
                                <TableHead>Provider</TableHead>
                                <TableHead>Type</TableHead>
                                <TableHead>Status</TableHead>
                                <TableHead>Tries</TableHead>
                                <TableHead>Error</TableHead>
                                <TableHead />
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {events.length === 0 && (
                                <TableRow>
                                    <TableCell colSpan={7} className="text-center text-muted-foreground">Nothing needs attention</TableCell>
                                </TableRow>
                            )}
                            {events.map((e) => (
                                <TableRow key={e.id}>
                                    <TableCell>{fmtDate(e.received_at)}</TableCell>
                                    <TableCell>{e.provider}</TableCell>
                                    <TableCell className="font-mono text-xs">{e.type ?? "—"}</TableCell>
                                    <TableCell>{e.status}</TableCell>
                                    <TableCell>{e.attempts}</TableCell>
                                    <TableCell className="max-w-xs truncate" title={e.last_error ?? ""}>{e.last_error ?? ""}</TableCell>
                                    <TableCell className="space-x-1 whitespace-nowrap text-right">
                                        <Button size="sm" variant="outline" disabled={busyId === e.id} onClick={() => retry(e.id)}>
                                            {busyId === e.id && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}Retry
                                        </Button>
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Payments (failed / needs review)</CardTitle>
                </CardHeader>
                <CardContent>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>When</TableHead>
                                <TableHead>Org</TableHead>
                                <TableHead>Provider</TableHead>
                                <TableHead>Kind</TableHead>
                                <TableHead className="text-right">Amount</TableHead>
                                <TableHead>Status</TableHead>
                                <TableHead />
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {payments.length === 0 && (
                                <TableRow>
                                    <TableCell colSpan={7} className="text-center text-muted-foreground">Nothing needs attention</TableCell>
                                </TableRow>
                            )}
                            {payments.map((p) => (
                                <TableRow key={p.id}>
                                    <TableCell>{fmtDate(p.created_at)}</TableCell>
                                    <TableCell>{p.organization_id ?? "—"}</TableCell>
                                    <TableCell>{p.provider}</TableCell>
                                    <TableCell>{p.kind}</TableCell>
                                    <TableCell className="text-right">{toMajor(p.amount_minor)} {p.currency}</TableCell>
                                    <TableCell>{p.status}{p.failure_code ? ` (${p.failure_code})` : ""}</TableCell>
                                    <TableCell className="space-x-1 whitespace-nowrap text-right">
                                        {p.status === "needs_review" && (
                                            <>
                                                <Button size="sm" variant="outline" onClick={() => setClearing({ id: p.id, status: "succeeded" })}>
                                                    Mark succeeded
                                                </Button>
                                                <Button size="sm" variant="ghost" onClick={() => setClearing({ id: p.id, status: "failed" })}>
                                                    Mark failed
                                                </Button>
                                            </>
                                        )}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            <ConfirmDialog
                open={!!clearing}
                onClose={() => setClearing(null)}
                reason
                title={`Mark this payment as ${clearing?.status ?? "reviewed"}?`}
                confirmLabel={clearing?.status === "succeeded" ? "Mark succeeded" : "Mark failed"}
                description={<p>Sets the payment status so it leaves this list. It does not grant minutes or move money. The reason is saved in the audit log.</p>}
                onConfirm={clear}
            />
        </div>
    );
}
