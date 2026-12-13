"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
    billingApi,
    BillingError,
    type BillingPlan,
    type BillingState,
    formatMins,
    formatMoney,
    isMissingEndpoint,
} from "@/lib/billingApi";

/**
 * Auto top-up settings (design 7). `PUT /billing/auto-topup` is slice 12; until it
 * exists the first save answers 404/405 and the card hides itself.
 */
export function AutoTopupCard({ state, refresh }: { state: BillingState; refresh: () => Promise<unknown> }) {
    const a = state.auto_topup;
    const [enabled, setEnabled] = useState(a.enabled);
    const [threshold, setThreshold] = useState(a.threshold_minutes?.toString() ?? "");
    const [priceId, setPriceId] = useState(a.plan_price_id?.toString() ?? "");
    const [cap, setCap] = useState(a.monthly_cap?.toString() ?? "");
    const [packs, setPacks] = useState<BillingPlan[]>([]);
    const [saving, setSaving] = useState(false);
    const [unavailable, setUnavailable] = useState(false);

    const blockedReason = !a.supported
        ? "Auto top-up is not available in your region."
        : !state.default_payment_method
            ? "Save a payment method first to turn on auto top-up."
            : null;

    useEffect(() => {
        if (blockedReason) return;
        let cancelled = false;
        billingApi
            .plans()
            .then((p) => !cancelled && setPacks(p.plans.filter((x) => x.kind === "pack")))
            .catch(() => undefined);
        return () => {
            cancelled = true;
        };
    }, [blockedReason]);

    if (unavailable) return null;

    const save = async () => {
        const minutes = Number(threshold);
        const pack = Number(priceId);
        const cap_ = cap.trim() ? Number(cap) : null;
        if (enabled && (!Number.isFinite(minutes) || minutes <= 0 || !pack)) {
            toast.error("Choose a minutes threshold and a pack to buy.");
            return;
        }
        if (cap_ != null && (!Number.isInteger(cap_) || cap_ < 1)) {
            toast.error("The monthly cap must be a whole number of at least 1.");
            return;
        }
        setSaving(true);
        try {
            await billingApi.putAutoTopup({
                enabled,
                threshold_minutes: enabled ? minutes : (a.threshold_minutes ?? null),
                plan_price_id: enabled ? pack : (a.plan_price_id ?? null),
                monthly_cap: cap_,
            });
            await refresh();
            toast.success("Auto top-up saved");
        } catch (e) {
            if (isMissingEndpoint(e)) {
                setUnavailable(true);
                return;
            }
            toast.error(e instanceof BillingError ? e.message : "Could not save auto top-up");
        } finally {
            setSaving(false);
        }
    };

    return (
        <Card data-testid="auto-topup-card">
            <CardHeader>
                <CardTitle>Auto top-up</CardTitle>
                <CardDescription>
                    {blockedReason ?? "Buy a pack automatically when your minutes run low, so calls never stop."}
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
                <label className="flex items-center gap-2 text-sm">
                    <Switch aria-label="Auto top-up" checked={enabled} disabled={Boolean(blockedReason)} onCheckedChange={setEnabled} />
                    Turn on auto top-up
                </label>
                <div className="grid gap-4 md:grid-cols-3">
                    <div className="space-y-1.5">
                        <Label htmlFor="topup-threshold">When minutes drop below</Label>
                        <Input
                            id="topup-threshold"
                            type="number"
                            min={1}
                            value={threshold}
                            disabled={Boolean(blockedReason) || !enabled}
                            onChange={(e) => setThreshold(e.target.value)}
                        />
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="topup-pack">Buy this pack</Label>
                        <select
                            id="topup-pack"
                            className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm disabled:opacity-50"
                            value={priceId}
                            disabled={Boolean(blockedReason) || !enabled}
                            onChange={(e) => setPriceId(e.target.value)}
                        >
                            <option value="">Select a pack</option>
                            {packs.map((p) => (
                                <option key={p.plan_price_id} value={p.plan_price_id}>
                                    {p.name} - {formatMins(p.minutes)} min, {formatMoney(p.price.amount_minor, p.price.currency)}
                                </option>
                            ))}
                        </select>
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="topup-cap">Monthly cap (top-ups per month)</Label>
                        <Input
                            id="topup-cap"
                            type="number"
                            min={1}
                            placeholder="No cap"
                            value={cap}
                            disabled={Boolean(blockedReason) || !enabled}
                            onChange={(e) => setCap(e.target.value)}
                        />
                    </div>
                </div>
                <Button onClick={save} disabled={saving || Boolean(blockedReason)}>
                    {saving ? "Saving..." : "Save"}
                </Button>
            </CardContent>
        </Card>
    );
}
