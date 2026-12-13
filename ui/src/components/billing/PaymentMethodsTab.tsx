"use client";

import { CreditCard } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { billingApi,type BillingPaymentMethod, type BillingState } from "@/lib/billingApi";

const label = (m: BillingPaymentMethod) =>
    `${(m.brand ?? m.type).replace(/^\w/, (c) => c.toUpperCase())}${m.last4 ? ` ending ${m.last4}` : ""}`;

export function PaymentMethodsTab({ state, refresh }: { state: BillingState; refresh: () => Promise<unknown> }) {
    const [methods, setMethods] = useState<BillingPaymentMethod[] | null>(null);
    const [busy, setBusy] = useState<number | "add" | null>(null);
    const [error, setError] = useState<string | null>(null);
    const loaded = useRef(false);
    // Razorpay saves a mandate during a subscription checkout; there is no separate setup page.
    const canAdd = state.provider !== "razorpay";

    const load = useCallback(async () => {
        try {
            setMethods(await billingApi.methods());
            setError(null);
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not load payment methods");
        }
    }, []);

    useEffect(() => {
        if (loaded.current) return;
        loaded.current = true;
        void load();
    }, [load]);

    const act = async (id: number | "add", fn: () => Promise<void>, fallback: string) => {
        setBusy(id);
        try {
            await fn();
        } catch (e) {
            // 409 not_supported and method_in_use arrive here with the server's message.
            toast.error(e instanceof Error ? e.message : fallback);
        } finally {
            setBusy(null);
        }
    };

    const add = () =>
        act("add", async () => {
            const { checkout_url } = await billingApi.setupMethod();
            window.location.href = checkout_url;
        }, "Could not open the payment method page");

    const makeDefault = (id: number) =>
        act(id, async () => {
            setMethods(await billingApi.setDefaultMethod(id));
            await refresh();
        }, "Could not change the default payment method");

    const remove = (id: number) =>
        act(id, async () => {
            await billingApi.removeMethod(id);
            await load();
            await refresh();
        }, "Could not remove the payment method");

    if (error) return <p className="text-sm text-destructive">{error}</p>;
    if (!methods) return <Skeleton className="h-40 rounded-lg" />;

    return (
        <Card>
            <CardHeader className="flex flex-row items-start justify-between gap-4">
                <div>
                    <CardTitle>Payment methods</CardTitle>
                    <CardDescription>
                        {canAdd
                            ? "Saved methods are used for renewals and auto top-up."
                            : "Your payment mandate is saved when you subscribe. To change it, subscribe again with the new method."}
                    </CardDescription>
                </div>
                {canAdd && (
                    <Button onClick={add} disabled={busy !== null}>
                        <CreditCard className="mr-2 h-4 w-4" />
                        Add or change
                    </Button>
                )}
            </CardHeader>
            <CardContent>
                {methods.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No payment method saved yet.</p>
                ) : (
                    <ul className="divide-y">
                        {methods.map((m) => (
                            <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 py-3" data-testid="payment-method">
                                <div className="flex items-center gap-2 text-sm">
                                    <span className="font-medium">{label(m)}</span>
                                    {m.exp_month && m.exp_year && (
                                        <span className="text-muted-foreground">
                                            expires {String(m.exp_month).padStart(2, "0")}/{m.exp_year}
                                        </span>
                                    )}
                                    {m.is_default && <Badge variant="secondary">Default</Badge>}
                                </div>
                                <div className="flex gap-2">
                                    {!m.is_default && (
                                        <Button variant="outline" size="sm" disabled={busy !== null} onClick={() => makeDefault(m.id)}>
                                            Make default
                                        </Button>
                                    )}
                                    <Button variant="outline" size="sm" disabled={busy !== null} onClick={() => remove(m.id)}>
                                        Remove
                                    </Button>
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </CardContent>
        </Card>
    );
}
