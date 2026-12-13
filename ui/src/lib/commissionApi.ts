// Partner commission API: hand-typed (the generated client does not know these routes yet).
// Same authenticated-fetch pattern as plansApi: pass the Bearer token from `useAuth().getAccessToken`.

import { client } from "@/client/client.gen";
import { detailFromError } from "@/lib/apiError";

export type Tier = { name: string; min_gbp_minor: number; package_bps: number; topup_bps: number };
/** totals[CURRENCY] = { package_net, topup_net, earned, clawed_back, reinstated, adjustments, payable } in minor units. */
export type Totals = Record<string, Record<string, number>>;
export type Statement = {
    id: number;
    partner_org_id: number;
    period: string;
    status: "closed" | "paid";
    tier_name: string;
    revenue_gbp_minor: number;
    package_rate_bps: number | null;
    topup_rate_bps: number | null;
    override_applied: boolean;
    totals: Totals;
    closed_at: string | null;
    closed_by: number | null;
    paid_at: string | null;
    paid_by: number | null;
    paid_reference: string | null;
    paid_note: string | null;
};
export type Line = {
    id: number;
    kind: "earn" | "clawback" | "reinstate" | "adjustment" | "carry";
    category: string;
    client_org_id: number | null;
    payment_id: string | null;
    period: string;
    paid_at: string | null;
    currency: string;
    net_minor: number;
    gbp_minor: number | null;
    rate_bps: number | null;
    commission_minor: number | null;
    memo: string | null;
};
export type StatementDetail = Statement & { tiers?: Tier[]; fx_rates?: Record<string, string>; lines: Line[] };
export type Preview = {
    tier_name: string;
    revenue_gbp_minor: number;
    package_rate_bps: number | null;
    topup_rate_bps: number | null;
    override_applied: boolean;
    tiers: Tier[];
    fx_rates: Record<string, string>;
    totals: Totals;
    lines: Line[];
    fx_missing: string[];
    next_tier: Tier | null;
    revenue_to_next_tier_gbp_minor: number | null;
};
export type Override = { partner_org_id: number; package_bps: number | null; topup_bps: number | null };
export type CloseResult = {
    period: string;
    results: { partner_org_id: number; statement_id: number | null; error: string | null }[];
};

type Method = "get" | "post" | "put";
type Tok = string | null;

/** `{detail:{code,message}}` shows the message; anything else goes through detailFromError. */
function messageOf(error: unknown, fallback: string): string {
    const d = (error as { detail?: unknown } | undefined)?.detail;
    if (d && typeof d === "object" && !Array.isArray(d)) {
        const m = (d as { message?: unknown }).message;
        if (typeof m === "string" && m) return m;
    }
    return detailFromError(error, fallback);
}

async function call<R>(method: Method, url: string, token: Tok, body?: unknown, fallback = "Request failed"): Promise<R> {
    const headers: Record<string, string> = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = (await client[method]({
        url: `/api/v1${url}`,
        headers,
        ...(body !== undefined ? { body } : {}),
    } as never)) as { data?: R; error?: unknown };
    if (res.error) throw new Error(messageOf(res.error, fallback));
    return res.data as R;
}

const qs = (o: Record<string, string | number | undefined>) => {
    const p = new URLSearchParams();
    Object.entries(o).forEach(([k, v]) => v !== undefined && v !== "" && p.set(k, String(v)));
    const s = p.toString();
    return s ? `?${s}` : "";
};

