"use client";

import { ExternalLink, Loader2, Pencil, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useAuth } from "@/lib/auth";
import {
    type AdminOverview,
    type AdminPlan,
    type Estimate,
    plansApi,
    type Purchase,
    type RateInput,
    type Selection,
    type ServiceType,
} from "@/lib/plansApi";
import { rateSummary, usd, usdPerMinute } from "@/lib/plansFormat";

const SELECT_CLASS =
    "h-9 w-full rounded-md border border-input bg-background px-3 text-sm shadow-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

const emptyRate = (): RateInput => ({
    service_type: "llm",
    provider: "",
    model: "",
    input_usd_per_1m: null,
    output_usd_per_1m: null,
    usd_per_minute: null,
    usd_per_1m_chars: null,
    notes: "",
    verified: false,
    source_url: "",
});

const numOrNull = (v: string) => (v.trim() === "" ? null : Number(v));

export default function SuperAdminPlansPage() {
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const isSuperAdmin = Boolean((user as { is_superuser?: boolean } | null)?.is_superuser);

    const [overview, setOverview] = useState<AdminOverview | null>(null);
    const [sales, setSales] = useState<Purchase[]>([]);
    const [loading, setLoading] = useState(true);

    // What a minute costs us on the default voice stack; used only to suggest a price.
    const [estimate, setEstimate] = useState<Estimate | null>(null);

    const [planDialog, setPlanDialog] = useState<{ plan: AdminPlan | null } | null>(null);
    const [rateDialog, setRateDialog] = useState<RateInput | null>(null);
    const [rateFilter, setRateFilter] = useState<ServiceType | "all">("all");
    const started = useRef(false);

    const load = useCallback(async () => {
        const token = await getAccessToken();
        const [data, soldRes] = await Promise.all([plansApi.overview(token), plansApi.sales(token)]);
        setOverview(data);
        setSales(soldRes.purchases);
        return data;
    }, [getAccessToken]);

    useEffect(() => {
        if (authLoading || !user || !isSuperAdmin || started.current) return;
        started.current = true;
        load()
            .then(async (data) => {
                try {
                    setEstimate(await plansApi.estimate(await getAccessToken(), data.default_selection, data.assumptions));
                } catch {
                    // The suggestion is optional; plans can still be priced by hand.
                }
            })
            .catch((err) => toast.error(err instanceof Error ? err.message : "Failed to load pricing"))
            .finally(() => setLoading(false));
    }, [authLoading, user, isSuperAdmin, load, getAccessToken]);

    // Nothing to load for anyone else; stop the spinner so they see the notice.
    useEffect(() => {
        if (!authLoading && (!user || !isSuperAdmin)) setLoading(false);
    }, [authLoading, user, isSuperAdmin]);

    const rates = overview?.rates ?? [];

    if (authLoading || loading) {
        return (
            <div className="container mx-auto flex justify-center p-12">
                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
        );
    }
    if (!isSuperAdmin) {
        return (
            <div className="container mx-auto p-6 text-muted-foreground">Only super admins can manage plans.</div>
        );
    }
    if (!overview) return null;

    const visibleRates = rates.filter((r) => rateFilter === "all" || r.service_type === rateFilter);

    return (
        <div className="container mx-auto space-y-6 px-4 py-8">
            <div>
                <h1 className="text-3xl font-bold">Plans &amp; pricing</h1>
                <p className="text-muted-foreground">
                    Create the plans clients can buy. Each price is suggested from what a minute costs us plus our profit. All prices are USD.
                </p>
            </div>

            {!overview.stripe_configured && (
                <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
                    Stripe is not configured (set <code>STRIPE_SECRET_KEY</code>), so clients cannot buy plans yet.
                </div>
            )}

            {/* Plans */}
            <Card>
                <CardHeader className="flex flex-row items-center justify-between">
                    <div>
                        <CardTitle>Plans</CardTitle>
                        <CardDescription>What clients can buy. Inactive plans are hidden from buyers.</CardDescription>
                    </div>
                    <Button onClick={() => setPlanDialog({ plan: null })}>
                        <Plus className="mr-1.5 h-4 w-4" /> New plan
                    </Button>
                </CardHeader>
                <CardContent>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>Plan</TableHead>
                                <TableHead>Minutes</TableHead>
                                <TableHead>Validity</TableHead>
                                <TableHead>Price</TableHead>
                                <TableHead>Per minute</TableHead>
                                <TableHead>Profit</TableHead>
                                <TableHead>Status</TableHead>
                                <TableHead className="text-right">Actions</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {overview.plans.map((p) => {
                                const cost = (p.cost_per_minute_usd ?? 0) * p.minutes;
                                const profit = cost > 0 ? ((p.price_usd - cost) / cost) * 100 : null;
                                return (
                                    <TableRow key={p.id}>
                                        <TableCell className="font-medium">{p.name}</TableCell>
                                        <TableCell>{p.minutes.toLocaleString()}</TableCell>
                                        <TableCell>{p.validity_days} days</TableCell>
                                        <TableCell>{usd(p.price_usd)}</TableCell>
                                        <TableCell className="font-mono">{usdPerMinute(p.price_per_minute_usd)}</TableCell>
                                        <TableCell>{profit == null ? "-" : `${profit.toFixed(0)}%`}</TableCell>
                                        <TableCell>
                                            <Badge variant={p.is_active ? "default" : "secondary"}>
                                                {p.is_active ? "Active" : "Hidden"}
                                            </Badge>
                                        </TableCell>
                                        <TableCell className="space-x-2 text-right">
                                            <Button variant="outline" size="sm" onClick={() => setPlanDialog({ plan: p })}>
                                                <Pencil className="mr-1 h-3.5 w-3.5" /> Edit
                                            </Button>
                                            <Button
                                                variant="outline"
                                                size="icon"
                                                aria-label={`Delete ${p.name}`}
                                                onClick={async () => {
                                                    if (!window.confirm(`Delete plan "${p.name}"?`)) return;
                                                    try {
                                                        const res = await plansApi.deletePlan(await getAccessToken(), p.id);
                                                        toast.success(
                                                            res.result === "deactivated"
                                                                ? "This plan has buyers, so it was hidden instead of deleted."
                                                                : "Plan deleted",
                                                        );
                                                        await load();
                                                    } catch (err) {
                                                        toast.error(err instanceof Error ? err.message : "Could not delete");
                                                    }
                                                }}
                                            >
                                                <Trash2 className="h-4 w-4" />
                                            </Button>
                                        </TableCell>
                                    </TableRow>
                                );
                            })}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            {/* Rate card */}
            <Card>
                <CardHeader className="flex flex-row items-center justify-between">
                    <div>
                        <CardTitle>Provider rate card</CardTitle>
                        <CardDescription>
                            What each provider charges us. &quot;Verified&quot; prices were read from the provider&apos;s own
                            pricing page; the others are estimates, so check them.
                        </CardDescription>
                    </div>
                    <Button variant="outline" onClick={() => setRateDialog(emptyRate())}>
                        <Plus className="mr-1.5 h-4 w-4" /> Add rate
                    </Button>
                </CardHeader>
                <CardContent className="space-y-3">
                    <div className="flex flex-wrap gap-2">
                        {(["all", ...overview.service_types] as const).map((t) => (
                            <Button
                                key={t}
                                size="sm"
                                variant={rateFilter === t ? "default" : "outline"}
                                onClick={() => setRateFilter(t)}
                            >
                                {t === "all" ? "All" : t.toUpperCase()}
                            </Button>
                        ))}
                    </div>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>Type</TableHead>
                                <TableHead>Provider / model</TableHead>
                                <TableHead>Our price</TableHead>
                                <TableHead>Source</TableHead>
                                <TableHead className="text-right">Actions</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {visibleRates.map((r) => (
                                <TableRow key={r.id}>
                                    <TableCell className="uppercase text-xs">{r.service_type}</TableCell>
                                    <TableCell>
                                        <div className="font-medium">
                                            {r.provider} / {r.model}
                                        </div>
                                        {r.notes && <div className="text-xs text-muted-foreground">{r.notes}</div>}
                                    </TableCell>
                                    <TableCell className="text-sm">{rateSummary(r)}</TableCell>
                                    <TableCell>
                                        <div className="flex items-center gap-2">
                                            <Badge variant={r.verified ? "default" : "secondary"}>
                                                {r.verified ? "Verified" : "Estimate"}
                                            </Badge>
                                            {r.source_url && (
                                                <a href={r.source_url} target="_blank" rel="noreferrer" aria-label="Open pricing page">
                                                    <ExternalLink className="h-3.5 w-3.5" />
                                                </a>
                                            )}
                                        </div>
                                    </TableCell>
                                    <TableCell className="space-x-2 text-right">
                                        <Button variant="outline" size="sm" onClick={() => setRateDialog({ ...r })}>
                                            <Pencil className="mr-1 h-3.5 w-3.5" /> Edit
                                        </Button>
                                        <Button
                                            variant="outline"
                                            size="icon"
                                            aria-label={`Delete rate ${r.provider} ${r.model}`}
                                            onClick={async () => {
                                                if (!window.confirm(`Delete the rate for ${r.provider} / ${r.model}?`)) return;
                                                try {
                                                    await plansApi.deleteRate(await getAccessToken(), r.id);
                                                    await load();
                                                } catch (err) {
                                                    toast.error(err instanceof Error ? err.message : "Could not delete");
                                                }
                                            }}
                                        >
                                            <Trash2 className="h-4 w-4" />
                                        </Button>
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            {/* Sales */}
            <Card>
                <CardHeader>
                    <CardTitle>Recent sales</CardTitle>
                </CardHeader>
                <CardContent>
                    {sales.length === 0 ? (
                        <div className="py-6 text-center text-sm text-muted-foreground">No plans have been bought yet.</div>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead>Organization</TableHead>
                                    <TableHead>Plan</TableHead>
                                    <TableHead>Paid on</TableHead>
                                    <TableHead>Minutes left</TableHead>
                                    <TableHead className="text-right">Amount</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {sales.map((s) => (
                                    <TableRow key={s.id}>
                                        <TableCell>#{s.organization_id}</TableCell>
                                        <TableCell>{s.plan_name}</TableCell>
                                        <TableCell>{s.paid_at ? new Date(s.paid_at).toLocaleDateString() : "-"}</TableCell>
                                        <TableCell>
                                            {s.minutes_remaining.toLocaleString(undefined, { maximumFractionDigits: 1 })} /{" "}
                                            {s.minutes.toLocaleString()}
                                        </TableCell>
                                        <TableCell className="text-right">{usd(s.price_usd)}</TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>

            {planDialog && (
                <PlanDialog
                    plan={planDialog.plan}
                    selection={overview.default_selection}
                    estimate={estimate}
                    onClose={() => setPlanDialog(null)}
                    onSaved={async () => {
                        setPlanDialog(null);
                        await load();
                    }}
                    getAccessToken={getAccessToken}
                />
            )}
            {rateDialog && (
                <RateDialog
                    rate={rateDialog}
                    onClose={() => setRateDialog(null)}
                    onSaved={async () => {
                        setRateDialog(null);
                        await load();
                    }}
                    getAccessToken={getAccessToken}
                />
            )}
        </div>
    );
}

function PlanDialog({
    plan,
    selection,
    estimate,
    onClose,
    onSaved,
    getAccessToken,
}: {
    plan: AdminPlan | null;
    selection: Selection;
    estimate: Estimate | null;
    onClose: () => void;
    onSaved: () => Promise<void>;
    getAccessToken: () => Promise<string>;
}) {
    const [name, setName] = useState(plan?.name ?? "");
    const [description, setDescription] = useState(plan?.description ?? "");
    const [minutes, setMinutes] = useState(String(plan?.minutes ?? 500));
    const [validity, setValidity] = useState(String(plan?.validity_days ?? 30));
    const [active, setActive] = useState(plan?.is_active ?? true);
    const [price, setPrice] = useState(plan ? String(plan.price_usd) : "");
    const [saving, setSaving] = useState(false);

    const minutesNum = Number(minutes) || 0;
    const calculated = estimate ? Math.ceil(minutesNum * estimate.price_per_minute * 100) / 100 : null;
    const priceNum = price.trim() === "" ? calculated : Number(price);
    const cost = estimate ? minutesNum * estimate.cost_per_minute : 0;
    const profit = priceNum != null && cost > 0 ? ((priceNum - cost) / cost) * 100 : null;
    const belowTarget = profit != null && estimate != null && profit + 0.01 < estimate.markup_percent;

    const submit = async () => {
        setSaving(true);
        try {
            const body = {
                name,
                description: description.trim() || null,
                minutes: minutesNum,
                validity_days: Number(validity) || 30,
                price_usd: price.trim() === "" ? null : Number(price),
                selection,
                is_active: active,
                sort_order: plan?.sort_order ?? 0,
            };
            const token = await getAccessToken();
            if (plan) await plansApi.updatePlan(token, plan.id, body);
            else await plansApi.createPlan(token, body);
            toast.success(plan ? "Plan saved" : "Plan created");
            await onSaved();
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Could not save the plan");
        } finally {
            setSaving(false);
        }
    };

    return (
        <Dialog open onOpenChange={(open) => !open && onClose()}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{plan ? "Edit plan" : "New plan"}</DialogTitle>
                    <DialogDescription>
                        Suggested price uses the default voice stack
                        {estimate ? ` (${usdPerMinute(estimate.price_per_minute)} per minute)` : ""}.
                    </DialogDescription>
                </DialogHeader>
                <div className="space-y-3">
                    <div className="space-y-1.5">
                        <Label htmlFor="plan-name">Name</Label>
                        <Input id="plan-name" value={name} onChange={(e) => setName(e.target.value)} />
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="plan-desc">Description</Label>
                        <Input id="plan-desc" value={description} onChange={(e) => setDescription(e.target.value)} />
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                        <div className="space-y-1.5">
                            <Label htmlFor="plan-minutes">Minutes</Label>
                            <Input id="plan-minutes" type="number" min={1} value={minutes} onChange={(e) => setMinutes(e.target.value)} />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="plan-validity">Valid for (days)</Label>
                            <Input id="plan-validity" type="number" min={1} value={validity} onChange={(e) => setValidity(e.target.value)} />
                        </div>
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="plan-price">Price (USD)</Label>
                        <div className="flex gap-2">
                            <Input
                                id="plan-price"
                                type="number"
                                min={0}
                                step="0.01"
                                placeholder={calculated != null ? `${calculated.toFixed(2)} (cost + ${estimate?.markup_percent}%)` : ""}
                                value={price}
                                onChange={(e) => setPrice(e.target.value)}
                            />
                            <Button
                                type="button"
                                variant="outline"
                                disabled={calculated == null}
                                onClick={() => setPrice(calculated != null ? calculated.toFixed(2) : "")}
                            >
                                Use calculated
                            </Button>
                        </div>
                        <p className={`text-xs ${belowTarget ? "text-destructive" : "text-muted-foreground"}`}>
                            {profit == null
                                ? "The profit shows once the cost per minute is known."
                                : `Profit over cost: ${profit.toFixed(1)}%${belowTarget ? ` (below the ${estimate?.markup_percent}% target)` : ""}`}
                        </p>
                    </div>
                    <div className="flex items-center justify-between rounded-md border p-3">
                        <Label htmlFor="plan-active">Available to buy</Label>
                        <Switch id="plan-active" checked={active} onCheckedChange={setActive} />
                    </div>
                </div>
                <DialogFooter>
                    <Button variant="outline" onClick={onClose}>
                        Cancel
                    </Button>
                    <Button onClick={submit} disabled={saving || !name.trim() || minutesNum < 1}>
                        {saving ? "Saving..." : "Save plan"}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}

function RateDialog({
    rate,
    onClose,
    onSaved,
    getAccessToken,
}: {
    rate: RateInput & { id?: number };
    onClose: () => void;
    onSaved: () => Promise<void>;
    getAccessToken: () => Promise<string>;
}) {
    const [form, setForm] = useState<RateInput>(rate);
    const [saving, setSaving] = useState(false);
    const patch = (p: Partial<RateInput>) => setForm((f) => ({ ...f, ...p }));
    const t = form.service_type;

    const submit = async () => {
        setSaving(true);
        try {
            await plansApi.saveRate(await getAccessToken(), {
                ...form,
                notes: form.notes?.trim() || null,
                source_url: form.source_url?.trim() || null,
            });
            toast.success("Rate saved");
            await onSaved();
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Could not save the rate");
        } finally {
            setSaving(false);
        }
    };

    const field = (id: keyof RateInput, label: string) => (
        <div className="space-y-1.5">
            <Label htmlFor={`rate-${id}`}>{label}</Label>
            <Input
                id={`rate-${id}`}
                type="number"
                min={0}
                step="any"
                value={(form[id] as number | null) ?? ""}
                onChange={(e) => patch({ [id]: numOrNull(e.target.value) } as Partial<RateInput>)}
            />
        </div>
    );

    return (
        <Dialog open onOpenChange={(open) => !open && onClose()}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{rate.model ? "Edit rate" : "Add rate"}</DialogTitle>
                    <DialogDescription>What the provider charges us. Turn the switch on only if you read this price on their pricing page.</DialogDescription>
                </DialogHeader>
                <div className="space-y-3">
                    <div className="space-y-1.5">
                        <Label htmlFor="rate-type">Type</Label>
                        <select
                            id="rate-type"
                            className={SELECT_CLASS}
                            value={t}
                            disabled={Boolean(rate.model)}
                            onChange={(e) => patch({ service_type: e.target.value as ServiceType })}
                        >
                            {(["llm", "stt", "tts", "realtime", "telephony"] as const).map((s) => (
                                <option key={s} value={s}>
                                    {s}
                                </option>
                            ))}
                        </select>
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                        <div className="space-y-1.5">
                            <Label htmlFor="rate-provider">Provider</Label>
                            <Input id="rate-provider" value={form.provider} disabled={Boolean(rate.model)} onChange={(e) => patch({ provider: e.target.value })} />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="rate-model">Model</Label>
                            <Input id="rate-model" value={form.model} disabled={Boolean(rate.model)} onChange={(e) => patch({ model: e.target.value })} />
                        </div>
                    </div>
                    {(t === "llm" || t === "realtime") && (
                        <div className="grid grid-cols-2 gap-3">
                            {field("input_usd_per_1m", t === "llm" ? "Input $ per 1M tokens" : "Audio in $ per 1M tokens")}
                            {field("output_usd_per_1m", t === "llm" ? "Output $ per 1M tokens" : "Audio out $ per 1M tokens")}
                        </div>
                    )}
                    {t === "realtime" && (
                        <div className="grid grid-cols-2 gap-3">
                            {field("cached_input_usd_per_1m", "Cached audio in $ per 1M")}
                            {field("text_input_usd_per_1m", "Text in $ per 1M")}
                            {field("text_cached_input_usd_per_1m", "Cached text in $ per 1M")}
                            {field("text_output_usd_per_1m", "Text out $ per 1M")}
                        </div>
                    )}
                    {t === "tts" && field("usd_per_1m_chars", "$ per 1M characters")}
                    {(t === "stt" || t === "telephony" || t === "tts" || t === "realtime") &&
                        field("usd_per_minute", t === "tts" || t === "realtime" ? "Or flat $ per minute" : "$ per minute")}
                    <div className="space-y-1.5">
                        <Label htmlFor="rate-notes">Notes</Label>
                        <Input id="rate-notes" value={form.notes ?? ""} onChange={(e) => patch({ notes: e.target.value })} />
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="rate-source">Pricing page URL</Label>
                        <Input id="rate-source" value={form.source_url ?? ""} onChange={(e) => patch({ source_url: e.target.value })} />
                    </div>
                    <div className="flex items-center justify-between rounded-md border p-3">
                        <Label htmlFor="rate-verified">Price checked against the provider&apos;s pricing page</Label>
                        <Switch id="rate-verified" checked={form.verified} onCheckedChange={(v) => patch({ verified: v })} />
                    </div>
                </div>
                <DialogFooter>
                    <Button variant="outline" onClick={onClose}>
                        Cancel
                    </Button>
                    <Button onClick={submit} disabled={saving || !form.provider.trim() || !form.model.trim()}>
                        {saving ? "Saving..." : "Save rate"}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
