"use client";

import { CheckCircle2, Clock, Loader2, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { billingApi, type BillingOrder, formatMins } from "@/lib/billingApi";

export const POLL_EVERY_MS = 2000;
export const POLL_FOR_MS = 30000;

/** Statuses after which the order will not change by itself. */
const FINAL = ["succeeded", "failed", "expired", "refunded", "needs_review"];

type View =
    | { kind: "polling" }
    | { kind: "done"; order: BillingOrder }
    | { kind: "timeout" }
    | { kind: "cancelled" }
    | { kind: "error"; message: string };

/**
 * Where the gateway sends people back to (`/billing?checkout=success&order_id=...`).
 * Polls `GET /billing/orders/{id}` every 2 s for 30 s, then says minutes will appear shortly.
 */
export function OrderReturn({
    orderId,
    cancelled,
    onFinished,
    onDismiss,
}: {
    orderId: string;
    cancelled: boolean;
    onFinished: () => void;
    onDismiss: () => void;
}) {
    const [view, setView] = useState<View>(cancelled ? { kind: "cancelled" } : { kind: "polling" });
    // Keep the latest callback without restarting the poll when the parent re-renders.
    const finished = useRef(onFinished);
    finished.current = onFinished;

    useEffect(() => {
        if (cancelled) return;
        let stopped = false;
        const startedAt = Date.now();
        let timer: ReturnType<typeof setTimeout>;

        const tick = async () => {
            try {
                const order = await billingApi.order(orderId);
                if (stopped) return;
                if (FINAL.includes(order.status)) {
                    setView({ kind: "done", order });
                    finished.current();
                    return;
                }
            } catch (e) {
                if (stopped) return;
                setView({ kind: "error", message: e instanceof Error ? e.message : "Could not check the payment" });
                return;
            }
            if (Date.now() - startedAt >= POLL_FOR_MS) {
                setView({ kind: "timeout" });
                finished.current();
                return;
            }
            timer = setTimeout(tick, POLL_EVERY_MS);
        };
        void tick();
        return () => {
            stopped = true;
            clearTimeout(timer);
        };
    }, [orderId, cancelled]);

    return (
        <Card data-testid="order-return">
            <CardContent className="flex flex-col gap-3 py-5 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-3">
                    <Icon view={view} />
                    <div>
                        <p className="font-medium">{title(view)}</p>
                        <p className="text-sm text-muted-foreground">{detail(view)}</p>
                    </div>
                </div>
                {view.kind !== "polling" && (
                    <Button variant="outline" size="sm" onClick={onDismiss}>
                        Dismiss
                    </Button>
                )}
            </CardContent>
        </Card>
    );
}

function Icon({ view }: { view: View }) {
    if (view.kind === "polling") return <Loader2 className="mt-0.5 h-5 w-5 animate-spin text-muted-foreground" />;
    if (view.kind === "timeout") return <Clock className="mt-0.5 h-5 w-5 text-amber-600" />;
    if (view.kind === "done" && view.order.status === "succeeded") return <CheckCircle2 className="mt-0.5 h-5 w-5 text-emerald-600" />;
    return <XCircle className="mt-0.5 h-5 w-5 text-red-600" />;
}

function title(view: View) {
    switch (view.kind) {
        case "polling":
            return "Confirming your payment...";
        case "timeout":
            return "Payment received";
        case "cancelled":
            return "Checkout cancelled";
        case "error":
            return "We could not check your payment";
        case "done":
            return view.order.status === "succeeded"
                ? view.order.kind === "setup"
                    ? "Payment method saved"
                    : "Payment successful"
                : view.order.status === "needs_review"
                    ? "Payment under review"
                    : "Payment did not go through";
    }
}

function detail(view: View) {
    switch (view.kind) {
        case "polling":
            return "This usually takes a few seconds.";
        case "timeout":
            return "Your minutes will appear shortly. You can leave this page.";
        case "cancelled":
            return "You were not charged.";
        case "error":
            return view.message;
        case "done":
            if (view.order.status === "succeeded") {
                return view.order.minutes_granted > 0
                    ? `${formatMins(view.order.minutes_granted)} minutes were added to your account.`
                    : "Your account has been updated.";
            }
            return view.order.status === "needs_review"
                ? "We are checking this payment and will update your account soon."
                : "You were not charged. Please try again or use another payment method.";
    }
}
