// Partner client management API. Same authenticated-fetch pattern as the generated
// client (Bearer from useAuth); types are hand-written (see partner-design.md 7).

import { getBackendApiUrl } from "@/lib/apiClient";
import { detailFromError } from "@/lib/apiError";

export type ClientBillingStatus = "trialing" | "active" | "past_due" | "read_only";

export interface PartnerClient {
    org_id: number;
    user_id: number;
    name: string | null;
    email: string | null;
    is_active: boolean;
    created_at: string;
    billing_status: ClientBillingStatus;
    minutes_available: number;
    trial_ends_at: string | null;
    agent_count: number;
    minutes_used_30d: number;
}

export interface PartnerClientDetail extends PartnerClient {
    partner_linked_at: string | null;
    minutes_held: number;
    next_expiry: string | null;
    plan_name: string | null;
}

export interface ClientUsage {
    org_id: number;
    start: string;
    end: string;
    total_minutes_used: number;
    total_runs: number;
    days: { date: string; minutes_used: number; runs: number }[];
    balance_minutes: number;
    next_expiry: string | null;
    billing_status: ClientBillingStatus;
    plan_name: string | null;
}

export interface ActAsStart {
    client_org_id: number;
    display_name: string;
    billing_status: ClientBillingStatus;
    header: string;
}

type Token = () => Promise<string>;

export async function partnerFetch<T>(
    getAccessToken: Token,
    path: string,
    init?: { method?: string; body?: unknown },
): Promise<T> {
    const res = await fetch(`${getBackendApiUrl()}/api/v1${path}`, {
        method: init?.method ?? "GET",
        headers: {
            Authorization: `Bearer ${await getAccessToken()}`,
            ...(init?.body !== undefined ? { "Content-Type": "application/json" } : {}),
        },
        body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    });
    const data = await res.json().catch(() => undefined);
    if (!res.ok) throw new Error(detailFromError(data, "Request failed"));
    return data as T;
}

export const partnerApi = {
    list: (t: Token) => partnerFetch<{ clients: PartnerClient[] }>(t, "/partner/clients").then((r) => r.clients),
    get: (t: Token, id: number) => partnerFetch<PartnerClientDetail>(t, `/partner/clients/${id}`),
    usage: (t: Token, id: number, from: string, to: string) =>
        partnerFetch<ClientUsage>(t, `/partner/clients/${id}/usage?from=${from}&to=${to}`),
    startActAs: (t: Token, id: number) =>
        partnerFetch<ActAsStart>(t, `/partner/clients/${id}/act-as/start`, { method: "POST" }),
    createClient: (t: Token, body: { email: string; name?: string }) =>
        partnerFetch<{ id: number }>(t, "/partner/users", { method: "POST", body }),
};
