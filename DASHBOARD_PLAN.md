# Dashboard: from sample data to real, dynamic data

Status today: `/overview` (Super Admin / Partner Admin / Client views), the hidden
Realtime tab and `/superadmin/finance` are **UI only**. Every number comes from
`ui/src/components/dashboard/mock.ts`, `financeMock.ts` and the random-walk in
`useLive.ts`. No dashboard widget calls the backend yet (the notification bell and
`/workflow/<id>/analytics` do, and are real).

## 1. What each widget needs

| Widget | Real data source | Status |
| --- | --- | --- |
| Calls total / inbound / outbound / success rate / minutes / avg length | `workflow_runs` (`call_type`, `is_completed`, `usage_info.call_duration_seconds`) | **Have the data.** One-agent version already built (`services/workflow/analytics.py`); needs org/user/platform scope |
| Call volume by day, calls by hour, outcomes donut, duration buckets | same table, `gathered_context.mapped_call_disposition` | **Have the data**, same generalisation |
| Live calls now, capacity | Redis `call_concurrency` (`get_org_active_calls`, `get_fleet_active_calls`, org limit) | **Have the data** (no endpoint for fleet/partner scope) |
| Live calls table (who is on a call) | `workflow_runs` where `state = running` | **Have the data**; no endpoint |
| Calls/min, errors per minute | derive from `workflow_runs` last N minutes | **Derivable** |
| Latency, tokens/min (live) | only in pipeline logs and per-run `usage_info` | **Missing**: needs a metrics store (Redis time-series or Prometheus `/metrics`) |
| Sentiment column | not stored anywhere | **Missing**: drop it, or add a post-call analysis step |
| Today's meetings, week strip | `appointments` table + `/calendar/appointments` | **Exists but unsafe**: table has no `organization_id`/`user_id` and the route has no auth. Must fix before it can be shown per role |
| Campaigns / progress | `campaigns`, `GET /campaign/`, `/campaign/{id}/analytics` | **Have the data** |
| Plan & quota meter, credits | `org_subscriptions`, `organization_usage_cycles`, MPS `GET /organizations/billing/credits` | **Have the data** (credits live in MPS) |
| Partners / clients counts, client table | `GET /superuser/partners`, `/superuser/users`, `organizations`, `users` | **Have the data** (per-client usage needs aggregation) |
| Top partners, partner leaderboard, calls by client | group `workflow_runs` by org / user | **Derivable** with SQL `GROUP BY` |
| Activity feed | no event log | **Missing**: new `activity_events` table (or derive from campaign state changes, new users, concurrency-limit events) |
| System health panel | no provider status | **Missing**: scheduled provider pings, or only show `/health` + configured providers |
| **Financial dashboard**: revenue, MRR/ARR, margin, provider cost split, invoices, receivables aging, partner commission and payouts, transactions, cash flow, forecast | only per-run `cost_info` and org `price_per_second_usd`; credit ledger is owned by MPS | **Mostly missing**: needs a decision on source of truth plus new tables (see phase 4) |

## 2. Who sees what (apply on the server, not just in the UI)

- Super Admin: whole platform.
- Partner Admin: `organization_id = user.selected_organization_id`.
- Client (`normal_user`): their own `user_id` only (the existing `_user_id_scope` helper in `routes/organization_usage.py` already does this).
- Finance endpoints: `get_superuser` only.
- Build one shared `DashboardScope` helper so every endpoint filters the same way.

## 3. Backend work

New router `routes/dashboard.py` (prefix `/dashboard`), reusing the tested
`build_workflow_analytics` logic generalised with a scope argument:

1. `GET /dashboard/summary?days=&tz_offset_minutes=` : KPIs plus previous period, daily series, today by hour, outcomes, durations, and a "top" list (agents for client, clients for partner, partners for Super Admin).
2. `GET /dashboard/live` (SSE, with a 5 s polling fallback): active calls, capacity, live calls list, calls/min, errors/min.
3. `GET /dashboard/agenda?date=` : scoped appointments (after the calendar fix).
4. `GET /dashboard/activity` : latest events.
5. `GET /dashboard/health` (Super Admin) : service status.
6. `GET /superuser/finance/{summary,monthly,partners,invoices,transactions,cashflow}` : after the finance data model exists.

Data/model changes:
- Migration: add `organization_id` (and `user_id`) to `appointments`, backfill, add auth and scoping to `/calendar/*`, and make the voice-agent booking tool write the owner.
- Migration: index `workflow_runs(created_at)` (and `(workflow_id, created_at)`).
- Use SQL `GROUP BY date_trunc` for platform and partner scope instead of Python aggregation (the per-agent version caps at 20,000 rows).
- Short Redis cache (15 to 30 s) on summary endpoints.
- Extend `cost_info` to record cost per provider (telephony, STT, TTS, LLM) at call end, so the provider cost split is real.
- Finance tables (phase 4): `invoices`, `payments`/`ledger`, `partner_commission_rules`, `partner_payouts`.

## 4. Frontend work

- Keep every widget as it is. They only take data props, so only the three `*Views.tsx` files and `FinanceDashboard.tsx` change: replace `buildDaily()/useLiveMetrics()` with hooks `useDashboardSummary(range)`, `useDashboardLive()`, `useAgenda()`.
- Add loading skeletons, error with Retry, empty states, "Updated hh:mm:ss", and pause polling when the tab is hidden (same pattern as `/workflow/<id>/analytics`).
- Wire the 7/14/30 day selector to the API; send `tz_offset_minutes`.
- Re-enable the Realtime tab (currently commented out in `DashboardFrame.tsx`) once the live endpoint exists.
- Remove the "Sample data" badge per widget group as it goes live. Keep the mock files behind a dev flag (`NEXT_PUBLIC_DASHBOARD_MOCK=1`) for design work.
- Generate API types with `npm run generate-client` instead of hand edits.

## 5. Order of work

| Phase | Scope | Rough effort | Done when |
| --- | --- | --- | --- |
| 0 | Fix calendar auth and scoping; decide finance source of truth; agree "success" definition | 0.5 to 1 day | Calendar returns only the caller's data |
| 1 | `/dashboard/summary` + agenda; wire **Client** then **Partner** overview | 2 to 3 days | Numbers match the Reports page and agent analytics for the same period |
| 2 | Live endpoint (SSE) + live calls table; re-enable Realtime tab | 1.5 to 2 days | Starting a test call shows it live within 5 s and removes it when it ends |
| 3 | **Super Admin** platform overview, activity feed, health | 2 days | Totals equal the sum of partners |
| 4 | Finance: tables, cost-per-provider capture, endpoints, wire page | 4 to 6 days (largest, depends on decisions) | Finance totals reconcile with invoices and ledger |
| 5 | Hardening: caching, indexes, permission tests (client cannot read partner data), timezone tests, load check, rebuild api + ui on the Hostinger server | 1 to 2 days | Tests green, p95 summary under 500 ms |

## 6. Questions that change the plan

1. Where does revenue truth live: MPS ledger, Stripe, or manual invoices?
2. How are partner commissions calculated (flat %, tiered)?
3. Is sentiment needed? If yes it needs a post-call analysis step and cost.
4. Quotas per client: use `org_subscriptions` (per organization) or add per-client quotas?
5. Success rate: "call completed", or "disposition is a qualified outcome"?
