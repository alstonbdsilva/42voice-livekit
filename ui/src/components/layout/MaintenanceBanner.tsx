"use client";

import { AlertTriangle, Wrench } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { getPlatformStatusApiV1PlatformStatusGet } from "@/client/sdk.gen";
import type { PlatformStatus } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth";

const POLL_MS = 60_000;

/**
 * Shows platform maintenance / disabled-feature status inside the signed-in shell.
 * Non-developers get a full-page notice while maintenance is on; developers keep
 * access and see a slim banner instead.
 */
export function MaintenanceBanner() {
    const { user, logout } = useAuth();
    const isDeveloper = Boolean((user as { is_developer?: boolean } | null)?.is_developer);
    const [status, setStatus] = useState<PlatformStatus | null>(null);

    const load = useCallback(async () => {
        try {
            const res = await getPlatformStatusApiV1PlatformStatusGet();
            if (res.data) setStatus(res.data);
        } catch {
            // Keep the last known status; the next poll will retry.
        }
    }, []);

    useEffect(() => {
        void load();
        const id = setInterval(() => void load(), POLL_MS);
        return () => clearInterval(id);
    }, [load]);

    if (!status) return null;

    if (status.maintenance) {
        if (isDeveloper) {
            return (
                <div role="status" className="flex items-center gap-2 border-b border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-950 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-100">
                    <Wrench className="h-4 w-4 shrink-0" />
                    Maintenance mode is ON; only developers can use the platform.
                </div>
            );
        }
        return (
            <div role="alert" className="fixed inset-0 z-[100] flex items-center justify-center bg-background p-6">
                <div className="max-w-md space-y-4 text-center">
                    <Wrench className="mx-auto h-10 w-10 text-muted-foreground" />
                    <h1 className="text-2xl font-bold">We&apos;re doing maintenance</h1>
                    <p className="text-muted-foreground">
                        {status.message || "The platform is temporarily unavailable. Please check back shortly."}
                    </p>
                    <Button variant="outline" onClick={() => void logout()}>Sign out</Button>
                </div>
            </div>
        );
    }

    if (status.disabled_features.length > 0) {
        return (
            <div role="status" className="flex items-center gap-2 border-b border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-950 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-100">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                Temporarily unavailable: {status.disabled_features.map((f) => f.label).join(", ")}
            </div>
        );
    }

    return null;
}
