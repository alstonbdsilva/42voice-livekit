"use client";

import { Loader2 } from "lucide-react";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuth } from "@/lib/auth";

import { CutoverTab } from "./CutoverTab";
import { OrgBillingTab } from "./OrgBillingTab";
import { PlansTab } from "./PlansTab";
import { SettingsTab } from "./SettingsTab";
import { WebhooksTab } from "./WebhooksTab";

export default function SuperAdminBillingPage() {
    const { user, loading } = useAuth();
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
                    Only super admins can manage billing.
                </div>
            </main>
        );
    }

    return (
        <main className="container mx-auto px-4 py-8">
            <h1 className="mb-1 text-2xl font-semibold">Billing Admin</h1>
            <p className="mb-6 text-sm text-muted-foreground">Plans and prices, regions, trial, flags, cutover, per-org billing and webhook operations.</p>
            <Tabs defaultValue="plans">
                <TabsList>
                    <TabsTrigger value="plans">Plans</TabsTrigger>
                    <TabsTrigger value="settings">Settings</TabsTrigger>
                    <TabsTrigger value="cutover">Cutover</TabsTrigger>
                    <TabsTrigger value="org">Org billing</TabsTrigger>
                    <TabsTrigger value="webhooks">Webhooks</TabsTrigger>
                </TabsList>
                <TabsContent value="plans" className="pt-4"><PlansTab /></TabsContent>
                <TabsContent value="settings" className="pt-4"><SettingsTab /></TabsContent>
                <TabsContent value="cutover" className="pt-4"><CutoverTab /></TabsContent>
                <TabsContent value="org" className="pt-4"><OrgBillingTab /></TabsContent>
                <TabsContent value="webhooks" className="pt-4"><WebhooksTab /></TabsContent>
            </Tabs>
        </main>
    );
}
