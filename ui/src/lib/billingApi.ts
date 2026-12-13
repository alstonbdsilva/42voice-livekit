// Client billing API: thin wrappers over the SDK that throw a BillingError
// (message, status, typed code) instead of resolving to `{ error }`.
// Auth is attached by the SDK interceptor, so callers must wait for `useAuth`.

import {
    cancelSubscriptionApiV1BillingSubscriptionCancelPost,
    deletePaymentMethodApiV1BillingPaymentMethodsMethodIdDelete,
    getInvoicePdfApiV1BillingInvoicesPaymentIdPdfGet,
    getInvoicesApiV1BillingInvoicesGet,
    getLedgerApiV1BillingLedgerGet,
    getOrderApiV1BillingOrdersOrderIdGet,
    getPlansApiV1BillingPlansGet,
    getStateApiV1BillingStateGet,
    getSubscriptionApiV1BillingSubscriptionGet,
    listPaymentMethodsApiV1BillingPaymentMethodsGet,
    postCheckoutApiV1BillingCheckoutPost,
    putAutoTopupApiV1BillingAutoTopupPut,
    putProfileApiV1BillingProfilePut,
    resumeSubscriptionApiV1BillingSubscriptionResumePost,
    setDefaultPaymentMethodApiV1BillingPaymentMethodsMethodIdDefaultPost,
    setupPaymentMethodApiV1BillingPaymentMethodsSetupPost,
} from "@/client/sdk.gen";
import type { BillingAutoTopupRequest, BillingProfileRequest } from "@/client/types.gen";
import { detailFromError } from "@/lib/apiError";

export type {
    BillingAutoTopupRequest,
    BillingInvoice,
    BillingLedgerEntry,
    BillingOrder,
    BillingPaymentMethod,
    BillingPlan,
    BillingPlans,
    BillingState,
    BillingSubscription,
} from "@/client/types.gen";

export class BillingError extends Error {
    status?: number;
    code?: string;
    /** The whole `detail` object, for extras such as `allowed_country`. */
    detail?: Record<string, unknown>;
    constructor(message: string, status?: number, code?: string, detail?: Record<string, unknown>) {
        super(message);
        this.status = status;
        this.code = code;
        this.detail = detail;
    }
}

type Result<T> = { data?: T; error?: unknown; response?: Response };

/** Billing errors are `{detail: {code, message}}`; other errors use detail as a string. */
function toError(res: Result<unknown>, fallback: string): BillingError {
    const d = (res.error as { detail?: unknown } | undefined)?.detail;
    if (d && typeof d === "object" && !Array.isArray(d)) {
        const { code, message } = d as { code?: unknown; message?: unknown };
        return new BillingError(
            typeof message === "string" ? message : fallback,
            res.response?.status,
            typeof code === "string" ? code : undefined,
            d as Record<string, unknown>,
        );
    }
    return new BillingError(detailFromError(res.error, fallback), res.response?.status);
}

async function run<T>(request: Promise<Result<T>>, fallback: string): Promise<T> {
    const res = await request;
    if (res.error) throw toError(res, fallback);
    return res.data as T;
}

/** Whether a failed call means "this backend does not have that endpoint yet". */
export const isMissingEndpoint = (e: unknown) =>
    e instanceof BillingError && (e.status === 404 || e.status === 405) && !e.code;

export const billingApi = {
    state: () => run(getStateApiV1BillingStateGet(), "Could not load your billing details"),
    plans: () => run(getPlansApiV1BillingPlansGet(), "Could not load the plans"),
    putProfile: (body: BillingProfileRequest) =>
        run(putProfileApiV1BillingProfilePut({ body }), "Could not save the billing country"),
    checkout: (planPriceId: number) =>
        run(postCheckoutApiV1BillingCheckoutPost({ body: { plan_price_id: planPriceId } }), "Could not start the payment"),
    order: (orderId: string) =>
        run(getOrderApiV1BillingOrdersOrderIdGet({ path: { order_id: orderId } }), "Could not load the order"),
    subscription: () => run(getSubscriptionApiV1BillingSubscriptionGet(), "Could not load the subscription"),
    cancelSubscription: () =>
        run(cancelSubscriptionApiV1BillingSubscriptionCancelPost({ body: { at_period_end: true } }), "Could not cancel the subscription"),
    resumeSubscription: () =>
        run(resumeSubscriptionApiV1BillingSubscriptionResumePost(), "Could not resume the subscription"),
    methods: () => run(listPaymentMethodsApiV1BillingPaymentMethodsGet(), "Could not load payment methods"),
    setupMethod: () => run(setupPaymentMethodApiV1BillingPaymentMethodsSetupPost(), "Could not open the payment method page"),
    setDefaultMethod: (id: number) =>
        run(
            setDefaultPaymentMethodApiV1BillingPaymentMethodsMethodIdDefaultPost({ path: { method_id: id } }),
            "Could not change the default payment method",
        ),
    removeMethod: (id: number) =>
        run(
            deletePaymentMethodApiV1BillingPaymentMethodsMethodIdDelete({ path: { method_id: id } }),
            "Could not remove the payment method",
        ),
    ledger: (cursor?: number | null) =>
        run(getLedgerApiV1BillingLedgerGet({ query: { limit: 50, ...(cursor ? { cursor } : {}) } }), "Could not load usage history"),
    /** Slice 12 endpoint: resolves to null when the backend does not have it yet. */
    invoices: async () => {
        try {
            return await run(getInvoicesApiV1BillingInvoicesGet(), "Could not load invoices");
        } catch (e) {
            if (isMissingEndpoint(e)) return null;
            throw e;
        }
    },
    /** Slice 12 endpoint. */
    downloadInvoice: async (paymentId: string, invoiceNumber: string | null) => {
        const blob = await run(
            getInvoicePdfApiV1BillingInvoicesPaymentIdPdfGet({ path: { payment_id: paymentId } }),
            "Could not download the invoice",
        );
        const href = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = href;
        link.download = `invoice-${invoiceNumber ?? paymentId}.pdf`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(href);
    },
    /** Slice 12 endpoint. */
    putAutoTopup: (body: BillingAutoTopupRequest) =>
        run(putAutoTopupApiV1BillingAutoTopupPut({ body }), "Could not save auto top-up"),
};

/** `amount_minor` is in the currency's minor unit; v1 supports 2-decimal currencies only. */
export const formatMoney = (amountMinor: number | null | undefined, currency: string | null | undefined) => {
    if (amountMinor == null) return "-";
    try {
        return new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "USD" }).format(amountMinor / 100);
    } catch {
        return `${(amountMinor / 100).toFixed(2)} ${currency ?? ""}`.trim();
    }
};

export const formatMins = (value: number | null | undefined) =>
    (value ?? 0).toLocaleString(undefined, { maximumFractionDigits: 1 });

/** Whole days from now until `iso` (never negative). */
export const daysUntil = (iso: string | null | undefined) =>
    iso ? Math.max(0, Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000)) : 0;
