"use client";

import { RefreshCw } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import { InvoicesTab } from "@/components/billing/InvoicesTab";
import { OrderReturn } from "@/components/billing/OrderReturn";
import { OverviewTab } from "@/components/billing/OverviewTab";
import { PaymentMethodsTab } from "@/components/billing/PaymentMethodsTab";
import { PlansTab } from "@/components/billing/PlansTab";
import { UsageTab } from "@/components/billing/UsageTab";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useBilling } from "@/context/BillingContext";
import { useAuth } from "@/lib/auth";
import { billingApi,type BillingInvoice } from "@/lib/billingApi";

const TABS = ["overview", "plans", "methods", "invoices", "usage"] as const;
type Tab = (typeof TABS)[number];

function BillingContent() {
    const router = useRouter();
    const params = useSearchParams();
    const { user, loading: authLoading } = useAuth();
    const { state, loading, refresh } = useBilling();
    // undefined: not checked yet, null: the backend has no invoices endpoint (slice 12).
    const [invoices, setInvoices] = useState<BillingInvoice[] | null | undefined>(undefined);
    const [refreshing, setRefreshing] = useState(false);
    const probed = useRef(false);

    useEffect(() => {
        if (authLoading || !user || probed.current) return;
        probed.current = true;
        billingApi
            .invoices()
            .then(setInvoices)
            .catch(() => setInvoices(null));
    }, [authLoading, user]);

    const requested = params.get("tab") as Tab | null;
    const tab: Tab = requested && TABS.includes(requested) && (requested !== "invoices" || invoices) ? requested : "overview";
    const orderId = params.get("order_id");
    const cancelled = params.get("checkout") === "cancelled";

    const goTo = useCallback(
        (next: string) => {
            const q = new URLSearchParams(params.toString());
            q.set("tab", next);
            router.replace(`/billing?${q.toString()}`);
        },
        [params, router],
    );

    const dismissOrder = useCallback(() => {
        const q = new URLSearchParams(params.toString());
        q.delete("order_id");
        q.delete("checkout");
        const s = q.toString();
        router.replace(s ? `/billing?${s}` : "/billing");
    }, [params, router]);

    const reload = async () => {
        setRefreshing(true);
        await refresh();
        setRefreshing(false);
    };

    return (
        <div className="container mx-auto space-y-6 p-6">
            <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
                <div>
                    <h1 className="mb-2 text-3xl font-bold">Billing</h1>
                    <p className="text-muted-foreground">Minutes, plans, payment methods and invoices for your organization.</p>
                </div>
                <Button variant="outline" onClick={reload} disabled={refreshing}>
                    <RefreshCw className={`mr-2 h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
                    Refresh
                </Button>
            </div>

            {/* Wait for auth: returning from checkout is a full page load, and polling
                before the API client has the token fails with 401. */}
            {orderId && !authLoading && user && (
                <OrderReturn
                    key={orderId}
                    orderId={orderId}
                    cancelled={cancelled}
                    onFinished={() => void refresh()}
                    onDismiss={dismissOrder}
                />
            )}

            {!state ? (
                loading ? (
                    <Skeleton className="h-64 rounded-lg" />
                ) : (
                    <p className="text-sm text-muted-foreground">Billing details are not available right now. Try refreshing.</p>
                )
            ) : (
                <Tabs value={tab} onValueChange={goTo}>
                    <TabsList>
                        <TabsTrigger value="overview">Overview</TabsTrigger>
                        <TabsTrigger value="plans">Plans</TabsTrigger>
                        <TabsTrigger value="methods">Payment methods</TabsTrigger>
                        {invoices && <TabsTrigger value="invoices">Invoices</TabsTrigger>}
                        <TabsTrigger value="usage">Usage</TabsTrigger>
                    </TabsList>
                    <TabsContent value="overview">
                        <OverviewTab state={state} refresh={refresh} onGoToPlans={() => goTo("plans")} />
                    </TabsContent>
                    <TabsContent value="plans">
                        <PlansTab state={state} refresh={refresh} />
                    </TabsContent>
                    <TabsContent value="methods">
                        <PaymentMethodsTab state={state} refresh={refresh} />
                    </TabsContent>
                    {invoices && (
                        <TabsContent value="invoices">
                            <InvoicesTab invoices={invoices} />
                        </TabsContent>
                    )}
                    <TabsContent value="usage">
                        <UsageTab />
                    </TabsContent>
                </Tabs>
            )}
        </div>
    );
}

export default function BillingPage() {
    return (
        <Suspense fallback={<Skeleton className="m-6 h-64 rounded-lg" />}>
            <BillingContent />
        </Suspense>
    );
}
