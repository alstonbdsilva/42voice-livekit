"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { getDashboardOverviewApiV1DashboardOverviewGet } from "@/client/sdk.gen";
import type { DashboardOverviewResponse } from "@/client/types.gen";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

const REFRESH_MS = 30_000;

/**
 * Loads the role-scoped Overview for the signed-in user and keeps it fresh:
 * refetches when the range changes, every 30 s while the tab is visible, and
 * when the tab becomes visible again. The server decides what the user may see.
 */
export function useDashboardOverview(days: number) {
    const { user, loading: authLoading } = useAuth();
    const [data, setData] = useState<DashboardOverviewResponse | null>(null);
    const [loading, setLoading] = useState(true);
    const [refreshing, setRefreshing] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const inFlight = useRef(false);
    const requestId = useRef(0);

    const load = useCallback(
        async (silent: boolean) => {
            if (inFlight.current) return;
            inFlight.current = true;
            const id = ++requestId.current;
            if (silent) setRefreshing(true);
            try {
                const res = await getDashboardOverviewApiV1DashboardOverviewGet({
                    // JS offset is minutes *behind* UTC; the API wants minutes east.
                    query: { days, tz_offset_minutes: -new Date().getTimezoneOffset() },
                });
                if (id !== requestId.current) return;
                if (res.error || !res.data) {
                    setError(detailFromError(res.error, "Failed to load the dashboard"));
                    return;
                }
                setData(res.data);
                setError(null);
            } catch (err) {
                if (id === requestId.current) setError(detailFromError(err, "Network error loading the dashboard"));
            } finally {
                // A superseded request must not clear the newer one's state.
                if (id === requestId.current) {
                    inFlight.current = false;
                    setLoading(false);
                    setRefreshing(false);
                }
            }
        },
        [days],
    );

    // Initial load and range changes. A new range supersedes any request in flight.
    useEffect(() => {
        if (authLoading || !user) return;
        inFlight.current = false;
        setLoading(true);
        void load(false);
    }, [authLoading, user, load]);

    useEffect(() => {
        if (authLoading || !user) return;
        const tick = () => {
            if (document.visibilityState === "visible") void load(true);
        };
        const timer = window.setInterval(tick, REFRESH_MS);
        document.addEventListener("visibilitychange", tick);
        return () => {
            window.clearInterval(timer);
            document.removeEventListener("visibilitychange", tick);
        };
    }, [authLoading, user, load]);

    const refresh = useCallback(() => load(true), [load]);

    return { data, loading, refreshing, error, refresh };
}
