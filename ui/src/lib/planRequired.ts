// One place that says "this was refused because there is no plan": anything can
// raise it, and the single dialog in the layout shows it.

export const PLAN_REQUIRED_EVENT = "voice42:plan-required";

/** Both server messages for a plan refusal point people to the Plans page. */
export const isPlanBlockMessage = (value: unknown): value is string =>
  typeof value === "string" && value.includes("from the Plans page");

export const showPlanRequired = (message: string) => {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(PLAN_REQUIRED_EVENT, { detail: message }));
};

/** Looks at a failed API response and raises the dialog for plan refusals. */
export async function reportPlanRefusal(response: Response): Promise<void> {
  if (response.ok) return;
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    if (isPlanBlockMessage(body?.detail)) showPlanRequired(body.detail);
  } catch {
    // Not a JSON error body, so not a plan refusal.
  }
}
