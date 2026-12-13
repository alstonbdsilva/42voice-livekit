// Minutes plans API (USD). Thin wrapper over the shared HTTP client; every call
// returns the parsed body or throws an Error with a readable message.

import { client } from "@/client/client.gen";
import { detailFromError } from "@/lib/apiError";

export type ServiceType = "llm" | "stt" | "tts" | "realtime" | "telephony";

export interface ModelRef {
  provider: string;
  model: string;
}

export interface Selection {
  mode: "realtime" | "cascade";
  realtime?: ModelRef | null;
  llm?: ModelRef | null;
  stt?: ModelRef | null;
  tts?: ModelRef | null;
  telephony?: ModelRef | null;
}

export interface ProviderRate {
  id: number;
  service_type: ServiceType;
  provider: string;
  model: string;
  input_usd_per_1m: number | null;
  output_usd_per_1m: number | null;
  usd_per_minute: number | null;
  usd_per_1m_chars: number | null;
  /** Realtime only: input/output above are audio prices; these cover cached audio and text. */
  cached_input_usd_per_1m?: number | null;
  text_input_usd_per_1m?: number | null;
  text_cached_input_usd_per_1m?: number | null;
  text_output_usd_per_1m?: number | null;
  notes: string | null;
  verified: boolean;
  source_url: string | null;
}

export type RateInput = Omit<ProviderRate, "id">;

export interface AdminPlan {
  id: number;
  name: string;
  description: string | null;
  minutes: number;
  validity_days: number;
  price_usd: number;
  price_usd_cents: number;
  price_per_minute_usd: number;
  cost_per_minute_usd: number | null;
  markup_percent: number | null;
  stack: Selection | null;
  is_active: boolean;
  sort_order: number;
}

export interface SalePlan {
  id: number;
  name: string;
  description: string | null;
  minutes: number;
  validity_days: number;
  price_usd: number;
  price_usd_cents: number;
  price_per_minute_usd: number;
}

export interface Assumptions {
  llm_input_tokens_per_min: number;
  llm_output_tokens_per_min: number;
  tts_chars_per_min: number;
  realtime_audio_in_tokens_per_min: number;
  realtime_audio_out_tokens_per_min: number;
  realtime_context_overhead_pct: number;
  markup_percent: number;
}

export interface AdminOverview {
  rates: ProviderRate[];
  assumptions: Assumptions;
  default_assumptions: Assumptions;
  default_selection: Selection;
  service_types: ServiceType[];
  plans: AdminPlan[];
  stripe_configured: boolean;
}

export interface EstimateComponent {
  service_type: ServiceType;
  label: string;
  cost_per_minute: number;
  detail: string;
}

export interface Estimate {
  components: EstimateComponent[];
  cost_per_minute: number;
  markup_percent: number;
  price_per_minute: number;
  profit_per_minute: number;
}

export interface Purchase {
  id: number;
  plan_name: string;
  minutes: number;
  minutes_remaining: number;
  validity_days: number;
  price_usd: number;
  amount_paid_usd: number;
  currency: string;
  status: string;
  invoice_number: string | null;
  customer_name: string | null;
  customer_email: string | null;
  customer_address?: string | null;
  payment_method: string | null;
  payment_reference: string | null;
  receipt_url: string | null;
  paid_at: string | null;
  expires_at: string | null;
  organization_id?: number;
}

export interface Wallet {
  has_purchased: boolean;
  /** Super admins are never limited by minutes. */
  unlimited: boolean;
  /** Calls are refused until the organization has plan minutes. */
  plan_required?: boolean;
  minutes_remaining: number;
  next_expiry: string | null;
  active_purchases: Purchase[];
  purchases: Purchase[];
  /** Set when confirming a payment: the purchase that was just paid. */
  purchase?: Purchase | null;
}

export interface BlockedCall {
  id: number;
  workflow_id: number | null;
  workflow_name: string | null;
  channel: "inbound" | "outbound" | "campaign" | "web" | "chat";
  phone_number: string | null;
  reason: string;
  count: number;
  last_at: string;
}

export interface FinanceSummary {
  months: number;
  totals: {
    revenue: number;
    cost: number;
    profit: number;
    margin_percent: number | null;
    revenue_change_percent: number | null;
    cost_change_percent: number | null;
    sales: number;
  };
  /** What was actually charged per currency; `revenue_usd` uses the fixed super-admin rates. */
  revenue_by_currency?: { currency: string; revenue: number; revenue_usd: number; sales: number; rate_to_usd: number | null }[];
  /** Currencies with sales but no exchange rate: left out of the USD totals. */
  unconverted_currencies?: string[];
  minutes: { sold: number; used: number; unused: number };
  monthly: { month: string; revenue: number; cost: number; profit: number; margin_percent: number | null }[];
  cost_by_service: { service: ServiceType; cost: number }[];
  by_plan: { plan: string; revenue: number; sales: number }[];
  organizations: {
    organization_id: number;
    name: string;
    revenue: number;
    cost: number;
    profit: number;
    margin_percent: number | null;
    minutes_used: number;
  }[];
  recent_purchases: (Purchase & { organization_name: string; created_at: string | null })[];
  /** Usage the rate card has no price for, so the cost leaves it out. */
  unpriced: { item: string; runs: number }[];
  /** Realtime calls that reported no token usage, so they cannot be priced. */
  unrecorded_runs: number;
}

