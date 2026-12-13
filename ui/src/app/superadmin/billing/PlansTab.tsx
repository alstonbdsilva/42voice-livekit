"use client";

import { Loader2, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { createPlanApiV1BillingAdminPlansPost, listPlansApiV1BillingAdminPlansGet, updatePlanApiV1BillingAdminPlansPlanIdPut } from "@/client/sdk.gen";
import type { BillingAdminPlan, BillingAdminPlanBody } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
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
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { errText, toMajor, toMinor, unwrap, useBillingAdmin } from "./shared";

type PriceRow = { currency: string; amount_minor: number };

const CURRENCIES = ["USD", "INR", "GBP", "EUR", "AUD", "NZD", "CAD", "SGD", "AED"];

type FormRow = { currency: string; amount: string; original?: number };
type Form = {
    id: number | null;
    name: string;
    description: string;
    kind: "pack" | "subscription";
    interval: "month" | "year";
    minutes: string;
    validity_days: string;
    is_active: boolean;
    rows: FormRow[];
};

const blank = (): Form => ({
    id: null,
    name: "",
    description: "",
    kind: "pack",
    interval: "month",
    minutes: "",
    validity_days: "30",
    is_active: true,
    rows: [{ currency: "USD", amount: "" }],
});

const fromPlan = (p: BillingAdminPlan): Form => ({
    id: p.id,
    name: p.name,
    description: p.description ?? "",
    kind: p.kind,
    interval: p.interval === "year" ? "year" : "month",
    minutes: String(p.minutes),
    validity_days: String(p.validity_days),
    is_active: p.is_active,
    rows: p.prices.map((r) => ({ currency: r.currency, amount: toMajor(r.amount_minor), original: r.amount_minor })),
});

export function PlansTab() {
    const { ready, headers } = useBillingAdmin();
    const hasFetched = useRef(false);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [plans, setPlans] = useState<BillingAdminPlan[] | null>(null);
    const [form, setForm] = useState<Form | null>(null);
    const [saving, setSaving] = useState(false);
    const [formError, setFormError] = useState<string | null>(null);

    const load = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            setPlans(unwrap(await listPlansApiV1BillingAdminPlansGet({ headers: await headers() }), "Failed to load plans"));
        } catch (e) {
            setError(errText(e, "Failed to load plans"));
        } finally {
            setLoading(false);
        }
    }, [headers]);

    useEffect(() => {
        if (!ready || hasFetched.current) return;
        hasFetched.current = true;
        load();
    }, [ready, load]);

    const save = async () => {
        if (!form) return;
        const minutes = Number(form.minutes);
        const validity = Number(form.validity_days);
        if (!form.name.trim()) return setFormError("Name is required");
        if (!Number.isInteger(minutes) || minutes < 1) return setFormError("Minutes must be a whole number of at least 1");
        if (!Number.isInteger(validity) || validity < 1) return setFormError("Validity days must be a whole number of at least 1");
        const prices: PriceRow[] = [];
        for (const r of form.rows) {
            const minor = toMinor(r.amount);
            if (!Number.isFinite(minor) || minor <= 0) return setFormError(`${r.currency}: enter an amount above zero`);
            if (prices.some((p) => p.currency === r.currency)) return setFormError(`${r.currency} is listed twice`);
            prices.push({ currency: r.currency, amount_minor: minor });
        }
        if (prices.length === 0) return setFormError("Add at least one price");

        const existing = form.id !== null ? plans?.find((p) => p.id === form.id) : undefined;

        const body: BillingAdminPlanBody = {
            name: form.name.trim(),
            description: form.description.trim() || null,
            minutes,
            validity_days: validity,
            is_active: form.is_active,
            sort_order: existing?.sort_order ?? 0,
            kind: form.kind,
            interval: form.kind === "subscription" ? form.interval : "one_time",
            prices,
        };
        setSaving(true);
        setFormError(null);
        try {
            const h = await headers();
            if (form.id === null) unwrap(await createPlanApiV1BillingAdminPlansPost({ body, headers: h }), "Could not save the plan");
            else unwrap(await updatePlanApiV1BillingAdminPlansPlanIdPut({ path: { plan_id: form.id }, body, headers: h }), "Could not save the plan");
            toast.success("Plan saved");
            setForm(null);
            await load();
        } catch (e) {
            setFormError(errText(e, "Could not save the plan"));
        } finally {
            setSaving(false);
        }
    };

    if (loading) return <Loader2 className="mx-auto my-12 h-6 w-6 animate-spin text-muted-foreground" />;
    if (error || !plans)
        return <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-600">{error || "No data"}</div>;

    const changedAmount = form?.rows.some((r) => r.original !== undefined && toMinor(r.amount) !== r.original);
    const subNoInr = form?.kind === "subscription" && !form.rows.some((r) => r.currency === "INR");

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-end gap-2">
                <Button
                    size="sm"
                    onClick={() => {
                        setFormError(null);
                        setForm(blank());
                    }}
                >
                    <Plus className="mr-1 h-4 w-4" />New plan
                </Button>
            </div>
            <p className="text-xs text-muted-foreground">
                Cost-based pricing is managed on{" "}
                <Link href="/superadmin/plans" className="underline">Plans &amp; Pricing</Link>. Here you set the kind, interval and the fixed price per currency.
            </p>

            <Card>
                <CardContent className="pt-6">
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>Name</TableHead>
                                <TableHead>Kind</TableHead>
                                <TableHead className="text-right">Minutes</TableHead>
                                <TableHead>Prices</TableHead>
                                <TableHead>Active</TableHead>
                                <TableHead />
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {plans.map((p) => (
                                <TableRow key={p.id}>
                                    <TableCell className="font-medium">{p.name}</TableCell>
                                    <TableCell>{p.kind === "subscription" ? `subscription / ${p.interval}` : "pack"}</TableCell>
                                    <TableCell className="text-right">{p.minutes}</TableCell>
                                    <TableCell className="text-xs">
                                        {p.prices.length ? p.prices.map((r) => `${toMajor(r.amount_minor)} ${r.currency}`).join(", ") : <span className="text-amber-700">no prices</span>}
                                    </TableCell>
                                    <TableCell>{p.is_active ? "Yes" : "No"}</TableCell>
                                    <TableCell className="text-right">
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            onClick={() => {
                                                setFormError(null);
                                                setForm(fromPlan(p));
                                            }}
                                        >
                                            Edit
                                        </Button>
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            <Dialog open={!!form} onOpenChange={(o) => !o && !saving && setForm(null)}>
                <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
                    {form && (
                        <>
                            <DialogHeader>
                                <DialogTitle>{form.id === null ? "New plan" : "Edit plan"}</DialogTitle>
                                <DialogDescription>Amounts are in major units (for example 49.00). Checkout will not work for a currency until it has a price.</DialogDescription>
                            </DialogHeader>
                            <div className="grid gap-4 sm:grid-cols-2">
                                <div className="space-y-1.5 sm:col-span-2">
                                    <Label htmlFor="pl-name">Name</Label>
                                    <Input id="pl-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                                </div>
                                <div className="space-y-1.5 sm:col-span-2">
                                    <Label htmlFor="pl-desc">Description</Label>
                                    <Input id="pl-desc" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
                                </div>
                                <div className="space-y-1.5">
                                    <Label>Kind</Label>
                                    <Select value={form.kind} onValueChange={(v) => setForm({ ...form, kind: v as Form["kind"] })}>
                                        <SelectTrigger><SelectValue /></SelectTrigger>
                                        <SelectContent>
                                            <SelectItem value="pack">Pack (one-off)</SelectItem>
                                            <SelectItem value="subscription">Subscription</SelectItem>
                                        </SelectContent>
                                    </Select>
                                </div>
                                {form.kind === "subscription" && (
                                    <div className="space-y-1.5">
                                        <Label>Interval</Label>
                                        <Select value={form.interval} onValueChange={(v) => setForm({ ...form, interval: v as Form["interval"] })}>
                                            <SelectTrigger><SelectValue /></SelectTrigger>
                                            <SelectContent>
                                                <SelectItem value="month">Monthly</SelectItem>
                                                <SelectItem value="year">Yearly</SelectItem>
                                            </SelectContent>
                                        </Select>
                                    </div>
                                )}
                                <div className="space-y-1.5">
                                    <Label htmlFor="pl-min">Minutes</Label>
                                    <Input id="pl-min" inputMode="numeric" value={form.minutes} onChange={(e) => setForm({ ...form, minutes: e.target.value })} />
                                </div>
                                <div className="space-y-1.5">
                                    <Label htmlFor="pl-val">Validity (days)</Label>
                                    <Input id="pl-val" inputMode="numeric" value={form.validity_days} onChange={(e) => setForm({ ...form, validity_days: e.target.value })} />
                                </div>
                                <div className="flex items-center gap-3 sm:col-span-2">
                                    <Switch checked={form.is_active} onCheckedChange={(is_active) => setForm({ ...form, is_active })} aria-label="Active" />
                                    <Label>Active (offered to customers)</Label>
                                </div>
                            </div>

                            <div className="space-y-2">
                                <Label>Prices</Label>
                                {form.rows.map((r, i) => (
                                    <div key={i} className="flex items-center gap-2">
                                        <Select
                                            value={r.currency}
                                            onValueChange={(v) => setForm({ ...form, rows: form.rows.map((x, j) => (j === i ? { ...x, currency: v } : x)) })}
                                        >
                                            <SelectTrigger className="w-28"><SelectValue /></SelectTrigger>
                                            <SelectContent>
                                                {CURRENCIES.map((c) => (
                                                    <SelectItem key={c} value={c}>{c}</SelectItem>
                                                ))}
                                            </SelectContent>
                                        </Select>
                                        <Input
                                            className="w-36"
                                            inputMode="decimal"
                                            placeholder="0.00"
                                            aria-label={`${r.currency} amount`}
                                            value={r.amount}
                                            onChange={(e) => setForm({ ...form, rows: form.rows.map((x, j) => (j === i ? { ...x, amount: e.target.value } : x)) })}
                                        />
                                        <Button
                                            variant="ghost"
                                            size="icon"
                                            aria-label={`Remove ${r.currency} price`}
                                            onClick={() => setForm({ ...form, rows: form.rows.filter((_, j) => j !== i) })}
                                        >
                                            <Trash2 className="h-4 w-4" />
                                        </Button>
                                    </div>
                                ))}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() => {
                                        const next = CURRENCIES.find((c) => !form.rows.some((r) => r.currency === c)) ?? "USD";
                                        setForm({ ...form, rows: [...form.rows, { currency: next, amount: "" }] });
                                    }}
                                >
                                    <Plus className="mr-1 h-4 w-4" />Add currency
                                </Button>
                                {changedAmount && (
                                    <p className="text-xs text-amber-700">
                                        Changing an amount replaces that price. Existing subscribers keep the old price until they cancel and resubscribe.
                                    </p>
                                )}
                                {subNoInr && (
                                    <p className="text-xs text-amber-700">
                                        This subscription has no INR price, so it will be hidden for customers in India (India gets one-off packs only).
                                    </p>
                                )}
                            </div>
                            {formError && <p className="text-sm text-red-600">{formError}</p>}
                            <DialogFooter>
                                <Button variant="outline" onClick={() => setForm(null)} disabled={saving}>Cancel</Button>
                                <Button onClick={save} disabled={saving}>
                                    {saving && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}Save plan
                                </Button>
                            </DialogFooter>
                        </>
                    )}
                </DialogContent>
            </Dialog>
        </div>
    );
}
