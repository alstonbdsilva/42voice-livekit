// One place that says "this was refused because there is no plan": anything can
// raise it, and the single dialog in the layout shows it.

export const PLAN_REQUIRED_EVENT = "voice42:plan-required";

/** Error codes the backend uses for billing refusals (design 5.3). */
export const PLAN_REFUSAL_CODES = ["billing_read_only", "trial_expired", "minutes_exhausted", "plan_required"] as const;
export type PlanRefusalCode = (typeof PLAN_REFUSAL_CODES)[number];

/** The event carries a message (legacy) or a message plus the typed code. */
export type PlanRequiredDetail = string | { message: string; code?: PlanRefusalCode };

/** Legacy fallback: the old server messages point people to the Plans page. */
export const isPlanBlockMessage = (value: unknown): value is string =>
  typeof value === "string" && value.includes("from the Plans page");

/** Reads `{code, message}` out of a FastAPI `detail`, when it is a billing refusal. */
export const planRefusalFromDetail = (
  detail: unknown,
): { message: string; code?: PlanRefusalCode } | null => {
  if (isPlanBlockMessage(detail)) return { message: detail };
  const d = detail as { code?: unknown; message?: unknown } | null;
  if (d && typeof d === "object" && PLAN_REFUSAL_CODES.includes(d.code as PlanRefusalCode)) {
    return {
      message: typeof d.message === "string" ? d.message : "",
      code: d.code as PlanRefusalCode,
    };
  }
  return null;
};

export const showPlanRequired = (message: string, code?: PlanRefusalCode) => {
  if (typeof window === "undefined") return;
  const detail: PlanRequiredDetail = code ? { message, code } : message;
  window.dispatchEvent(new CustomEvent(PLAN_REQUIRED_EVENT, { detail }));
};

/** Looks at a failed API response and raises the dialog for plan refusals (by code first). */
export async function reportPlanRefusal(response: Response): Promise<void> {
  if (response.ok) return;
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    const refusal = planRefusalFromDetail(body?.detail);
    if (refusal) showPlanRequired(refusal.message, refusal.code);
  } catch {
    // Not a JSON error body, so not a plan refusal.
  }
}
