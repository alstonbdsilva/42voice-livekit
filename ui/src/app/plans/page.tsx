"use client";

import { CalendarClock, Check, Clock, Download, Eye, Infinity as InfinityIcon, Loader2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import {
    ConfirmingPayment,
    PaymentNotConfirmed,
    PaymentSuccess,
    PurchaseDetailsDialog,
    StateBadge,
} from "@/components/plans/PurchaseViews";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useAuth } from "@/lib/auth";
import { plansApi, type Purchase, redirectToCheckout, type SalePlan, type Wallet } from "@/lib/plansApi";
import { formatDate, formatMinutes, usd, usdPerMinute } from "@/lib/plansFormat";

type Confirmation = "none" | "confirming" | "paid" | "failed";

export default function PlansPage() {
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const [plans, setPlans] = useState<SalePlan[]>([]);
    const [stripeReady, setStripeReady] = useState(true);
    const [wallet, setWallet] = useState<Wallet | null>(null);
    const [loading, setLoading] = useState(true);
    const [buying, setBuying] = useState<number | null>(null);

    const [confirmation, setConfirmation] = useState<Confirmation>("none");
    const [justPaid, setJustPaid] = useState<Purchase | null>(null);
    const [viewing, setViewing] = useState<Purchase | null>(null);
    const [downloadingId, setDownloadingId] = useState<number | null>(null);
    const sessionRef = useRef<string | null>(null);
    const started = useRef(false);

    const load = useCallback(async () => {
        const token = await getAccessToken();
        const [list, mine] = await Promise.all([plansApi.listForSale(token), plansApi.myWallet(token)]);
        setPlans(list.plans);
        setStripeReady(list.stripe_configured);
        setWallet(mine);
    }, [getAccessToken]);

    const confirmPayment = useCallback(
        async (sessionId: string) => {
            setConfirmation("confirming");
            try {
                const result = await plansApi.confirm(await getAccessToken(), sessionId);
                setWallet(result);
                if (result.purchase && result.purchase.status === "paid") {
                    setJustPaid(result.purchase);
                    setConfirmation("paid");
                } else {
                    setConfirmation("failed");
                }
            } catch {
                setConfirmation("failed");
            }
        },
        [getAccessToken],
    );

    useEffect(() => {
        if (authLoading || !user || started.current) return;
        started.current = true;
        (async () => {
            try {
                // Back from Stripe: confirm the payment before showing the balance.
                const params = new URLSearchParams(window.location.search);
                const sessionId = params.get("session_id");
                if (params.get("checkout") === "success" && sessionId) {
                    sessionRef.current = sessionId;
                    await confirmPayment(sessionId);
                } else if (params.get("checkout") === "cancelled") {
                    toast.info("Payment cancelled. You have not been charged.");
                }
                if (params.has("checkout")) window.history.replaceState({}, "", "/plans");
                await load();
            } catch (err) {
                toast.error(err instanceof Error ? err.message : "Failed to load plans");
            } finally {
                setLoading(false);
            }
        })();
    }, [authLoading, user, load, confirmPayment]);

    const buy = async (plan: SalePlan) => {
        setBuying(plan.id);
        try {
            const { checkout_url } = await plansApi.checkout(await getAccessToken(), plan.id);
            redirectToCheckout(checkout_url);
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Could not start the payment");
            setBuying(null);
        }
    };

    const download = async (purchase: Purchase) => {
        setDownloadingId(purchase.id);
        try {
            await plansApi.downloadInvoice(await getAccessToken(), purchase);
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Could not download the invoice");
        } finally {
            setDownloadingId(null);
        }
    };

    if (loading) {
        return (
            <div className="container mx-auto flex justify-center p-12">
                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
        );
    }

    const unlimited = wallet?.unlimited ?? false;
    const remaining = wallet?.minutes_remaining ?? 0;
    const bought = wallet?.has_purchased ?? false;
    const purchases = wallet?.purchases ?? [];

    return (
        <div className="container mx-auto space-y-6 p-6">
            <div>
                <h1 className="text-3xl font-bold">Plans</h1>
                <p className="text-muted-foreground">
                    {unlimited
                        ? "Your account is not limited by minutes."
                        : "Buy call minutes for your voice agents. Prices are in USD."}
                </p>
            </div>

            {confirmation === "confirming" && <ConfirmingPayment />}
            {confirmation === "failed" && (
                <PaymentNotConfirmed
                    onRetry={async () => {
                        if (sessionRef.current) await confirmPayment(sessionRef.current);
                        await load();
                    }}
                />
            )}
            {confirmation === "paid" && justPaid && (
                <PaymentSuccess
                    purchase={justPaid}
                    minutesLeft={remaining}
                    downloading={downloadingId === justPaid.id}
                    onDownload={() => download(justPaid)}
                    onView={() => setViewing(justPaid)}
                    onClose={() => setConfirmation("none")}
                />
            )}

            <Card>
                <CardHeader className="pb-2">
                    <CardDescription>Your minutes</CardDescription>
                    <CardTitle className="flex items-center gap-2 text-3xl">
                        {unlimited ? (
                            <>
                                <InfinityIcon className="h-7 w-7 text-emerald-600" />
                                Unlimited
                            </>
                        ) : (
                            <>
                                <Clock className="h-6 w-6 text-muted-foreground" />
                                {formatMinutes(remaining)}
                                <span className="text-base font-normal text-muted-foreground">minutes left</span>
                            </>
                        )}
                    </CardTitle>
                </CardHeader>
                <CardContent className="text-sm text-muted-foreground">
                    {unlimited ? (
                        "Super admins can run calls without buying a plan."
                    ) : remaining > 0 ? (
                        <span className="flex items-center gap-1.5">
                            <CalendarClock className="h-4 w-4" />
                            Next minutes expire on {formatDate(wallet?.next_expiry)}.
                        </span>
                    ) : bought ? (
                        <span className="text-destructive">
                            You have used all your minutes or they have expired. Buy a plan below to keep calling.
                        </span>
                    ) : wallet?.plan_required ? (
                        <span className="text-destructive">
                            You need a plan before you can make calls. Buy one below to start.
                        </span>
                    ) : (
                        "You have not bought a plan yet."
                    )}
                </CardContent>
            </Card>

            {!unlimited && !stripeReady && (
                <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
                    Online payments are not set up yet, so plans cannot be bought right now.
                </div>
            )}

            {!unlimited &&
                (plans.length === 0 ? (
                    <div className="rounded-lg border border-dashed p-10 text-center text-muted-foreground">
                        No plans are available right now.
                    </div>
                ) : (
                    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                        {plans.map((plan) => (
                            <Card key={plan.id} className="flex flex-col">
                                <CardHeader>
                                    <CardTitle>{plan.name}</CardTitle>
                                    {plan.description && <CardDescription>{plan.description}</CardDescription>}
                                </CardHeader>
                                <CardContent className="flex flex-1 flex-col justify-between gap-4">
                                    <div>
                                        <div className="text-4xl font-bold">{usd(plan.price_usd)}</div>
                                        <div className="text-sm text-muted-foreground">
                                            {usdPerMinute(plan.price_per_minute_usd)} per minute
                                        </div>
                                        <ul className="mt-4 space-y-2 text-sm">
                                            <li className="flex items-center gap-2">
                                                <Check className="h-4 w-4 text-green-600" />
                                                {plan.minutes.toLocaleString()} call minutes
                                            </li>
                                            <li className="flex items-center gap-2">
                                                <Check className="h-4 w-4 text-green-600" />
                                                Valid for {plan.validity_days} days
                                            </li>
                                        </ul>
                                    </div>
                                    <Button onClick={() => buy(plan)} disabled={!stripeReady || buying !== null}>
                                        {buying === plan.id && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                                        {buying === plan.id ? "Opening checkout..." : "Buy plan"}
                                    </Button>
                                </CardContent>
                            </Card>
                        ))}
                    </div>
                ))}

            {purchases.length > 0 && (
                <Card>
                    <CardHeader>
                        <CardTitle>Purchase history</CardTitle>
                        <CardDescription>Every payment, with its invoice.</CardDescription>
                    </CardHeader>
                    <CardContent>
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead>Invoice</TableHead>
                                    <TableHead>Plan</TableHead>
                                    <TableHead>Paid on</TableHead>
                                    <TableHead>Minutes left</TableHead>
                                    <TableHead>Expires</TableHead>
                                    <TableHead>Status</TableHead>
                                    <TableHead className="text-right">Amount</TableHead>
                                    <TableHead className="text-right">Actions</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {purchases.map((p) => (
                                    <TableRow key={p.id}>
                                        <TableCell className="font-mono text-xs">{p.invoice_number ?? `#${p.id}`}</TableCell>
                                        <TableCell className="font-medium">{p.plan_name}</TableCell>
                                        <TableCell>{formatDate(p.paid_at)}</TableCell>
                                        <TableCell>
                                            {formatMinutes(p.minutes_remaining)} / {formatMinutes(p.minutes)}
                                        </TableCell>
                                        <TableCell>{formatDate(p.expires_at)}</TableCell>
                                        <TableCell>
                                            <StateBadge purchase={p} />
                                        </TableCell>
                                        <TableCell className="text-right">{usd(p.amount_paid_usd)}</TableCell>
                                        <TableCell className="space-x-2 whitespace-nowrap text-right">
                                            <Button variant="outline" size="sm" onClick={() => setViewing(p)}>
                                                <Eye className="mr-1.5 h-3.5 w-3.5" />
                                                View
                                            </Button>
                                            <Button
                                                variant="outline"
                                                size="icon"
                                                aria-label={`Download invoice ${p.invoice_number ?? p.id}`}
                                                disabled={downloadingId === p.id}
                                                onClick={() => download(p)}
                                            >
                                                {downloadingId === p.id ? (
                                                    <Loader2 className="h-4 w-4 animate-spin" />
                                                ) : (
                                                    <Download className="h-4 w-4" />
                                                )}
                                            </Button>
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    </CardContent>
                </Card>
            )}

            {viewing && (
                <PurchaseDetailsDialog
                    purchase={viewing}
                    downloading={downloadingId === viewing.id}
                    onDownload={() => download(viewing)}
                    onClose={() => setViewing(null)}
                />
            )}
        </div>
    );
}