export const commissionApi = {
    // Super admin
    tiers: (t: Tok) => call<{ tiers: Tier[] }>("get", "/superuser/commission/tiers", t, undefined, "Could not load tiers"),
    saveTiers: (t: Tok, tiers: Tier[]) =>
        call<{ tiers: Tier[] }>("put", "/superuser/commission/tiers", t, { tiers }, "Could not save tiers"),
    fxRates: (t: Tok) =>
        call<{ rates: Record<string, string> }>("get", "/superuser/commission/fx-rates", t, undefined, "Could not load FX rates"),
    saveFxRates: (t: Tok, rates: Record<string, number>) =>
        call<{ rates: Record<string, string> }>("put", "/superuser/commission/fx-rates", t, { rates }, "Could not save FX rates"),
    trialCap: (t: Tok) =>
        call<{ value: number }>("get", "/superuser/commission/trial-cap", t, undefined, "Could not load the trial cap"),
    saveTrialCap: (t: Tok, value: number) =>
        call<{ value: number }>("put", "/superuser/commission/trial-cap", t, { value }, "Could not save the trial cap"),
    override: (t: Tok, partnerId: number) =>
        call<Override>("get", `/superuser/commission/partners/${partnerId}/override`, t, undefined, "Could not load the override"),
    saveOverride: (
        t: Tok,
        partnerId: number,
        body: { rate_bps: number } | { package_bps?: number | null; topup_bps?: number | null },
    ) => call<Override>("put", `/superuser/commission/partners/${partnerId}/override`, t, body, "Could not save the override"),
    adminStatements: (t: Tok, f: { period?: string; status?: string; partner_org_id?: number }) =>
        call<{ statements: Statement[] }>("get", `/superuser/commission/statements${qs(f)}`, t, undefined, "Could not load statements"),
    adminPreview: (t: Tok, partnerId: number, period: string) =>
        call<Preview>(
            "get",
            `/superuser/commission/statements/preview${qs({ partner_org_id: partnerId, period })}`,
            t,
            undefined,
            "Could not load the preview",
        ),
    close: (t: Tok, period: string, partnerId?: number) =>
        call<CloseResult>(
            "post",
            "/superuser/commission/statements/close",
            t,
            { period, ...(partnerId ? { partner_org_id: partnerId } : {}) },
            "Could not close the month",
        ),
    adminStatement: (t: Tok, id: number) =>
        call<StatementDetail>("get", `/superuser/commission/statements/${id}`, t, undefined, "Could not load the statement"),
    markPaid: (t: Tok, id: number, body: { paid_reference: string; paid_note?: string }) =>
        call<Statement>("post", `/superuser/commission/statements/${id}/mark-paid`, t, body, "Could not mark as paid"),
    manualFee: (
        t: Tok,
        body: {
            client_org_id: number;
            amount_minor: number;
            tax_minor?: number;
            currency: string;
            description: string;
            idempotency_key: string;
        },
    ) => call<unknown>("post", "/superuser/commission/manual-fees", t, body, "Could not record the fee"),
    adjustment: (
        t: Tok,
        body: { partner_org_id: number; currency: string; amount_minor: number; category: "package" | "topup"; reason: string },
    ) => call<unknown>("post", "/superuser/commission/adjustments", t, body, "Could not record the adjustment"),
    relink: (t: Tok, orgId: number, body: { partner_org_id: number | null; reason: string }) =>
        call<unknown>("put", `/superuser/organizations/${orgId}/partner`, t, body, "Could not move the client"),

    // Partner
    summary: (t: Tok, period?: string) =>
        call<Preview>("get", `/partner/commission/summary${qs({ period })}`, t, undefined, "Could not load your commission"),
    statements: (t: Tok) =>
        call<{ statements: Statement[] }>("get", "/partner/commission/statements", t, undefined, "Could not load statements"),
    statement: (t: Tok, id: number) =>
        call<StatementDetail>("get", `/partner/commission/statements/${id}`, t, undefined, "Could not load the statement"),
    downloadCsv: async (t: Tok, s: Pick<Statement, "id" | "period">) => {
        const res = (await client.get({
            url: `/api/v1/partner/commission/statements/${s.id}/export.csv`,
            headers: t ? { Authorization: `Bearer ${t}` } : undefined,
            parseAs: "blob",
        } as never)) as { data?: Blob; error?: unknown };
        if (res.error || !res.data) throw new Error(messageOf(res.error, "Could not download the CSV"));
        const href = URL.createObjectURL(res.data);
        const a = document.createElement("a");
        a.href = href;
        a.download = `commission-${s.period}.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(href);
    },
};

// ---- formatting helpers ----
export const bpsToPct = (bps: number | null | undefined) => (bps == null ? "—" : `${+(bps / 100).toFixed(2)}%`);
/** "15" or "12.5" -> 1500 / 1250; NaN when not a number. */
export const pctToBps = (pct: string) => Math.round(parseFloat(pct) * 100);
export const fmtMoney = (minor: number | null | undefined, currency: string) => {
    if (minor == null) return "—";
    try {
        return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);
    } catch {
        return `${(minor / 100).toFixed(2)} ${currency}`;
    }
};
export const currentPeriod = () => new Date().toISOString().slice(0, 7);
export const clientLabel = (id: number | null) => (id == null ? "—" : `Client #${id}`);
