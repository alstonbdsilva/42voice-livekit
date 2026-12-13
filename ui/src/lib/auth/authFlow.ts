import type { AuthResponse, OtpRequiredResponse } from "@/client/types.gen";

/** True when sign-in needs the emailed code first (untrusted browser). */
export function isOtpRequired(data: object): data is OtpRequiredResponse {
  return (data as { otp_required?: boolean }).otp_required === true;
}

/** Store the session cookies exactly like the password login does; throws if the cookie was not set. */
export async function storeSession(data: AuthResponse): Promise<void> {
  const res = await fetch("/api/auth/session", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: data.token, user: data.user, refresh_token: data.refresh_token }),
  });
  if (!res.ok) throw new Error("Failed to store session");
}

/** A same-origin path (with query and hash) from `value`, or "/". Resolving with URL catches tab/newline tricks like "/%09/evil.com". */
export function safeReturnTo(value: string | null | undefined): string {
  try {
    const u = new URL(value ?? "/", window.location.origin);
    return u.origin === window.location.origin ? u.pathname + u.search + u.hash : "/";
  } catch {
    return "/";
  }
}

export type AuthErrorDetail = {
  code?: string;
  message?: string;
  attempts_left?: number;
  retry_after?: number;
};

/** The `{code, message, ...}` object from a backend error body (empty if the body has another shape). */
export function authErrorDetail(err: unknown): AuthErrorDetail {
  const detail = (err as { detail?: unknown } | null | undefined)?.detail;
  return detail && typeof detail === "object" && !Array.isArray(detail)
    ? (detail as AuthErrorDetail)
    : {};
}
