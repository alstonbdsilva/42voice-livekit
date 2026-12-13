"use client";

import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "@/lib/auth";
import { billingApi,type BillingState } from "@/lib/billingApi";

interface BillingContextValue {
    /** Null until loaded, or when the backend has no billing routes yet. */
    state: BillingState | null;
    loading: boolean;
    refresh: () => Promise<BillingState | null>;
}

const BillingContext = createContext<BillingContextValue>({
    state: null,
    loading: false,
    refresh: async () => null,
});

/** Holds `GET /billing/state` for the app shell (banner) and the billing page. */
export function BillingProvider({ children }: { children: ReactNode }) {
    const { user, loading: authLoading } = useAuth();
    const [state, setState] = useState<BillingState | null>(null);
    const [loading, setLoading] = useState(true);
    const hasFetched = useRef(false);

    const refresh = useCallback(async () => {
        try {
            const next = await billingApi.state();
            setState(next);
            return next;
        } catch {
            // The banner is optional chrome; a failed load just hides it.
            return null;
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        if (authLoading || !user || hasFetched.current) return;
        hasFetched.current = true;
        void refresh();
    }, [authLoading, user, refresh]);

    const value = useMemo(() => ({ state, loading, refresh }), [state, loading, refresh]);
    return <BillingContext.Provider value={value}>{children}</BillingContext.Provider>;
}

export const useBilling = () => useContext(BillingContext);
