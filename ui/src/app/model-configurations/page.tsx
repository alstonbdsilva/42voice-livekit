"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useAuth } from "@/lib/auth";
import type { LocalUser } from "@/lib/auth/types";

export default function ServiceConfigurationPage() {
    const router = useRouter();
    const { user, getAccessToken } = useAuth();

    useEffect(() => {
        async function determineDestination() {
            try {
                const token = await getAccessToken();
                const res = await fetch("/api/v1/auth/me", {
                    headers: { Authorization: `Bearer ${token}` },
                });
                if (res.ok) {
                    const data = await res.json();
                    const isSuperAdmin = Boolean(data.is_superuser || data.role === "superadmin");
                    const globalEnforced = Boolean(
                        data.enforce_global_ai_models ??
                        process.env.NEXT_PUBLIC_ENFORCE_GLOBAL_AI_MODELS === "true"
                    );
                    if (globalEnforced && !isSuperAdmin) {
                        router.replace("/settings?tab=profile");
                        return;
                    }
                }
            } catch {
                const localUser = user as LocalUser | undefined;
                const isSuperAdmin = Boolean(localUser?.is_superuser || localUser?.role === "superadmin");
                const globalEnforced = Boolean(
                    localUser?.enforce_global_ai_models ??
                    process.env.NEXT_PUBLIC_ENFORCE_GLOBAL_AI_MODELS === "true"
                );
                if (globalEnforced && !isSuperAdmin) {
                    router.replace("/settings?tab=profile");
                    return;
                }
            }
            router.replace("/settings?tab=models");
        }
        determineDestination();
    }, [router, getAccessToken, user]);

    return (
        <div className="p-8 text-sm text-muted-foreground">
            Redirecting to Settings...
        </div>
    );
}

