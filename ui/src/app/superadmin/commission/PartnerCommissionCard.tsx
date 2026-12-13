"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/lib/auth";
import { bpsToPct, commissionApi, currentPeriod, type Override, pctToBps, type Preview } from "@/lib/commissionApi";

/** Commission section of the super admin partner page: tier, fixed-rate override, link to statements. */
export function PartnerCommissionCard({ partnerId }: { partnerId: number }) {
    const { getAccessToken } = useAuth();
    const [preview, setPreview] = useState<Preview | null>(null);
    const [ov, setOv] = useState<Override | null>(null);
    const [pkg, setPkg] = useState("");
    const [top, setTop] = useState("");
    const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

    const load = useCallback(async () => {
        try {
            const t = await getAccessToken();
            const [o, p] = await Promise.all([commissionApi.override(t, partnerId), commissionApi.adminPreview(t, partnerId, currentPeriod())]);
            setOv(o);
            setPreview(p);
            setPkg(o.package_bps == null ? "" : String(o.package_bps / 100));
            setTop(o.topup_bps == null ? "" : String(o.topup_bps / 100));
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not load commission" });
        }
    }, [getAccessToken, partnerId]);

    useEffect(() => {
        void load();
    }, [load]);

    const save = async (body: Parameters<typeof commissionApi.saveOverride>[2]) => {
        setMsg(null);
        try {
            await commissionApi.saveOverride(await getAccessToken(), partnerId, body);
            setMsg({ ok: true, text: "Saved. Applies to months not yet closed." });
            void load();
        } catch (e) {
            setMsg({ ok: false, text: e instanceof Error ? e.message : "Could not save the override" });
        }
    };

    // An empty box clears that category (falls back to the tier); a filled one fixes it.
    const parse = (s: string) => (s.trim() === "" ? null : pctToBps(s));
    const submit = () => {
        const package_bps = parse(pkg);
        const topup_bps = parse(top);
        if ([package_bps, topup_bps].some((v) => v !== null && (Number.isNaN(v) || v < 0 || v > 10000))) {
            return setMsg({ ok: false, text: "Rates must be between 0 and 100." });
        }
        void save({ package_bps, topup_bps });
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>Commission</CardTitle>
                <CardDescription>
                    {preview
                        ? `This month: tier ${preview.tier_name} (${bpsToPct(preview.package_rate_bps)} packages, ${bpsToPct(preview.topup_rate_bps)} top-ups${preview.override_applied ? ", override" : ""}).`
                        : "Loading..."}
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
                <div className="flex flex-wrap items-end gap-3">
                    <div className="space-y-1.5">
                        <Label htmlFor="ov-pkg">Fixed package % (blank = tier)</Label>
                        <Input id="ov-pkg" className="w-32" value={pkg} onChange={(e) => setPkg(e.target.value)} />
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor="ov-top">Fixed top-up % (blank = tier)</Label>
                        <Input id="ov-top" className="w-32" value={top} onChange={(e) => setTop(e.target.value)} />
                    </div>
                    <Button onClick={submit} disabled={!ov}>Save override</Button>
                    <Button
                        variant="outline"
                        disabled={!ov}
                        onClick={() => {
                            const v = parse(pkg);
                            if (v === null || Number.isNaN(v)) return setMsg({ ok: false, text: "Enter one percentage in the package box." });
                            void save({ rate_bps: v });
                        }}
                    >
                        Use package % for both
                    </Button>
                </div>
                {msg && <p className={`text-sm ${msg.ok ? "text-green-700" : "text-red-600"}`}>{msg.text}</p>}
                <Link href={`/superadmin/commission?partner=${partnerId}`} className="text-sm text-blue-600 hover:underline">
                    View statements
                </Link>
            </CardContent>
        </Card>
    );
}
