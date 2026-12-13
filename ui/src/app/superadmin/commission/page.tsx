"use client";

import { Loader2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuth } from "@/lib/auth";

import { ManualTab } from "./ManualTab";
import { RatesTab } from "./RatesTab";
import { StatementsTab } from "./StatementsTab";

function Content() {
    const { user, loading } = useAuth();
    const partner = useSearchParams().get("partner") ?? undefined;
    const isSuperAdmin = Boolean((user as { is_superuser?: boolean } | null)?.is_superuser);

    if (loading) {
        return (
            <main className="container mx-auto flex min-h-[400px] items-center justify-center px-4 py-8">
                <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </main>
        );
    }
    if (!isSuperAdmin) {
        return (
            <main className="container mx-auto px-4 py-8">
                <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-600">
                    Only super admins can manage commission.
                </div>
            </main>
        );
    }
    return (
        <main className="container mx-auto max-w-5xl px-4 py-8">
            <h1 className="mb-1 text-2xl font-semibold">Partner commission</h1>
            <p className="mb-6 text-sm text-muted-foreground">Statements, tiers, FX rates, manual fees and adjustments.</p>
            <Tabs defaultValue="statements">
                <TabsList>
                    <TabsTrigger value="statements">Statements</TabsTrigger>
                    <TabsTrigger value="rates">Tiers and FX</TabsTrigger>
                    <TabsTrigger value="manual">Fees and adjustments</TabsTrigger>
                </TabsList>
                <TabsContent value="statements" className="pt-4"><StatementsTab initialPartner={partner} /></TabsContent>
                <TabsContent value="rates" className="pt-4"><RatesTab /></TabsContent>
                <TabsContent value="manual" className="pt-4"><ManualTab /></TabsContent>
            </Tabs>
        </main>
    );
}

export default function SuperAdminCommissionPage() {
    return (
        <Suspense fallback={null}>
            <Content />
        </Suspense>
    );
}
