"use client";

import { AlertTriangle } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { AutoTopupCard } from "@/components/billing/AutoTopupCard";
import {
    AlertDialog,
    AlertDialogAction,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogFooter,
    AlertDialogHeader,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import {
    billingApi,
    type BillingState,
    type BillingSubscription,
    daysUntil,
    formatMins,
    formatMoney,
} from "@/lib/billingApi";
import { formatDate } from "@/lib/plansFormat";

const STATUS_LABEL: Record<string, string> = {
    trialing: "Free trial",
    active: "Active",
    past_due: "Payment overdue",
    read_only: "Read-only",
};

export function OverviewTab({
    state,
    refresh,
    onGoToPlans,
}: {
    state: BillingState;
    refresh: () => Promise<unknown>;
    onGoToPlans: () => void;
}) {
    // India (Razorpay) orgs only buy packs: no subscription UI.
    const showSubscription = state.provider !== "razorpay";
    const [sub, setSub] = useState<BillingSubscription | null>(null);
    const [subLoaded, setSubLoaded] = useState(false);
    const [busy, setBusy] = useState(false);
    const [confirmCancel, setConfirmCancel] = useState(false);

    useEffect(() => {
        if (!showSubscription) return;
        let cancelled = false;
        billingApi
            .subscription()
            .then((s) => !cancelled && setSub(s))
            .catch(() => undefined)
            .finally(() => !cancelled && setSubLoaded(true));
        return () => {
            cancelled = true;
        };
    }, [showSubscription, state.subscription?.status, state.subscription?.cancel_at_period_end]);

    const changeRenewal = async (resume: boolean) => {
        setBusy(true);
        try {
            setSub(resume ? await billingApi.resumeSubscription() : await billingApi.cancelSubscription());
            await refresh();
            toast.success(resume ? "Auto-renew is back on" : "Your plan will end at the end of the period");
        } catch (e) {
            // Includes 409 not_supported / already_ended: show the server's wording.
            toast.error(e instanceof Error ? e.message : "Could not update the subscription");
        } finally {
            setBusy(false);
            setConfirmCancel(false);
        }
    };

    const live = sub && sub.status !== "canceled";

    return (
        <div className="space-y-4">
            {state.action_url && (
                <Card className="border-amber-400">
                    <CardContent className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:justify-between">
                        <div className="flex items-start gap-3">
                            <AlertTriangle className="mt-0.5 h-5 w-5 text-amber-600" />
                            <div>
                                <p className="font-medium">A payment needs your attention</p>
                                <p className="text-sm text-muted-foreground">
                                    Your bank asked for extra confirmation. Complete the payment to keep your plan running.
                                </p>
                            </div>
                        </div>
                        <Button asChild>
                            <a href={state.action_url}>Complete payment</a>
                        </Button>
                    </CardContent>
                </Card>
            )}

            <div className="grid gap-4 md:grid-cols-2">
                <Card>
                    <CardHeader>
                        <CardDescription>Minutes available</CardDescription>
                        <CardTitle className="text-3xl" data-testid="minutes-available">
                            {formatMins(state.minutes.available)}
                        </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-1 text-sm text-muted-foreground">
                        {state.minutes.reserved > 0 && <p>{formatMins(state.minutes.reserved)} minutes held by calls in progress</p>}
                        {state.minutes.next_expiry && <p>Next expiry: {formatDate(state.minutes.next_expiry)}</p>}
                        <Button size="sm" className="mt-2" onClick={onGoToPlans}>
                            {state.status === "trialing" ? "Upgrade" : "Buy minutes"}
                        </Button>
                    </CardContent>
                </Card>

                <Card>
                    <CardHeader>
                        <CardDescription>Status</CardDescription>
                        <CardTitle className="flex items-center gap-2 text-xl">
                            <Badge variant={state.status === "read_only" || state.status === "past_due" ? "destructive" : "secondary"}>
                                {STATUS_LABEL[state.status] ?? state.status}
                            </Badge>
                        </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-1 text-sm text-muted-foreground">
                        {state.trial?.active && (
                            <p data-testid="trial-card">
                                {daysUntil(state.trial.ends_at)} days and {formatMins(state.trial.minutes_left)} of{" "}
                                {formatMins(state.trial.minutes_total)} trial minutes left
                            </p>
                        )}
                        {!state.trial && state.trial_denied_reason && <p>A free trial is not available for this account.</p>}
                        {state.status === "read_only" && (
                            <p>You can view your agents, calls and recordings. Choose a plan to create, edit and call.</p>
                        )}
                        <p>
                            Billing region: {state.country ?? "not set"} ({state.currency})
                        </p>
                        {state.default_payment_method && (
                            <p>
                                Default payment method: {state.default_payment_method.brand ?? state.default_payment_method.type}
                                {state.default_payment_method.last4 ? ` ending ${state.default_payment_method.last4}` : ""}
                            </p>
                        )}
                    </CardContent>
                </Card>
            </div>

            {showSubscription && subLoaded && (
                <Card data-testid="subscription-card">
                    <CardHeader>
                        <CardTitle>Subscription</CardTitle>
                        <CardDescription>
                            {live ? "Your plan renews automatically." : "You do not have an active subscription."}
                        </CardDescription>
                    </CardHeader>
                    <CardContent>
                        {live && sub ? (
                            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                                <div className="space-y-1 text-sm">
                                    <p className="font-medium">
                                        {sub.plan.name ?? "Plan"}
                                        {sub.price ? ` · ${formatMoney(sub.price.amount_minor, sub.price.currency)}` : ""}
                                    </p>
                                    <p className="text-muted-foreground">
                                        {sub.cancel_at_period_end
                                            ? `Ends on ${formatDate(sub.current_period_end)}`
                                            : `Renews on ${formatDate(sub.current_period_end)}`}
                                    </p>
                                </div>
                                <label className="flex items-center gap-2 text-sm">
                                    Auto-renew
                                    <Switch
                                        aria-label="Auto-renew"
                                        checked={!sub.cancel_at_period_end}
                                        disabled={busy}
                                        onCheckedChange={(on) => (on ? void changeRenewal(true) : setConfirmCancel(true))}
                                    />
                                </label>
                            </div>
                        ) : (
                            <Button variant="outline" onClick={onGoToPlans}>
                                See subscription plans
                            </Button>
                        )}
                    </CardContent>
                </Card>
            )}

            <AutoTopupCard state={state} refresh={refresh} />

            <AlertDialog open={confirmCancel} onOpenChange={setConfirmCancel}>
                <AlertDialogContent>
                    <AlertDialogHeader>
                        <AlertDialogTitle>Turn off auto-renew?</AlertDialogTitle>
                        <AlertDialogDescription>
                            Your plan stays active until {formatDate(sub?.current_period_end)} and will not renew after that.
                            You can turn it back on before then.
                        </AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                        <AlertDialogCancel disabled={busy}>Keep auto-renew</AlertDialogCancel>
                        <AlertDialogAction disabled={busy} onClick={(e) => { e.preventDefault(); void changeRenewal(false); }}>
                            Turn off
                        </AlertDialogAction>
                    </AlertDialogFooter>
                </AlertDialogContent>
            </AlertDialog>
        </div>
    );
}
