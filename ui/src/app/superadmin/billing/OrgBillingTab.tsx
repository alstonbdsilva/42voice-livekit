"use client";

import { Loader2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
    adjustApiV1BillingAdminOrgsOrgIdAdjustPost,
    extendTrialApiV1BillingAdminOrgsOrgIdExtendTrialPost,
    orgViewApiV1BillingAdminOrgsOrgIdGet,
} from "@/client/sdk.gen";
import type { BillingAdminOrgView } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { ConfirmDialog, errText, fmtDate, toMajor, unwrap, useBillingAdmin } from "./shared";

export function OrgBillingTab() {
    const { headers } = useBillingAdmin();
    const [orgInput, setOrgInput] = useState("");
    const [orgId, setOrgId] = useState<number | null>(null);
    const [view, setView] = useState<BillingAdminOrgView | null>(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const [action, setAction] = useState<"adjust" | "trial" | null>(null);
    const [minutes, setMinutes] = useState("");
    const [remove, setRemove] = useState(false);
    const [expires, setExpires] = useState("");
    const [days, setDays] = useState("");
    const [idemKey, setIdemKey] = useState("");

    const load = async (id: number) => {
        setLoading(true);
        setError(null);
        try {
            setView(unwrap(await orgViewApiV1BillingAdminOrgsOrgIdGet({ path: { org_id: id }, headers: await headers() }), "Failed to load org billing"));
            setOrgId(id);
        } catch (e) {
            setView(null);
            setError(errText(e, "Failed to load org billing"));
        } finally {
            setLoading(false);
        }
    };

    const lookup = () => {
        const id = parseInt(orgInput, 10);
        if (!Number.isInteger(id) || id <= 0) return setError("Enter a numeric organization id");
        load(id);
    };

    const openAction = (a: "adjust" | "trial") => {
        setMinutes("");
        setRemove(false);
        setExpires("");
        setDays("");
        setIdemKey(crypto.randomUUID()); // one key per open dialog, so a double-click or retry cannot grant twice
        setAction(a);
    };

    const submitAdjust = async (reason: string) => {
        const m = Number(minutes);
        if (!Number.isFinite(m) || m <= 0) return "Minutes must be a number above zero";
        try {
            const res = unwrap(
                await adjustApiV1BillingAdminOrgsOrgIdAdjustPost({
                    path: { org_id: orgId! },
                    body: { minutes: remove ? -m : m, expires_at: !remove && expires ? new Date(expires).toISOString() : null, reason, idempotency_key: idemKey },
                    headers: await headers(),
                }),
                "Adjustment failed",
            );
            toast.success(res.applied ? `${remove ? "Removed" : "Granted"} ${m} minutes` : "Already applied (same request was sent before)");
            load(orgId!);
            return null;
        } catch (e) {
            return errText(e, "Adjustment failed");
        }
    };

    const submitTrial = async (reason: string) => {
        const d = days ? Number(days) : null;
        const m = minutes ? Number(minutes) : null;
        if ((d !== null && (!Number.isInteger(d) || d <= 0)) || (m !== null && (!Number.isFinite(m) || m <= 0)))
            return "Days must be a positive whole number and minutes a positive number";
        try {
            unwrap(
                await extendTrialApiV1BillingAdminOrgsOrgIdExtendTrialPost({
                    path: { org_id: orgId! },
                    body: { days: d, minutes: m, reason, idempotency_key: idemKey },
                    headers: await headers(),
                }),
                "Could not extend the trial",
            );
            toast.success("Trial extended");
            load(orgId!);
            return null;
        } catch (e) {
            return errText(e, "Could not extend the trial");
        }
    };

    const st = view?.state;
    const acct = view?.account;

    return (
        <div className="space-y-6">
            <div className="flex items-end gap-2">
                <div className="space-y-1.5">
                    <Label htmlFor="org-id">Organization id</Label>
                    <Input
                        id="org-id"
                        className="w-40"
                        inputMode="numeric"
                        value={orgInput}
                        onChange={(e) => setOrgInput(e.target.value)}
                        onKeyDown={(e) => e.key === "Enter" && lookup()}
                    />
                </div>
                <Button onClick={lookup} disabled={loading}>
                    {loading && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}Load
                </Button>
            </div>
            {error && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">{error}</div>}

            {view && st && acct && (
                <>
                    <Card>
                        <CardHeader>
                            <CardTitle className="text-base">
                                Org #{orgId}
                            </CardTitle>
                        </CardHeader>
                        <CardContent className="space-y-4 text-sm">
                            <dl className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
                                <Row k="Status" v={<span className="font-medium uppercase">{st.status}</span>} />
                                <Row k="Has paid" v={st.has_paid ? "Yes" : "No"} />
                                <Row k="Minutes available" v={st.available} />
                                <Row k="Minutes held" v={st.held} />
                                <Row k="Next expiry" v={fmtDate(st.next_expiry)} />
                                <Row k="Currency / country" v={`${acct.currency ?? "—"} / ${acct.country ?? "—"}`} />
                                <Row k="Entity" v={acct.entity ?? "—"} />
                                <Row k="Account status" v={acct.status ?? "—"} />
                                <Row k="Ledger since" v={fmtDate(acct.ledger_since)} />
                                <Row
                                    k="Trial"
                                    v={acct.trial_ends_at ? `ends ${fmtDate(acct.trial_ends_at)}` : acct.trial_denied_reason ? `denied: ${acct.trial_denied_reason}` : "None"}
                                />
                                <Row
                                    k="Subscription"
                                    v={view.subscription ? `${view.subscription.status}, renews ${fmtDate(view.subscription.current_period_end)}` : "None"}
                                />
                            </dl>
                            <div className="flex gap-2">
                                <Button size="sm" onClick={() => openAction("adjust")}>
                                    Grant minutes
                                </Button>
                                <Button size="sm" variant="outline" onClick={() => openAction("trial")}>
                                    Extend trial
                                </Button>
                            </div>
                        </CardContent>
                    </Card>

                    <Card>
                        <CardHeader>
                            <CardTitle className="text-base">Lots</CardTitle>
                        </CardHeader>
                        <CardContent>
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>Source</TableHead>
                                        <TableHead className="text-right">Granted</TableHead>
                                        <TableHead className="text-right">Remaining</TableHead>
                                        <TableHead>Expires</TableHead>
                                        <TableHead>Revoked</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {view.lots.length === 0 && (
                                        <TableRow>
                                            <TableCell colSpan={5} className="text-center text-muted-foreground">No lots</TableCell>
                                        </TableRow>
                                    )}
                                    {view.lots.map((l) => (
                                        <TableRow key={l.id}>
                                            <TableCell>{l.source}</TableCell>
                                            <TableCell className="text-right">{l.amount}</TableCell>
                                            <TableCell className="text-right">{l.remaining}</TableCell>
                                            <TableCell>{fmtDate(l.expires_at)}</TableCell>
                                            <TableCell>{l.revoked_at ? fmtDate(l.revoked_at) : ""}</TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        </CardContent>
                    </Card>

                    <Card>
                        <CardHeader>
                            <CardTitle className="text-base">Ledger (last 50)</CardTitle>
                        </CardHeader>
                        <CardContent>
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>When</TableHead>
                                        <TableHead>Kind</TableHead>
                                        <TableHead className="text-right">Minutes</TableHead>
                                        <TableHead>Memo</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {view.ledger.length === 0 && (
                                        <TableRow>
                                            <TableCell colSpan={4} className="text-center text-muted-foreground">No entries</TableCell>
                                        </TableRow>
                                    )}
                                    {view.ledger.map((e) => (
                                        <TableRow key={e.id}>
                                            <TableCell>{fmtDate(e.created_at)}</TableCell>
                                            <TableCell>{e.kind}</TableCell>
                                            <TableCell className={`text-right ${e.minutes_delta < 0 ? "text-red-600" : "text-emerald-700"}`}>
                                                {e.minutes_delta > 0 ? "+" : ""}
                                                {e.minutes_delta}
                                            </TableCell>
                                            <TableCell className="max-w-xs truncate">{e.memo ?? ""}</TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        </CardContent>
                    </Card>

                    <Card>
                        <CardHeader>
                            <CardTitle className="text-base">Payments</CardTitle>
                        </CardHeader>
                        <CardContent>
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>When</TableHead>
                                        <TableHead>Kind</TableHead>
                                        <TableHead className="text-right">Amount</TableHead>
                                        <TableHead className="text-right">Refunded</TableHead>
                                        <TableHead>Status</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {view.payments.length === 0 && (
                                        <TableRow>
                                            <TableCell colSpan={5} className="text-center text-muted-foreground">No payments</TableCell>
                                        </TableRow>
                                    )}
                                    {view.payments.map((p) => (
                                        <TableRow key={p.id}>
                                            <TableCell>{fmtDate(p.created_at)}</TableCell>
                                            <TableCell>{p.kind}</TableCell>
                                            <TableCell className="text-right">{toMajor(p.amount_minor)} {p.currency}</TableCell>
                                            <TableCell className="text-right">{p.refunded_minor ? `${toMajor(p.refunded_minor)} ${p.currency}` : ""}</TableCell>
                                            <TableCell>{p.status}</TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        </CardContent>
                    </Card>
                </>
            )}

            <ConfirmDialog
                open={action === "adjust"}
                onClose={() => setAction(null)}
                reason
                title={remove ? "Remove minutes" : "Grant minutes"}
                confirmLabel="Apply"
                description={
                    <>
                        <p>Grants a new lot of minutes, or removes minutes from the earliest-expiring lots (not minutes held for live calls). This changes what the customer can run and is recorded in the audit log.</p>
                        <div className="flex gap-2">
                            <Button size="sm" variant={remove ? "outline" : "default"} onClick={() => setRemove(false)}>Grant</Button>
                            <Button size="sm" variant={remove ? "default" : "outline"} onClick={() => setRemove(true)}>Remove</Button>
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="adj-min">{remove ? "Minutes to remove" : "Minutes to grant"}</Label>
                            <Input id="adj-min" inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="adj-exp">Expires (optional, grants only)</Label>
                            <Input id="adj-exp" type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
                        </div>
                    </>
                }
                onConfirm={submitAdjust}
            />
            <ConfirmDialog
                open={action === "trial"}
                onClose={() => setAction(null)}
                reason
                title="Extend trial"
                confirmLabel="Extend"
                description={
                    <>
                        <p>Extends the trial and grants trial minutes. Leave a field blank to use the platform trial default (Settings tab).</p>
                        <div className="space-y-1.5">
                            <Label htmlFor="tr-days">Extra days</Label>
                            <Input id="tr-days" inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} />
                        </div>
                        <div className="space-y-1.5">
                            <Label htmlFor="tr-min">Extra minutes</Label>
                            <Input id="tr-min" inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
                        </div>
                    </>
                }
                onConfirm={submitTrial}
            />
        </div>
    );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
    return (
        <div className="flex justify-between gap-4 border-b border-zinc-100 pb-1 dark:border-zinc-800">
            <dt className="text-muted-foreground">{k}</dt>
            <dd>{v}</dd>
        </div>
    );
}
