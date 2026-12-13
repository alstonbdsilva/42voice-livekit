"use client";

import { Loader2, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { getSettingsApiV1BillingAdminSettingsGet, putSettingsApiV1BillingAdminSettingsPut } from "@/client/sdk.gen";
import type { BillingAdminFlags, BillingAdminSettings, BillingAdminSettingsBody, BillingAdminTrialSettings } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

import { ConfirmDialog, errText, unwrap, useBillingAdmin } from "./shared";

type FlagKey = keyof BillingAdminFlags;

const FLAGS: { key: FlagKey; label: string; help: string; impact: (on: boolean) => string[] }[] = [
    {
        key: "ledger_reads",
        label: "Ledger reads",
        help: "Call gating, balances and usage run on the new minute ledger instead of the old purchase tables.",
        impact: (on) =>
            on
                ? [
                      "Every call start, campaign dial and run charge starts reserving and settling minutes from the ledger.",
                      "Orgs with a zero ledger balance (no trial, no new purchase) are refused billable actions straight away.",
                      "Run the cutover (Cutover tab) together with turning this on, not before or long after.",
                  ]
                : [
                      "Gating and balances go back to the old purchase tables.",
                      "Minutes granted or spent through the ledger since cutover stop counting for gating.",
                  ],
    },
    {
        key: "read_only_enforced",
        label: "Read-only enforced",
        help: "Orgs whose trial ended and that never paid can view but not create or start anything.",
        impact: (on) =>
            on
                ? [
                      "Customer orgs with an ended trial and no payment get 402 billing_read_only on every create, update and start.",
                      "Existing orgs at cutover have no trial and a zero balance, so they become read-only immediately.",
                      "Make sure the billing banner is live for clients before turning this on.",
                  ]
                : ["All orgs regain write access, including expired-trial orgs that never paid."],
    },
];

const countries = (s: string) =>
    s
        .split(/[\s,]+/)
        .map((c) => c.trim().toUpperCase())
        .filter(Boolean);

export function SettingsTab() {
    const { ready, headers } = useBillingAdmin();
    const hasFetched = useRef(false);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [settings, setSettings] = useState<BillingAdminSettings | null>(null);

    const [trial, setTrial] = useState<BillingAdminTrialSettings | null>(null);
    const [blocked, setBlocked] = useState("");
    const [regions, setRegions] = useState<{ currency: string; countries: string }[]>([]);
    const [fx, setFx] = useState<{ currency: string; rate: string }[]>([]);
    const [saving, setSaving] = useState<"trial" | "regions" | "fx" | null>(null);
    const [flagChange, setFlagChange] = useState<{ key: FlagKey; next: boolean } | null>(null);

    const apply = (s: BillingAdminSettings) => {
        setSettings(s);
        setTrial(s.trial);
        setBlocked(s.trial.blocked_email_domains.join("\n"));
        setRegions(Object.entries(s.regions ?? {}).map(([currency, c]) => ({ currency, countries: c.join(", ") })));
        setFx(Object.entries(s.fx_rates ?? {}).map(([currency, rate]) => ({ currency, rate: String(rate) })));
    };

    const load = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            apply(unwrap(await getSettingsApiV1BillingAdminSettingsGet({ headers: await headers() }), "Failed to load settings"));
        } catch (e) {
            setError(errText(e, "Failed to load settings"));
        } finally {
            setLoading(false);
        }
    }, [headers]);

    useEffect(() => {
        if (!ready || hasFetched.current) return;
        hasFetched.current = true;
        load();
    }, [ready, load]);

    const put = async (body: BillingAdminSettingsBody) => {
        const res = await putSettingsApiV1BillingAdminSettingsPut({ body, headers: await headers() });
        apply(unwrap(res, "Could not save"));
    };

    const saveTrial = async () => {
        if (!trial) return;
        setSaving("trial");
        try {
            await put({
                trial: { ...trial, blocked_email_domains: blocked.split(/[\s,]+/).map((d) => d.trim().toLowerCase()).filter(Boolean) },
            });
            toast.success("Trial settings saved. They apply to the next signup only.");
        } catch (e) {
            toast.error(errText(e, "Could not save"));
        } finally {
            setSaving(null);
        }
    };

    const saveFx = async () => {
        const map: Record<string, number> = {};
        for (const r of fx) {
            const cur = r.currency.trim().toUpperCase();
            if (!cur && !r.rate.trim()) continue;
            const rate = Number(r.rate);
            if (!/^[A-Z]{3}$/.test(cur) || cur === "USD") return toast.error(`"${r.currency}" is not a valid non-USD currency code`);
            if (map[cur]) return toast.error(`${cur} appears twice`);
            if (!Number.isFinite(rate) || rate <= 0) return toast.error(`${cur}: enter a rate above zero`);
            map[cur] = rate;
        }
        setSaving("fx");
        try {
            await put({ fx_rates: map });
            toast.success("Exchange rates saved");
        } catch (e) {
            toast.error(errText(e, "Could not save"));
        } finally {
            setSaving(null);
        }
    };

    const saveRegions = async () => {
        const map: Record<string, string[]> = {};
        for (const r of regions) {
            const cur = r.currency.trim().toUpperCase();
            if (!cur && !r.countries.trim()) continue;
            const list = countries(r.countries);
            if (!/^[A-Z]{3}$/.test(cur)) return toast.error(`"${r.currency}" is not a 3-letter currency code`);
            if (map[cur]) return toast.error(`${cur} appears twice`);
            if (list.some((c) => !/^[A-Z]{2}$/.test(c))) return toast.error(`${cur}: use 2-letter country codes`);
            map[cur] = list;
        }
        const seen = new Map<string, string>();
        for (const [cur, list] of Object.entries(map))
            for (const c of list) {
                if (seen.has(c)) return toast.error(`${c} is listed under both ${seen.get(c)} and ${cur}`);
                seen.set(c, cur);
            }
        setSaving("regions");
        try {
            await put({ regions: map });
            toast.success("Regions saved");
        } catch (e) {
            toast.error(errText(e, "Could not save"));
        } finally {
            setSaving(null);
        }
    };

    if (loading) return <Loader2 className="mx-auto my-12 h-6 w-6 animate-spin text-muted-foreground" />;
    if (error || !settings || !trial)
        return <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-600">{error || "No settings"}</div>;

    const num = (v: string) => (v === "" ? 0 : Number(v));
    const flagDef = flagChange ? FLAGS.find((f) => f.key === flagChange.key)! : null;

    return (
        <div className="space-y-6">
            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Billing flags</CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                    {FLAGS.map((f) => (
                        <div key={f.key} className="flex items-start justify-between gap-4">
                            <div>
                                <div className="text-sm font-medium">{f.label}</div>
                                <p className="text-xs text-muted-foreground">{f.help}</p>
                            </div>
                            <Switch
                                checked={settings.flags[f.key] ?? false}
                                onCheckedChange={(next) => setFlagChange({ key: f.key, next })}
                                aria-label={f.label}
                            />
                        </div>
                    ))}
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Trial</CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                    <div className="flex items-center gap-3">
                        <Switch checked={trial.enabled} onCheckedChange={(enabled) => setTrial({ ...trial, enabled })} aria-label="Trial enabled" />
                        <Label>Trial enabled for new self-signups</Label>
                    </div>
                    <div className="grid gap-4 sm:grid-cols-3">
                        <div className="space-y-1.5">
                            <Label htmlFor="trial-days">Days</Label>
                            <Input id="trial-days" type="number" min={0} value={trial.days} onChange={(e) => setTrial({ ...trial, days: num(e.target.value) })} />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="trial-minutes">Minutes</Label>
                            <Input id="trial-minutes" type="number" min={0} value={trial.minutes} onChange={(e) => setTrial({ ...trial, minutes: num(e.target.value) })} />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="trial-ip">Max trials per IP per day</Label>
                            <Input id="trial-ip" type="number" min={0} value={trial.max_per_ip_per_day} onChange={(e) => setTrial({ ...trial, max_per_ip_per_day: num(e.target.value) })} />
                        </div>
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="trial-blocked">Blocked email domains (one per line)</Label>
                        <textarea
                            id="trial-blocked"
                            className="min-h-24 w-full rounded-md border bg-transparent px-3 py-2 font-mono text-sm"
                            value={blocked}
                            onChange={(e) => setBlocked(e.target.value)}
                            placeholder="mailinator.com"
                        />
                    </div>
                    <Button onClick={saveTrial} disabled={saving !== null}>
                        {saving === "trial" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}Save trial settings
                    </Button>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Regions (currency to countries)</CardTitle>
                    <p className="text-xs text-muted-foreground">
                        Any country not listed is priced in USD. India (IN) is paid through Razorpay in INR, every other country through Stripe.
                    </p>
                </CardHeader>
                <CardContent className="space-y-3">
                    {regions.map((r, i) => (
                        <div key={i} className="flex items-center gap-2">
                            <Input
                                className="w-24 font-mono uppercase"
                                maxLength={3}
                                placeholder="INR"
                                aria-label="Currency"
                                value={r.currency}
                                onChange={(e) => setRegions(regions.map((x, j) => (j === i ? { ...x, currency: e.target.value } : x)))}
                            />
                            <Input
                                className="flex-1 font-mono uppercase"
                                placeholder="IN, ..."
                                aria-label="Countries"
                                value={r.countries}
                                onChange={(e) => setRegions(regions.map((x, j) => (j === i ? { ...x, countries: e.target.value } : x)))}
                            />
                            <Button variant="ghost" size="icon" aria-label="Remove currency" onClick={() => setRegions(regions.filter((_, j) => j !== i))}>
                                <Trash2 className="h-4 w-4" />
                            </Button>
                        </div>
                    ))}
                    <div className="flex gap-2">
                        <Button variant="outline" size="sm" onClick={() => setRegions([...regions, { currency: "", countries: "" }])}>
                            <Plus className="mr-1 h-4 w-4" />Add currency
                        </Button>
                        <Button size="sm" onClick={saveRegions} disabled={saving !== null}>
                            {saving === "regions" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}Save regions
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Exchange rates (finance USD total)</CardTitle>
                    <p className="text-xs text-muted-foreground">
                        Fixed rates, USD per 1 unit of the currency (for example INR 0.012). Used only to add up revenue on the finance dashboard; no live rates are fetched and customers are never charged with them. A currency without a rate is shown separately and left out of the USD total.
                    </p>
                </CardHeader>
                <CardContent className="space-y-3">
                    {fx.map((r, i) => (
                        <div key={i} className="flex items-center gap-2">
                            <Input
                                className="w-24 font-mono uppercase"
                                maxLength={3}
                                placeholder="INR"
                                aria-label="Currency"
                                value={r.currency}
                                onChange={(e) => setFx(fx.map((x, j) => (j === i ? { ...x, currency: e.target.value } : x)))}
                            />
                            <Input
                                className="w-40 font-mono"
                                inputMode="decimal"
                                placeholder="0.012"
                                aria-label="USD per unit"
                                value={r.rate}
                                onChange={(e) => setFx(fx.map((x, j) => (j === i ? { ...x, rate: e.target.value } : x)))}
                            />
                            <Button variant="ghost" size="icon" aria-label="Remove rate" onClick={() => setFx(fx.filter((_, j) => j !== i))}>
                                <Trash2 className="h-4 w-4" />
                            </Button>
                        </div>
                    ))}
                    <div className="flex gap-2">
                        <Button variant="outline" size="sm" onClick={() => setFx([...fx, { currency: "", rate: "" }])}>
                            <Plus className="mr-1 h-4 w-4" />Add rate
                        </Button>
                        <Button size="sm" onClick={saveFx} disabled={saving !== null}>
                            {saving === "fx" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}Save rates
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <ConfirmDialog
                open={!!flagChange}
                onClose={() => setFlagChange(null)}
                destructive
                title={flagChange && flagDef ? `Turn ${flagDef.label} ${flagChange.next ? "ON" : "OFF"}?` : ""}
                description={
                    flagChange && flagDef ? (
                        <ul className="list-disc space-y-1 pl-5">
                            {flagDef.impact(flagChange.next).map((t) => (
                                <li key={t}>{t}</li>
                            ))}
                            <li>This takes effect for every organization within seconds.</li>
                        </ul>
                    ) : null
                }
                phrase={flagChange ? `${flagChange.next ? "enable" : "disable"} ${flagChange.key}` : undefined}
                confirmLabel={flagChange?.next ? "Turn on" : "Turn off"}
                onConfirm={async () => {
                    if (!flagChange) return null;
                    try {
                        await put({ flags: { [flagChange.key]: flagChange.next } });
                        toast.success("Flag updated");
                        return null;
                    } catch (e) {
                        return errText(e, "Could not update the flag");
                    }
                }}
            />
        </div>
    );
}
