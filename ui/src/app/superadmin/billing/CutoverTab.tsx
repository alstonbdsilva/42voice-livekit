"use client";

import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
    invariantsApiV1BillingAdminInvariantsGet,
    startLedgerApiV1BillingAdminCutoverStartLedgerPost,
} from "@/client/sdk.gen";
import type { BillingAdminCutoverResult, BillingAdminInvariants } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

import { ConfirmDialog, errText, unwrap, useBillingAdmin } from "./shared";

export const CUTOVER_PHRASE = "start ledger at zero";

const CHECK_LABELS: Record<string, string> = {
    B: "B: ledger entries balance per transaction",
    C: "C: lot balances match their ledger entries",
    D: "D: no negative balances",
    E: "E: no holds stuck longer than an hour",
};

export function CutoverTab() {
    const { headers } = useBillingAdmin();
    const [confirming, setConfirming] = useState(false);
    const [result, setResult] = useState<BillingAdminCutoverResult | null>(null);
    const [checks, setChecks] = useState<BillingAdminInvariants | null>(null);
    const [checking, setChecking] = useState(false);

    const runChecks = async () => {
        setChecking(true);
        try {
            setChecks(unwrap(await invariantsApiV1BillingAdminInvariantsGet({ headers: await headers() }), "Invariant check failed"));
        } catch (e) {
            toast.error(errText(e, "Invariant check failed"));
        } finally {
            setChecking(false);
        }
    };

    return (
        <div className="space-y-6">
            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Start ledger at zero</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                    <p className="text-muted-foreground">
                        Creates a billing account for every organization with a zero balance and marks all old paid plan purchases as
                        legacy test data. Nothing is deleted. It can be run again safely, but run it together with turning
                        <span className="font-medium"> Ledger reads </span> on (Settings tab).
                    </p>
                    <p className="text-muted-foreground">
                        Existing orgs get no trial and no minutes, so once <span className="font-medium">Read-only enforced</span> is on
                        they cannot run anything until they buy a plan or you grant minutes.
                    </p>
                    <Button variant="destructive" onClick={() => setConfirming(true)}>
                        Start ledger at zero
                    </Button>
                    {result && (
                        <p className="rounded-md bg-emerald-50 p-3 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300">
                            Done: {result.accounts_stamped} accounts stamped, {result.purchases_marked_legacy} purchases marked legacy.
                        </p>
                    )}
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle className="text-base">Ledger invariants</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                    <Button variant="outline" onClick={runChecks} disabled={checking}>
                        {checking && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}Run checks
                    </Button>
                    {checks && (
                        <p className={`text-sm font-medium ${checks.clean ? "text-emerald-700" : "text-red-600"}`}>
                            {checks.clean ? "All checks clean" : "Problems found"}
                        </p>
                    )}
                    {checks && (
                        <ul className="space-y-2 text-sm">
                            {Object.entries(checks.checks)
                                .sort(([a], [b]) => a.localeCompare(b))
                                .map(([name, refs]) => (
                                    <li key={name}>
                                        <div className="flex items-center gap-2">
                                            {refs.length === 0 ? (
                                                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                                            ) : (
                                                <XCircle className="h-4 w-4 text-red-600" />
                                            )}
                                            <span>{CHECK_LABELS[name] ?? name}</span>
                                            <span className="text-muted-foreground">{refs.length === 0 ? "clean" : `${refs.length} problem(s)`}</span>
                                        </div>
                                        {refs.length > 0 && (
                                            <pre className="mt-1 max-h-40 overflow-auto rounded-md bg-zinc-100 p-2 text-xs dark:bg-zinc-900">
                                                {refs.join("\n")}
                                            </pre>
                                        )}
                                    </li>
                                ))}
                        </ul>
                    )}
                </CardContent>
            </Card>

            <ConfirmDialog
                open={confirming}
                onClose={() => setConfirming(false)}
                destructive
                title="Start the ledger at zero?"
                description={
                    <ul className="list-disc space-y-1 pl-5">
                        <li>Every organization is reset to a zero minute balance. Old paid purchases are marked legacy and stop counting.</li>
                        <li>Orgs lose access to billable actions until they buy a plan or are granted minutes.</li>
                        <li>This is intended for the one-time cutover, with Ledger reads turned on in the same maintenance window.</li>
                    </ul>
                }
                phrase={CUTOVER_PHRASE}
                confirmLabel="Start ledger at zero"
                onConfirm={async () => {
                    try {
                        const res = await startLedgerApiV1BillingAdminCutoverStartLedgerPost({ headers: await headers() });
                        setResult(unwrap(res, "Cutover failed"));
                        toast.success("Ledger started at zero");
                        runChecks();
                        return null;
                    } catch (e) {
                        return errText(e, "Cutover failed");
                    }
                }}
            />
        </div>
    );
}
