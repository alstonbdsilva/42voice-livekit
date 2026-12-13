"use client";

import { ArrowLeft, Loader2 } from "lucide-react";
import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";

import { LinesTable, StatementSummary, TotalsTable } from "@/app/partner/commission/StatementView";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/lib/auth";
import { commissionApi, type StatementDetail } from "@/lib/commissionApi";

export default function AdminStatementPage({ params }: { params: Promise<{ id: string }> }) {
    const id = parseInt(use(params).id, 10);
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const [st, setSt] = useState<StatementDetail | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [paying, setPaying] = useState(false);
    const [ref, setRef] = useState("");
    const [note, setNote] = useState("");
    const [payError, setPayError] = useState<string | null>(null);

    const load = useCallback(async () => {
        try {
            setSt(await commissionApi.adminStatement(await getAccessToken(), id));
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not load the statement");
        }
    }, [getAccessToken, id]);

    useEffect(() => {
        if (authLoading || !user || isNaN(id)) return;
        void load();
    }, [authLoading, user, id, load]);

    const markPaid = async () => {
        setPayError(null);
        try {
            await commissionApi.markPaid(await getAccessToken(), id, {
                paid_reference: ref.trim(),
                ...(note.trim() ? { paid_note: note.trim() } : {}),
            });
            setPaying(false);
            void load();
        } catch (e) {
            setPayError(e instanceof Error ? e.message : "Could not mark as paid");
        }
    };

    return (
        <main className="container mx-auto max-w-5xl space-y-6 px-4 py-8">
            <Link href="/superadmin/commission" className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
                <ArrowLeft className="mr-1.5 h-4 w-4" /> Commission
            </Link>
            {error && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">{error}</div>}
            {!st && !error && <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />}
            {st && (
                <>
                    <div className="flex items-center justify-between">
                        <h1 className="text-2xl font-semibold">Partner #{st.partner_org_id} - {st.period}</h1>
                        {st.status === "closed" && <Button onClick={() => setPaying(true)}>Mark paid</Button>}
                    </div>
                    <Card>
                        <CardContent className="space-y-4 pt-6">
                            <StatementSummary s={st} />
                            <TotalsTable totals={st.totals} />
                            {st.fx_rates && Object.keys(st.fx_rates).length > 0 && (
                                <p className="text-xs text-muted-foreground">
                                    FX used: {Object.entries(st.fx_rates).map(([c, r]) => `${c} ${r}`).join(", ")}
                                </p>
                            )}
                        </CardContent>
                    </Card>
                    <Card>
                        <CardHeader><CardTitle>Lines</CardTitle></CardHeader>
                        <CardContent><LinesTable lines={st.lines} /></CardContent>
                    </Card>

                    <Dialog open={paying} onOpenChange={setPaying}>
                        <DialogContent>
                            <DialogHeader><DialogTitle>Mark {st.period} as paid</DialogTitle></DialogHeader>
                            <div className="space-y-3">
                                <div className="space-y-1.5">
                                    <Label htmlFor="paid-ref">Payment reference (required)</Label>
                                    <Input id="paid-ref" value={ref} onChange={(e) => setRef(e.target.value)} />
                                </div>
                                <div className="space-y-1.5">
                                    <Label htmlFor="paid-note">Note</Label>
                                    <Input id="paid-note" value={note} onChange={(e) => setNote(e.target.value)} />
                                </div>
                                {payError && <p className="text-sm text-red-600">{payError}</p>}
                            </div>
                            <DialogFooter>
                                <Button variant="outline" onClick={() => setPaying(false)}>Cancel</Button>
                                <Button onClick={markPaid} disabled={!ref.trim()}>Mark paid</Button>
                            </DialogFooter>
                        </DialogContent>
                    </Dialog>
                </>
            )}
        </main>
    );
}
