"use client";

import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import {
    billingApi,
    BillingError,
    type BillingPlan,
    type BillingPlans,
    type BillingState,
    formatMins,
    formatMoney,
} from "@/lib/billingApi";

const INTERVAL: Record<string, string> = { month: "month", year: "year", week: "week", day: "day" };

export function PlansTab({ state, refresh }: { state: BillingState; refresh: () => Promise<unknown> }) {
    const [catalog, setCatalog] = useState<BillingPlans | null>(null);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [buying, setBuying] = useState<number | null>(null);
    const [pending, setPending] = useState<BillingPlan | null>(null); // plan waiting on the country step
    const [countryError, setCountryError] = useState<string | null>(null);
    const [savingCountry, setSavingCountry] = useState(false);

    const loadPlans = useCallback(async () => {
        try {
            setCatalog(await billingApi.plans());
            setLoadError(null);
        } catch (e) {
            setLoadError(e instanceof Error ? e.message : "Could not load the plans");
        }
    }, []);

    useEffect(() => {
        void loadPlans();
    }, [loadPlans]);

    const startCheckout = async (plan: BillingPlan) => {
        setBuying(plan.plan_price_id);
        try {
            const { checkout_url } = await billingApi.checkout(plan.plan_price_id);
            window.location.href = checkout_url;
        } catch (e) {
            setBuying(null);
            if (e instanceof BillingError && e.code === "billing_country_required") {
                setPending(plan);
                return;
            }
            // Includes 409 not_supported, subscription_exists, currency_mismatch, 503 and 429.
            toast.error(e instanceof Error ? e.message : "Could not start the payment");
        }
    };

    const onBuy = (plan: BillingPlan) => {
        // Binding happens at the first purchase: confirm the billing country first.
        if (!state.country_locked) {
            setCountryError(null);
            setPending(plan);
            return;
        }
        void startCheckout(plan);
    };

    const confirmCountry = async () => {
        if (!pending || !detected) return;
        setSavingCountry(true);
        setCountryError(null);
        try {
            await billingApi.putProfile({ country: detected });
            await refresh();
            const next = await billingApi.plans();
            setCatalog(next);
            // The currency may have changed with the country: buy the same plan at the new price.
            const same = next.plans.find((p) => p.plan_id === pending.plan_id);
            setPending(null);
            if (same) await startCheckout(same);
            else toast.info("Your billing country is saved. Pick a plan from the list.");
        } catch (e) {
            setCountryError(e instanceof Error ? e.message : "Could not save the billing country");
        } finally {
            setSavingCountry(false);
        }
    };

    const detected = catalog?.detected_country ?? null;

    if (loadError) return <p className="text-sm text-destructive">{loadError}</p>;
    if (!catalog) return <Skeleton className="h-64 rounded-lg" />;

    const subs = catalog.plans.filter((p) => p.kind === "subscription");
    const packs = catalog.plans.filter((p) => p.kind !== "subscription");
    const hasSub = Boolean(state.subscription);

    const grid = (plans: BillingPlan[]) => (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {plans.map((p) => {
                const isSub = p.kind === "subscription";
                const perMinute = p.minutes > 0 ? formatMoney(Math.round(p.price.amount_minor / p.minutes), p.price.currency) : null;
                return (
                    <Card key={p.plan_price_id} data-testid="plan-card">
                        <CardHeader>
                            <CardTitle>{p.name}</CardTitle>
                            {p.description && <CardDescription>{p.description}</CardDescription>}
                        </CardHeader>
                        <CardContent className="space-y-3">
                            <p className="text-2xl font-semibold">
                                {formatMoney(p.price.amount_minor, p.price.currency)}
                                {isSub && p.interval && (
                                    <span className="text-sm font-normal text-muted-foreground"> / {INTERVAL[p.interval] ?? p.interval}</span>
                                )}
                            </p>
                            <p className="text-sm text-muted-foreground">
                                {formatMins(p.minutes)} minutes{isSub ? " each period" : ""}
                                {!isSub && p.validity_days ? `, valid ${p.validity_days} days` : ""}
                                {perMinute ? ` · about ${perMinute} per minute` : ""}
                            </p>
                            <Button
                                className="w-full"
                                disabled={buying !== null || (isSub && hasSub)}
                                onClick={() => onBuy(p)}
                            >
                                {buying === p.plan_price_id && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                                {isSub ? (hasSub ? "Already subscribed" : "Subscribe") : "Buy pack"}
                            </Button>
                        </CardContent>
                    </Card>
                );
            })}
        </div>
    );

    return (
        <div className="space-y-6">
            <p className="text-sm text-muted-foreground">
                Prices are shown in {catalog.currency}
                {catalog.country ? ` for ${catalog.country}` : ""}.
            </p>
            {catalog.plans.length === 0 && (
                <p className="text-sm text-muted-foreground">No plans are available for your region yet.</p>
            )}
            {subs.length > 0 && state.provider !== "razorpay" && (
                <section className="space-y-3">
                    <h2 className="text-lg font-semibold">Subscriptions</h2>
                    {grid(subs)}
                </section>
            )}
            {packs.length > 0 && (
                <section className="space-y-3">
                    <h2 className="text-lg font-semibold">Minute packs</h2>
                    {grid(packs)}
                </section>
            )}

            <Dialog open={pending !== null} onOpenChange={(open) => !open && !savingCountry && setPending(null)}>
                <DialogContent className="max-w-md">
                    <DialogHeader>
                        <DialogTitle>Your billing country</DialogTitle>
                        <DialogDescription>
                            Your billing country is set from your location, which decides your currency and payment provider (India pays in INR, everyone else in USD or local currency). It is locked after your first payment. All payments are non-refundable.
                        </DialogDescription>
                    </DialogHeader>
                    {detected ? (
                        <p className="text-sm">
                            Detected country: <strong>{detected}</strong>
                        </p>
                    ) : (
                        <p className="text-sm text-destructive">
                            We could not verify your location, so billing cannot be set up yet. Turn off any VPN or proxy and try again.
                        </p>
                    )}
                    {countryError && <p className="text-sm text-destructive">{countryError}</p>}
                    <DialogFooter>
                        <Button variant="outline" disabled={savingCountry} onClick={() => setPending(null)}>
                            Cancel
                        </Button>
                        <Button disabled={savingCountry || !detected} onClick={confirmCountry}>
                            {savingCountry ? "Saving..." : "Confirm and continue"}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}
