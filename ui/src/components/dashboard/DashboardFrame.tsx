"use client";

import { LayoutDashboard } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useState } from "react";

import type { LocalUser } from "@/lib/auth";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";

import { DemoBadge, LiveBadge } from "./primitives";
import { useNow } from "./useLive";

export type DashboardRole = "superadmin" | "partner" | "client";
export type RangeDays = 7 | 14 | 30;

const ROLE_LABEL: Record<DashboardRole, string> = {
    superadmin: "Super Admin",
    partner: "Partner Admin",
    client: "Client",
};

function detectRole(user: unknown): DashboardRole {
    const u = user as LocalUser | undefined;
    if (u?.is_superuser || u?.role === "superadmin") return "superadmin";
    if (u?.role === "partner_admin" || u?.role === "partner") return "partner";
    return "client";
}

function greeting(hour: number): string {
    if (hour < 12) return "Good morning";
    if (hour < 17) return "Good afternoon";
    return "Good evening";
}

interface DashboardFrameProps {
    page: "overview" | "realtime";
    children: (role: DashboardRole, range: RangeDays) => ReactNode;
}

export function DashboardFrame({ page, children }: DashboardFrameProps) {
    const { user } = useAuth();
    const actualRole = detectRole(user);
    const now = useNow(60_000);

    const [range, setRange] = useState<RangeDays>(14);

    // The dashboard always matches the signed-in user's role.
    const role: DashboardRole = actualRole;

    const displayName = (user as { displayName?: string | null } | undefined)?.displayName;
    const firstName = displayName?.split(" ")[0];

    const tabs = [
        { id: "overview", label: "Dashboard", href: "/overview", icon: LayoutDashboard },
        // { id: "realtime", label: "Realtime usage", href: "/overview/realtime", icon: Activity },
    ] as const;

    return (
        <div className="container mx-auto px-4 py-8">
            <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
                <div>
                    <div className="mb-1.5 flex flex-wrap items-center gap-2">
                        <span className="rounded-sm border border-zinc-200 bg-zinc-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground dark:border-zinc-800 dark:bg-zinc-900">
                            {ROLE_LABEL[role]} dashboard
                        </span>
                        {page === "realtime" && (
                            <>
                                <LiveBadge />
                                <DemoBadge />
                            </>
                        )}
                    </div>
                    <h1 className="text-2xl font-bold">
                        {greeting(now.getHours())}
                        {firstName ? `, ${firstName}` : ""}
                    </h1>
                    <p className="text-sm text-muted-foreground">
                        {page === "overview"
                            ? role === "superadmin"
                                ? "Platform-wide performance across all partners and clients."
                                : role === "partner"
                                  ? "How your clients and their agents are performing."
                                  : "Your agents, calls and appointments at a glance."
                            : "Live activity, updated every couple of seconds."}
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    {page === "overview" && (
                        <div className="flex items-center gap-1 rounded-sm border border-zinc-200 p-0.5 dark:border-zinc-800">
                            {([7, 14, 30] as RangeDays[]).map((d) => (
                                <button
                                    key={d}
                                    type="button"
                                    onClick={() => setRange(d)}
                                    className={cn(
                                        "rounded-sm px-2.5 py-1 text-xs font-medium transition-colors",
                                        d === range ? "bg-zinc-950 text-white dark:bg-white dark:text-zinc-950" : "text-muted-foreground hover:bg-zinc-100 dark:hover:bg-zinc-900",
                                    )}
                                >
                                    {d}d
                                </button>
                            ))}
                        </div>
                    )}
                </div>
            </div>

            <nav className="mb-6 flex gap-1 border-b border-zinc-200 dark:border-zinc-800">
                {tabs.map((t) => {
                    const Icon = t.icon;
                    const active = t.id === page;
                    return (
                        <Link
                            key={t.id}
                            href={t.href}
                            className={cn(
                                "-mb-px flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm font-medium transition-colors",
                                active
                                    ? "border-foreground text-foreground"
                                    : "border-transparent text-muted-foreground hover:text-foreground",
                            )}
                        >
                            <Icon className="h-4 w-4" />
                            {t.label}
                        </Link>
                    );
                })}
            </nav>

            {children(role, range)}
        </div>
    );
}