export interface PlanWrite {
  name: string;
  description: string | null;
  minutes: number;
  validity_days: number;
  price_usd?: number | null;
  selection: Selection;
  is_active: boolean;
  sort_order: number;
}

type Token = string | null | undefined;

async function call<T>(
  method: "get" | "post" | "put" | "delete",
  url: string,
  token: Token,
  body?: unknown,
  fallback = "Request failed",
): Promise<T> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = (await client[method]({
    url,
    headers,
    ...(body !== undefined ? { body } : {}),
  } as never)) as { data?: T; error?: unknown };
  if (res.error) throw new Error(detailFromError(res.error, fallback));
  return res.data as T;
}

export const plansApi = {
  // Buyers
  blockedCalls: (t: Token) =>
    call<{ calls: BlockedCall[] }>("get", "/api/v1/plans/blocked-calls", t, undefined, "Failed to load blocked calls"),
  listForSale: (t: Token) =>
    call<{ plans: SalePlan[]; stripe_configured: boolean }>("get", "/api/v1/plans", t, undefined, "Failed to load plans"),
  myWallet: (t: Token) => call<Wallet>("get", "/api/v1/plans/my-wallet", t, undefined, "Failed to load your minutes"),
  purchase: (t: Token, id: number) =>
    call<Purchase>("get", `/api/v1/plans/purchases/${id}`, t, undefined, "Could not load the purchase"),
  /** Downloads the invoice PDF for a paid purchase. */
  downloadInvoice: async (t: Token, purchase: Pick<Purchase, "id" | "invoice_number">) => {
    const res = (await client.get({
      url: `/api/v1/plans/purchases/${purchase.id}/invoice`,
      headers: t ? { Authorization: `Bearer ${t}` } : undefined,
      parseAs: "blob",
    } as never)) as { data?: Blob; error?: unknown };
    if (res.error || !res.data) throw new Error(detailFromError(res.error, "Could not download the invoice"));
    const href = URL.createObjectURL(res.data);
    const link = document.createElement("a");
    link.href = href;
    link.download = `invoice-${purchase.invoice_number ?? purchase.id}.pdf`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(href);
  },
  checkout: (t: Token, planId: number) =>
    call<{ checkout_url: string }>("post", `/api/v1/plans/${planId}/checkout`, t, undefined, "Could not start the payment"),
  confirm: (t: Token, sessionId: string) =>
    call<Wallet>("post", "/api/v1/plans/confirm", t, { session_id: sessionId }, "Could not confirm the payment"),

  // Super admin
  overview: (t: Token) => call<AdminOverview>("get", "/api/v1/plans/admin/overview", t, undefined, "Failed to load pricing"),
  estimate: (t: Token, selection: Selection, assumptions?: Partial<Assumptions>) =>
    call<Estimate>("post", "/api/v1/plans/admin/estimate", t, { selection, assumptions }, "Could not calculate the cost"),
  saveAssumptions: (t: Token, assumptions: Partial<Assumptions>) =>
    call<Assumptions>("put", "/api/v1/plans/admin/assumptions", t, assumptions, "Could not save assumptions"),
  saveRate: (t: Token, rate: RateInput) =>
    call<ProviderRate>("put", "/api/v1/plans/admin/rates", t, rate, "Could not save the rate"),
  deleteRate: (t: Token, id: number) =>
    call<void>("delete", `/api/v1/plans/admin/rates/${id}`, t, undefined, "Could not delete the rate"),
  createPlan: (t: Token, plan: PlanWrite) =>
    call<AdminPlan>("post", "/api/v1/plans/admin/plans", t, plan, "Could not create the plan"),
  updatePlan: (t: Token, id: number, plan: PlanWrite) =>
    call<AdminPlan>("put", `/api/v1/plans/admin/plans/${id}`, t, plan, "Could not save the plan"),
  deletePlan: (t: Token, id: number) =>
    call<{ result: "deleted" | "deactivated" }>("delete", `/api/v1/plans/admin/plans/${id}`, t, undefined, "Could not delete the plan"),
  finance: (t: Token, months: number) =>
    call<FinanceSummary>("get", `/api/v1/plans/admin/finance?months=${months}`, t, undefined, "Failed to load the financial figures"),
  sales: (t: Token) =>
    call<{ purchases: Purchase[] }>("get", "/api/v1/plans/admin/purchases", t, undefined, "Failed to load sales"),
};

/** Sends the browser to Stripe's hosted checkout (kept here so tests can replace it). */
export const redirectToCheckout = (url: string) => {
  window.location.href = url;
};
