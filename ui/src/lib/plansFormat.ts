// Money and rate formatting for the plans screens (USD only).

import type { ProviderRate } from "@/lib/plansApi";

export const usd = (value: number | null | undefined, digits = 2) =>
  `$${(value ?? 0).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;

/** Per-minute figures are tiny, so show four decimals. */
export const usdPerMinute = (value: number | null | undefined) => usd(value, 4);

export function rateSummary(r: ProviderRate): string {
  if (r.service_type === "llm") return `${usd(r.input_usd_per_1m)} in / ${usd(r.output_usd_per_1m)} out per 1M tokens`;
  if (r.service_type === "realtime" && r.input_usd_per_1m != null)
    return `${usd(r.input_usd_per_1m)} in / ${usd(r.output_usd_per_1m)} out per 1M audio tokens`;
  if (r.usd_per_1m_chars != null) return `${usd(r.usd_per_1m_chars)} per 1M characters`;
  return `${usdPerMinute(r.usd_per_minute)} per minute`;
}

export const formatDate = (value: string | null | undefined) =>
  value ? new Date(value).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "-";

export const formatDateTime = (value: string | null | undefined) =>
  value
    ? new Date(value).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
    : "-";

export const formatMinutes = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 1 });
