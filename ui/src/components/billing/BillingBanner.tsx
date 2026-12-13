"use client";

import { AlertTriangle, Clock, Lock } from "lucide-react";
import Link from "next/link";

import { useBilling } from "@/context/BillingContext";
import { useAuth } from "@/lib/auth";
import { type BillingState, daysUntil, formatMins } from "@/lib/billingApi";
import { cn } from "@/lib/utils";

type Banner = {
    tone: "info" | "warn" | "danger";
    text: string;
    cta: string;
    href: string;
    /** Opens the provider's page to finish a payment (3DS and similar). */
    actionUrl?: string | null;
};

const PLANS = "/billing?tab=plans";
const METHODS = "/billing?tab=methods";
const LOW_MINUTES_DEFAULT = 10; // the design also allows 10% of the last grant, which the client does not know

/** The one banner for the current billing state (design 5.4), or null. */
export function bannerFor(s: BillingState | null): Banner | null {
    if (!s) return null;
    const available = s.minutes.available;
    switch (s.status) {
        case "read_only": {
            const lapsed = Boolean(s.subscription || s.default_payment_method);
            return {
                tone: "danger",
                text: lapsed
                    ? "You are out of plan minutes. Your agents, calls and recordings are safe and viewable. Choose a plan to continue."
                    : "Your trial has ended. Your agents, calls and recordings are safe and viewable. Choose a plan to continue.",
                cta: "Choose a plan",
                href: PLANS,
                actionUrl: s.action_url,
            };
        }
        case "past_due":
            return {
                tone: "danger",
                text: "We could not renew your plan. Update your payment method.",
                cta: "Update payment method",
                href: METHODS,
                actionUrl: s.action_url,
            };
        case "trialing": {
            const days = daysUntil(s.trial?.ends_at);
            const left = s.trial?.minutes_left ?? available;
            return {
                tone: "info",
                text: `Free trial: ${days} ${days === 1 ? "day" : "days"} and ${formatMins(left)} minutes left.`,
                cta: "Upgrade",
                href: PLANS,
                actionUrl: s.action_url,
            };
        }
        default: {
            if (available <= 0) {
                return {
                    tone: "warn",
                    text: "You are out of minutes. Calls are paused.",
                    cta: "Top up",
                    href: PLANS,
                    actionUrl: s.action_url,
                };
            }
            const threshold = s.auto_topup.threshold_minutes ?? LOW_MINUTES_DEFAULT;
            if (available <= threshold) {
                return {
                    tone: "warn",
                    text: `${formatMins(available)} minutes left.`,
                    cta: "Top up",
                    href: PLANS,
                    actionUrl: s.action_url,
                };
            }
            // A payment waiting on the customer deserves a banner even when all is well.
            return s.action_url
                ? { tone: "warn", text: "A payment needs your attention.", cta: "Open billing", href: "/billing", actionUrl: s.action_url }
                : null;
        }
    }
}

const TONES = {
    info: "border-sky-300 bg-sky-50 text-sky-950 dark:border-sky-900/60 dark:bg-sky-950/30 dark:text-sky-100",
    warn: "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-100",
    danger: "border-red-300 bg-red-50 text-red-950 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-100",
};

export function BillingBanner() {
    const { state } = useBilling();
    const { user } = useAuth();
    // Super-admins run and audit the platform; they never pay, so no plan banner.
    const u = user as { is_superuser?: boolean; role?: string } | null;
    const banner = u?.is_superuser || u?.role === "superadmin" ? null : bannerFor(state);
    if (!banner) return null;
    const Icon = banner.tone === "danger" ? Lock : banner.tone === "warn" ? AlertTriangle : Clock;

    return (
        <div role="status" data-testid="billing-banner" className={cn("border-b px-4 py-2.5", TONES[banner.tone])}>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex min-w-0 items-start gap-3">
                    <Icon className="mt-0.5 h-4 w-4 shrink-0" />
                    <p className="text-sm">{banner.text}</p>
                </div>
                <div className="flex shrink-0 items-center gap-3 text-sm font-medium">
                    {banner.actionUrl && (
                        <a href={banner.actionUrl} className="underline underline-offset-2">
                            Complete payment
                        </a>
                    )}
                    <Link href={banner.href} className="underline underline-offset-2">
                        {banner.cta}
                    </Link>
                </div>
            </div>
        </div>
    );
}
