"use client";

import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/lib/auth";
import { commissionApi, pctToBps } from "@/lib/commissionApi";

type TierRow = { name: string; min: string; pkg: string; top: string };
type FxRow = { cur: string; rate: string };

const Msg = ({ m }: { m: { ok: boolean; text: string } | null }) =>
    m ? <p className={`text-sm ${m.ok ? "text-green-700" : "text-red-600"}`}>{m.text}</p> : null;

function TiersCard() {
    const { getAccessToken } = useAuth();
    const [rows, setRows] = useState<TierRow[]>([]);
    const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

    useEffect(() => {
        (async () => {
            try {
                const r = await commissionApi.tiers(await getAccessToken());
                setRows(
                    r.tiers.map((t) => ({
                        name: t.name,
                        min: (t.min_gbp_minor / 100).toString(),
                        pkg: (t.package_bps / 100).toString(),
                        top: (t.topup_bps / 100).toString(),
                    })),
                );
            } catch (e) {
                setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not load tiers" });
            }
        })();
    }, [getAccessToken]);

    const set = (i: number, k: keyof TierRow, v: string) => setRows((r) => r.map((x, j) => (j === i ? { ...x, [k]: v } : x)));

    const save = async () => {
        const tiers = rows.map((r) => ({
            name: r.name.trim(),
            min_gbp_minor: Math.round(parseFloat(r.min) * 100),
            package_bps: pctToBps(r.pkg),
            topup_bps: pctToBps(r.top),
        }));
        if (tiers.some((t) => !t.name || [t.min_gbp_minor, t.package_bps, t.topup_bps].some(Number.isNaN))) {
            return setMsg({ ok: false, text: "Fill in every field with a number." });
        }
        try {
            await commissionApi.saveTiers(await getAccessToken(), tiers);
            setMsg({ ok: true, text: "Tiers saved. They apply to months not yet closed." });
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not save tiers" });
        }
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>Tiers</CardTitle>
                <CardDescription>
                    Threshold is the month&apos;s revenue (GBP, net of tax) from which the tier applies. The first must be 0 and thresholds must
                    ascend. Rates are percentages.
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
                <div className="grid grid-cols-[1fr_1fr_1fr_1fr_auto] gap-2 text-xs text-muted-foreground">
                    <span>Name</span><span>From (GBP)</span><span>Package %</span><span>Top-up %</span><span />
                </div>
                {rows.map((r, i) => (
                    <div key={i} className="grid grid-cols-[1fr_1fr_1fr_1fr_auto] gap-2">
                        <Input aria-label="Tier name" value={r.name} onChange={(e) => set(i, "name", e.target.value)} />
                        <Input aria-label="From GBP" value={r.min} onChange={(e) => set(i, "min", e.target.value)} />
                        <Input aria-label="Package percent" value={r.pkg} onChange={(e) => set(i, "pkg", e.target.value)} />
                        <Input aria-label="Top-up percent" value={r.top} onChange={(e) => set(i, "top", e.target.value)} />
                        <Button variant="ghost" size="icon" aria-label="Remove tier" onClick={() => setRows((x) => x.filter((_, j) => j !== i))}>
                            <Trash2 className="h-4 w-4" />
                        </Button>
                    </div>
                ))}
                <div className="flex gap-2">
                    <Button variant="outline" onClick={() => setRows((x) => [...x, { name: "", min: "", pkg: "", top: "" }])}>
                        <Plus className="mr-1.5 h-4 w-4" /> Add tier
                    </Button>
                    <Button onClick={save}>Save tiers</Button>
                </div>
                <Msg m={msg} />
            </CardContent>
        </Card>
    );
}

function FxCard() {
    const { getAccessToken } = useAuth();
    const [rows, setRows] = useState<FxRow[]>([]);
    const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

    useEffect(() => {
        (async () => {
            try {
                const r = await commissionApi.fxRates(await getAccessToken());
                setRows(Object.entries(r.rates).map(([cur, rate]) => ({ cur, rate })));
            } catch (e) {
                setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not load FX rates" });
            }
        })();
    }, [getAccessToken]);

    const set = (i: number, k: keyof FxRow, v: string) => setRows((r) => r.map((x, j) => (j === i ? { ...x, [k]: v } : x)));

    const save = async () => {
        const rates: Record<string, number> = {};
        for (const r of rows) {
            const cur = r.cur.trim().toUpperCase();
            const n = parseFloat(r.rate);
            if (!/^[A-Z]{3}$/.test(cur) || cur === "GBP" || !(n > 0)) {
                return setMsg({ ok: false, text: "Each row needs a 3-letter currency (not GBP) and a rate above 0." });
            }
            rates[cur] = n;
        }
        try {
            await commissionApi.saveFxRates(await getAccessToken(), rates);
            setMsg({ ok: true, text: "FX rates saved (the whole list was replaced)." });
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not save FX rates" });
        }
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>FX rates</CardTitle>
                <CardDescription>
                    GBP per 1 unit of the currency (for example USD 0.79). Used only to work out which tier a month&apos;s revenue qualifies
                    for; commission is still paid in the payment&apos;s own currency.
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
                {rows.map((r, i) => (
                    <div key={i} className="flex gap-2">
                        <Input aria-label="Currency" className="w-24" value={r.cur} onChange={(e) => set(i, "cur", e.target.value)} />
                        <Input aria-label="Rate in GBP" className="w-32" value={r.rate} onChange={(e) => set(i, "rate", e.target.value)} />
                        <Button variant="ghost" size="icon" aria-label="Remove rate" onClick={() => setRows((x) => x.filter((_, j) => j !== i))}>
                            <Trash2 className="h-4 w-4" />
                        </Button>
                    </div>
                ))}
                <div className="flex gap-2">
                    <Button variant="outline" onClick={() => setRows((x) => [...x, { cur: "", rate: "" }])}>
                        <Plus className="mr-1.5 h-4 w-4" /> Add currency
                    </Button>
                    <Button onClick={save}>Save rates</Button>
                </div>
                <Msg m={msg} />
            </CardContent>
        </Card>
    );
}

function TrialCapCard() {
    const { getAccessToken } = useAuth();
    const [val, setVal] = useState("");
    const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

    useEffect(() => {
        (async () => {
            try {
                setVal(String((await commissionApi.trialCap(await getAccessToken())).value));
            } catch (e) {
                setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not load the trial cap" });
            }
        })();
    }, [getAccessToken]);

    const save = async () => {
        const n = parseInt(val, 10);
        if (isNaN(n) || n < 0) return setMsg({ ok: false, text: "Enter a whole number, 0 or more." });
        try {
            await commissionApi.saveTrialCap(await getAccessToken(), n);
            setMsg({ ok: true, text: "Saved." });
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not save the trial cap" });
        }
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>Partner trial cap</CardTitle>
                <CardDescription>How many trial clients one partner can create in 30 days. Further clients start with no trial.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
                <div className="flex gap-2">
                    <Input aria-label="Trial cap" className="w-24" value={val} onChange={(e) => setVal(e.target.value)} />
                    <Button onClick={save}>Save</Button>
                </div>
                <Msg m={msg} />
            </CardContent>
        </Card>
    );
}

export function RatesTab() {
    return (
        <div className="space-y-6">
            <TiersCard />
            <FxCard />
            <TrialCapCard />
        </div>
    );
}
