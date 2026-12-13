"use client";

import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/lib/auth";
import { commissionApi } from "@/lib/commissionApi";

type Msg = { ok: boolean; text: string } | null;
const toMinor = (s: string) => Math.round(parseFloat(s) * 100);

function Field({ id, label, value, set, className }: { id: string; label: string; value: string; set: (v: string) => void; className?: string }) {
    return (
        <div className="space-y-1.5">
            <Label htmlFor={id}>{label}</Label>
            <Input id={id} value={value} onChange={(e) => set(e.target.value)} className={className} />
        </div>
    );
}

function ManualFeeCard() {
    const { getAccessToken } = useAuth();
    const [client, setClient] = useState("");
    const [amount, setAmount] = useState("");
    const [tax, setTax] = useState("");
    const [cur, setCur] = useState("GBP");
    const [desc, setDesc] = useState("");
    const [msg, setMsg] = useState<Msg>(null);
    const [busy, setBusy] = useState(false);
    // One key per form fill: a double click or retry cannot record the fee twice.
    const key = useRef(crypto.randomUUID());

    const submit = async () => {
        const client_org_id = parseInt(client, 10);
        const amount_minor = toMinor(amount);
        const tax_minor = tax ? toMinor(tax) : 0;
        if (isNaN(client_org_id) || !(amount_minor > 0) || isNaN(tax_minor) || !/^[A-Za-z]{3}$/.test(cur) || !desc.trim()) {
            return setMsg({ ok: false, text: "Client org id, a positive amount, a 3-letter currency and a description are required." });
        }
        setBusy(true);
        try {
            await commissionApi.manualFee(await getAccessToken(), {
                client_org_id,
                amount_minor,
                tax_minor,
                currency: cur.toUpperCase(),
                description: desc.trim(),
                idempotency_key: key.current,
            });
            setMsg({ ok: true, text: "Fee recorded." });
            key.current = crypto.randomUUID();
            setAmount("");
            setTax("");
            setDesc("");
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not record the fee" });
        } finally {
            setBusy(false);
        }
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>Manual fee (setup or build)</CardTitle>
                <CardDescription>A fee paid outside the gateway. It earns the partner their package rate. Amount is before tax.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
                <div className="flex flex-wrap gap-3">
                    <Field id="mf-client" label="Client org id" value={client} set={setClient} className="w-28" />
                    <Field id="mf-amount" label="Amount (before tax)" value={amount} set={setAmount} className="w-32" />
                    <Field id="mf-tax" label="Tax" value={tax} set={setTax} className="w-24" />
                    <Field id="mf-cur" label="Currency" value={cur} set={setCur} className="w-24" />
                </div>
                <Field id="mf-desc" label="Description" value={desc} set={setDesc} />
                <Button onClick={submit} disabled={busy}>Record fee</Button>
                {msg && <p className={`text-sm ${msg.ok ? "text-green-700" : "text-red-600"}`}>{msg.text}</p>}
            </CardContent>
        </Card>
    );
}

function AdjustmentCard() {
    const { getAccessToken } = useAuth();
    const [partner, setPartner] = useState("");
    const [amount, setAmount] = useState("");
    const [cur, setCur] = useState("GBP");
    const [category, setCategory] = useState<"package" | "topup">("package");
    const [reason, setReason] = useState("");
    const [msg, setMsg] = useState<Msg>(null);
    const [busy, setBusy] = useState(false);

    const submit = async () => {
        const partner_org_id = parseInt(partner, 10);
        const amount_minor = toMinor(amount);
        if (isNaN(partner_org_id) || isNaN(amount_minor) || amount_minor === 0 || !/^[A-Za-z]{3}$/.test(cur) || reason.trim().length < 3) {
            return setMsg({ ok: false, text: "Partner org id, a non-zero amount, a currency and a reason are required." });
        }
        setBusy(true);
        try {
            await commissionApi.adjustment(await getAccessToken(), {
                partner_org_id,
                currency: cur.toUpperCase(),
                amount_minor,
                category,
                reason: reason.trim(),
            });
            setMsg({ ok: true, text: "Adjustment recorded. It lands on the next statement." });
            setAmount("");
            setReason("");
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not record the adjustment" });
        } finally {
            setBusy(false);
        }
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>Commission adjustment</CardTitle>
                <CardDescription>Add or take away commission directly (use a negative amount to deduct).</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
                <div className="flex flex-wrap items-end gap-3">
                    <Field id="adj-partner" label="Partner org id" value={partner} set={setPartner} className="w-28" />
                    <Field id="adj-amount" label="Amount" value={amount} set={setAmount} className="w-32" />
                    <Field id="adj-cur" label="Currency" value={cur} set={setCur} className="w-24" />
                    <div className="space-y-1.5">
                        <Label htmlFor="adj-cat">Category</Label>
                        <select
                            id="adj-cat"
                            className="h-9 rounded-md border bg-background px-2 text-sm"
                            value={category}
                            onChange={(e) => setCategory(e.target.value as "package" | "topup")}
                        >
                            <option value="package">package</option>
                            <option value="topup">top-up</option>
                        </select>
                    </div>
                </div>
                <Field id="adj-reason" label="Reason" value={reason} set={setReason} />
                <Button onClick={submit} disabled={busy}>Record adjustment</Button>
                {msg && <p className={`text-sm ${msg.ok ? "text-green-700" : "text-red-600"}`}>{msg.text}</p>}
            </CardContent>
        </Card>
    );
}

export function ManualTab() {
    return (
        <div className="space-y-6">
            <ManualFeeCard />
            <AdjustmentCard />
        </div>
    );
}
