# Voice42 billing and payments: design and build plan

Status: design only. Nothing here is built. Next migration: `v42_018`.
Audience: the models that build each slice (section 10), and the owner who configures the gateways (section 9).

Conventions used throughout:

- Money is `amount_minor BIGINT` + `currency CHAR(3)` (ISO 4217, upper case). Never floats. v1 accepts 2-decimal currencies only (USD, EUR, GBP, INR, AED...); zero/three-decimal currencies (JPY, KWD) are rejected at the plan editor until someone needs them.
- Minutes are `NUMERIC(14,3)` (same precision as today's `plan_purchases.minutes`).
- Errors use the existing contract shape from `api/services/auth/session.py::auth_error`: `{"detail": {"code": "...", "message": "..."}}`.
- House rules (`api/AGENTS.md`): all SQL, sessions and transactions live in `api/db/`; routes do HTTP only; every org-scoped read/write filters by `organization_id`.
- "Gateway" = Stripe or Razorpay. PayPal, Revolut Pay and Apple Pay are Stripe payment methods, not gateways.

## Owner decisions on section 11 (2026-12-08) — these OVERRIDE the defaults below

- **Q1 existing purchases:** they are Stripe sandbox test payments → **wipe them**. Every org starts the ledger at a zero balance; no carried minutes, no revenue. Slice 4 shrinks to: start ledger at zero, mark old `plan_purchases` as legacy/test, no reconciliation of balances. (Trial grants still apply to orgs per section 5.2 rules.)
- **Q2 Razorpay subscriptions:** not confirmed → India gets **one-off packs only** in v1; Razorpay auto-renew is a later slice once the account is approved.
- **Q3 who pays:** **every org pays for itself**, including client orgs inside a partner. Partner orgs have their own wallet and CAN become read-only like anyone else; no partner-pays-for-clients logic.
- **Q4 tax/entity:** still open; blocks only the live switch, not the build.
- **Q5 out of minutes (paid before, no live subscription):** **can edit, can't run.** Read-only mode applies only to orgs whose trial ended and that have never paid. An org that has ever paid keeps editing rights; only billable actions (calls, runs, campaigns, test chat beyond its free cap) are blocked until it tops up.

---

## 1. Audit of what exists

| Thing | Where | State | Verdict |
|---|---|---|---|
| Minute packs (plans) + cost calculator | `api/routes/plans.py`, `api/services/plans/cost_model.py`, tables `plans`, `provider_rates`, `plan_settings` | Live. USD only, one flat `price_usd_cents`, one-time packs with `validity_days` | **Keep.** `plans` gains `kind`/`interval`; prices move to `plan_prices`. Calculator stays as the super admin's USD price suggestion |
| Purchases + wallet | `plan_purchases` (mutable `minutes_remaining`), `plan_usage` (one row per run), `api/db/plan_client.py` (`get_wallet`, `deduct_usage`, `mark_purchase_paid`) | Live. Balance is edited in place; usage is not linked to a purchase | **Migrate** into the ledger (section 8), then freeze as read-only history |
| Stripe client | `api/services/plans/stripe_client.py` (raw httpx, no SDK) | Live in sandbox. Checkout `mode=payment` only, USD hard-coded, signature check is correct (HMAC, 300 s tolerance) | **Reuse and extend** (keep httpx, no new dependency). Becomes the transport under the Stripe adapter |
| Stripe webhook | `POST /plans/stripe/webhook` | Verifies signature. No event dedupe table (idempotent only via `status == 'paid'`), processes inline, handles 2 event types | **Replace** with the webhook pipeline (section 4). Old route stays as an alias until the dashboard endpoint is switched |
| Return-visit confirm | `POST /plans/confirm` | Second code path that credits minutes | **Remove** after cutover. UI polls order status instead; one crediting path only |
| Plan gate | `api/services/plans/wallet.py::plan_minutes_block_reason`, called at `api/services/quota_service.py:740` inside `authorize_workflow_run_start` (the single choke point for 14 call sites: telephony, WebRTC, text chat, campaigns, public agent, embed, ARI) | Live. Checks balance only, no reservation, **fails open** on DB error. Concurrent calls can all start on the last minute | **Replace** the check with reserve-at-start (section 2.4). Fail closed |
| Deduction | `wallet.py::deduct_completed_run` from `api/tasks/workflow_completion.py:42` | Live. Deducts at call end, capped at what is left (overage forgiven), text chat is free | **Replace** with settle. Same forgiveness rule, now bounded by the reservation |
| Blocked-call notifications | `plan_blocked_calls`, `GET /plans/blocked-calls`, `NotificationBell` | Live | **Keep unchanged** |
| Invoice PDF | `api/services/plans/invoice_pdf.py`, `INVOICE_COMPANY_*` env | Live | **Keep** for legacy purchases and Razorpay (GST fields added). Stripe purchases link to Stripe's own invoice |
| Finance dashboard | `api/services/plans/finance.py`, `/plans/admin/finance` | Live. Revenue = paid `plan_purchases` in USD | **Keep**; revenue source switches to `payments`, reported per currency (slice 14) |
| `org_subscriptions` | model + `platform_client.upsert_org_subscription` / `get_org_subscription` (no callers), `dashboard_client.get_dashboard_subscription` (read at `api/routes/dashboard.py:172`, but nothing ever writes a row) | **Dead** | **Remove** (slice 18); dashboard reads billing state instead |
| Razorpay | `ui/src/lib/billing/topup.ts` (throws "not wired yet"), `ui/src/components/billing/BuyCreditsControl.tsx`. No backend code at all | **Dead stub** | **Remove**; real adapter in slice 11 |
| `/billing` UI page | `ui/src/app/billing/page.tsx` + `api/routes/organization_usage.py` (`/organizations/billing/credits`, `/usage/mps-credits/purchase-url`) | Upstream MPS credit screen, unrelated to plans | Page is **replaced** by the new billing page. MPS backend routes are left untouched |
| `organizations.quota_*`, `price_per_second_usd` | `api/db/models.py` | Marked deprecated upstream | Untouched |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | `api/constants.py:166` | Used, but **missing from `api/.env.example`** | Documented in slice 17 |
| Plan-refusal detection in UI | `ui/src/lib/planRequired.ts` matches the string "from the Plans page" | Fragile | Switch to error codes (slice 15) |
| Client IP | `api/services/auth/session.py::client_ip` (trusts uvicorn; compose sets `FORWARDED_ALLOW_IPS="*"`) | Live | **Reuse** for trial abuse and geo |
| Self-signup | `api/services/accounts.py::create_self_signup_account` | Uncommitted, the only place a self-signup org is created | Trial starts here (slice 7) |
| `admin_audit_log` (v42_016) | `AdminAuditLogModel` | Uncommitted | **Reuse** for every super-admin billing action |
| Device tokens | Not built (v42_017 has OTP challenges and OAuth identities only) | - | Trial uses a simple signed cookie instead (section 5.2) |

Known bug found during the audit, fixed in slice 5: when the plan gate refuses a campaign call, `campaign_call_dispatcher.py:251` raises `ValueError` and the queued run is marked `failed`. A campaign with no minutes burns through its whole contact list. It must pause the campaign instead.

---

## 2. Data model

One schema migration (`v42_018`) creates everything, so later slices never touch alembic or `models.py` and can run in parallel.

### 2.1 Tables

| Table | Key columns | Constraints / notes |
|---|---|---|
| `billing_accounts` | `organization_id` PK FK; `entity` (`uk`/`in`, NULL until bound); `country CHAR(2)`; `currency CHAR(3)`; `bound_at`; `provider_customer_id`; `livemode BOOL`; `billing_name`, `billing_address JSONB`, `tax_id`; `status` (`trialing`/`active`/`past_due`/`read_only`), `status_changed_at`; `trial_ends_at`, `trial_denied_reason`; `default_payment_method_id` FK NULL; `auto_topup_enabled BOOL`, `auto_topup_threshold_minutes`, `auto_topup_plan_price_id`, `auto_topup_monthly_cap INT`, `auto_topup_failures INT`; `region_flag BOOL`; timestamps | One row per org, created lazily (`ensure_account`). **This row is the per-org lock** for every balance change. `status` is a cached copy for emails and admin lists; enforcement always recomputes (section 5.1) |
| `plans` (existing, altered) | add `kind` (`pack`/`subscription`, default `pack`), `interval` (`one_time`/`month`/`year`, default `one_time`) | `CHECK ((kind='pack') = (interval='one_time'))`. `price_usd_cents`, `stack`, cost snapshot stay (calculator reference) |
| `plan_prices` | `id`; `plan_id` FK; `currency`; `amount_minor`; `active`; `provider_price_id`; `provider_livemode`; `created_at` | Partial unique `(plan_id, currency) WHERE active`. **Immutable amount**: changing a price deactivates the row and inserts a new one, so existing subscribers stay on the price they bought. `INR` always means Razorpay, every other currency means Stripe |
| `payment_methods` | `id`; `organization_id`; `provider`; `provider_pm_id`; `livemode`; `type` (`card`/`paypal`/`revolut_pay`/`upi_mandate`/...); `brand`, `last4`, `exp_month`, `exp_year`, `fingerprint`, `country`; `status` (`active`/`detached`) | Unique `(provider, provider_pm_id)`. Display data only; no card numbers ever |
| `subscriptions` | `id`; `organization_id`; `plan_id`; `plan_price_id`; `provider`; `provider_subscription_id`; `livemode`; `status` (`incomplete`/`active`/`past_due`/`canceled`); `current_period_start`, `current_period_end`; `cancel_at_period_end`; `canceled_at`; `last_event_at` | Unique `provider_subscription_id`. Partial unique `(organization_id) WHERE status IN ('active','past_due')`: one live subscription per org |
| `payments` | `id UUID` PK (this is the `order_id` sent to gateways); `organization_id`; `user_id`; `provider`; `livemode`; `kind` (`pack`/`subscription_initial`/`subscription_renewal`/`auto_topup`/`setup`/`migration`); `plan_id`, `plan_price_id`, `subscription_id` NULL; `amount_minor`, `tax_minor`, `currency`; `status` (`pending`/`requires_action`/`succeeded`/`failed`/`expired`/`refunded`/`needs_review`); `provider_checkout_id`, `provider_payment_id`, `provider_invoice_id`; `invoice_number`, `invoice_url`, `receipt_url`, `payment_method_summary`; `failure_code`; `refunded_minor`; `created_at`, `paid_at` | Order and payment in one row. Partial uniques on `(provider, provider_payment_id)` and `(provider, provider_invoice_id)` where not null |
| `ledger_grants` (lots) | `id`; `organization_id`; `unit` (`min`); `amount`; `remaining`; `source` (`trial`/`pack`/`subscription`/`auto_topup`/`admin`/`migration`); `payment_id`, `subscription_id` NULL; `expires_at`; `revoked_at`; `created_at` | `CHECK (remaining >= 0 AND remaining <= amount)`. Index `(organization_id, expires_at) WHERE remaining > 0`. `remaining` is a cache of the ledger, changed only in the same transaction as the entries that explain it |
| `ledger_transactions` | `id BIGSERIAL`; `organization_id`; `kind` (`grant`/`usage`/`expiry`/`refund`/`adjustment`/`payment`); `idempotency_key TEXT UNIQUE`; `ref_type`, `ref_id`; `actor_user_id` NULL; `memo`; `meta JSONB`; `created_at` | Append-only |
| `ledger_entries` | `id BIGSERIAL`; `txn_id` FK; `organization_id`; `account`; `unit`; `amount NUMERIC(18,3)`; `grant_id` NULL; `created_at` | Append-only. Index `(organization_id, account, id)` |
| `usage_reservations` | `id`; `organization_id`; `workflow_run_id UNIQUE`; `minutes`; `status` (`held`/`settled`/`released`); `expires_at`; `created_at`, `settled_at` | Index `(organization_id) WHERE status='held'` |
| `provider_webhook_events` | `id BIGSERIAL`; `provider`; `event_id`; `livemode`; `type`; `occurred_at`; `payload JSONB`; `status` (`pending`/`processed`/`ignored`/`failed`); `attempts`; `last_error`; `received_at`, `processed_at` | **Unique `(provider, event_id)`**. Payload pruned after 90 days (contains PII) |
| `trial_grants` | `organization_id UNIQUE`; `user_id`; `email_hash UNIQUE`; `device_hash` (indexed); `ip INET`; `days`, `minutes`; `granted_at` | Abuse lookups only |

Not created (deliberately): a `billing_customers` table (the gateway customer id lives on `billing_accounts`; rebinding history goes to `admin_audit_log`), a separate `orders` table, an `entities` table (two entities are a constant in code).

### 2.2 Ledger rules (double entry, append only)

- `account` values: `wallet` (the org's balance), `issued`, `consumed`, `expired` (platform-side contras for minutes), `clearing`, `revenue`, `tax` (money).
- `unit` is `min` or an ISO currency code. **Phase 4B needs no enum change:** a money-credit wallet is simply `account='wallet'` with `unit='USD'` (or the org's currency), and lots get `unit=<currency>`. Nothing else about 4B is designed here.
- Every transaction's entries sum to zero per unit. Enforced by a deferred constraint trigger on `ledger_entries` (checked at commit).
- `UPDATE` and `DELETE` on `ledger_transactions` and `ledger_entries` are rejected by trigger. Corrections are new reversing transactions.
- `idempotency_key` is the exactly-once guard on our side. Insert the transaction row first with `ON CONFLICT DO NOTHING`; if nothing was inserted, the work was already done: return without touching anything.

| Event | Entries | Idempotency key |
|---|---|---|
| Grant N minutes (purchase, renewal, top-up, trial, admin) | `wallet +N` (with `grant_id`), `issued -N` | `grant:payment:{payments.id}` / `grant:trial:{org_id}` / `grant:admin:{audit_id}` |
| Money received (gross g, tax t) | `clearing +g`, `revenue -(g-t)`, `tax -t` in the payment currency | `pay:{payments.id}` |
| Usage of x minutes by a run | per lot consumed: `wallet -x_i` (with `grant_id`), `consumed +x_i` | `usage:run:{workflow_run_id}` |
| Lot expires with r left | `wallet -r` (with `grant_id`), `expired +r` | `expire:grant:{grant_id}` |
| Refund / clawback | reversal of the money entries; `wallet -r`, `issued +r` for revoked minutes | `refund:{provider_refund_id}` |

Invariants (the reconciliation check, section 8.3):

1. For every transaction and unit: `SUM(amount) = 0`.
2. For every lot: `SUM(wallet entries WHERE grant_id = lot.id) = lot.remaining`.
3. For every org: balance = `SUM(remaining)` of lots that are unexpired and not revoked.

### 2.3 Balance

`available = SUM(lots.remaining WHERE expires_at > now AND revoked_at IS NULL) - SUM(reservations.minutes WHERE status='held' AND expires_at > now)`

Lots are consumed first-expiring-first (as today). A lot past `expires_at` is ignored immediately by the timestamp filter; a 15-minute cron posts the `expiry` transaction and zeroes `remaining` (bookkeeping only, never a correctness dependency).

### 2.4 Reservation at call start, settle at call end

All three operations run in one DB transaction that begins with `SELECT ... FROM billing_accounts WHERE organization_id = :org FOR UPDATE`. That row lock serializes every balance change for one org and is what stops concurrent overdraw.

| Step | When | What |
|---|---|---|
| **Reserve** | `authorize_workflow_run_start` (replaces the check at `quota_service.py:740`) | If a reservation for this `workflow_run_id` exists, return it (the gate is called more than once for some runs). Compute `available`. If `<= 0`: deny (`plan_required` / `minutes_exhausted` / `trial_expired`). Else insert a reservation for `min(available, hold)` where `hold` = the workflow's `max_call_duration` in minutes (default 5, cap 20; `api/schemas/workflow_configurations.py`), `expires_at = now + hold + 10 min` |
| **Settle** | `process_workflow_completion` (replaces `deduct_completed_run`) | Insert the `usage:run:{id}` transaction (idempotent). Consume actual minutes (`usage_info.call_duration_seconds / 60`, 3 decimals) from lots with `remaining > 0`, earliest expiry first. Mark the reservation `settled`. If the call ran longer than the balance, take what is left and record `meta.overage_minutes` (forgiven, as today, but now bounded to one call's tail). After commit: enqueue the auto top-up check |
| **Release** | Settle with zero minutes; the campaign dispatcher's dial-failure path; otherwise the TTL | Mark `released`. Expired holds stop counting automatically, so a lost release can never lock minutes for more than `hold + 10 min` |

Special cases:

- `workflow_run_id is None` (pre-checks such as "start campaign"): check only, no reservation.
- Text chat: gated by `available > 0`, no hold, no charge (unchanged behaviour).
- Super admins: unlimited, skip everything (`wallet.call_is_unlimited`, unchanged).
- **Fail closed.** If the billing tables cannot be read, the run is refused. Today's fail-open in `plan_minutes_block_reason` is removed; the same database serves the call itself, so failing open bought nothing.

---

## 3. Provider abstraction

Location: `api/services/billing/providers/{base,stripe,razorpay,fake}.py`. Two real adapters plus a fake for tests. No registry beyond a dict.

### 3.1 Protocol

```python
class PaymentProvider(Protocol):
    code: str                      # "stripe" | "razorpay"
    livemode: bool                 # derived from the configured key, never from config flags
    supports_off_session: bool     # auto top-up available? stripe True, razorpay False (v1)

    async def ensure_customer(self, *, account, email: str, name: str | None) -> str
    async def ensure_price(self, *, plan, plan_price) -> str
    async def create_checkout(self, *, payment, plan, plan_price, customer_id: str,
                              return_urls: ReturnUrls) -> CheckoutSession          # one-time pack
    async def create_subscription_checkout(self, *, payment, plan, plan_price,
                              customer_id: str, return_urls: ReturnUrls) -> CheckoutSession
    async def create_setup_checkout(self, *, payment, customer_id: str, currency: str,
                              return_urls: ReturnUrls) -> CheckoutSession          # save/change method
    async def set_cancel_at_period_end(self, provider_subscription_id: str, cancel: bool) -> None
    async def set_default_payment_method(self, *, customer_id: str, provider_pm_id: str,
                              provider_subscription_id: str | None) -> None
    async def detach_payment_method(self, provider_pm_id: str) -> None
    async def charge_off_session(self, *, payment, plan_price, customer_id: str,
                              provider_pm_id: str) -> ChargeResult   # succeeded|processing|requires_action|failed
    async def refund(self, *, provider_payment_id: str, amount_minor: int | None,
                     idempotency_key: str) -> Refund
    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> RawEvent  # raises InvalidSignature
    async def normalize(self, raw: RawEvent) -> list[NormalizedEvent]              # may call the gateway
```

`CheckoutSession = {provider_checkout_id, url}`. Both gateways return a hosted URL, so the UI flow is identical: redirect, come back, poll the order.

Rules for every adapter call:

- Amount and currency come from `plan_prices`, never from the client.
- Every create/charge/refund call sends a gateway idempotency key derived from `payments.id`.
- Our `payments.id` goes into the gateway object's metadata/notes as `order_id` and is the only thing used to match events back.
- `ensure_customer` / `ensure_price` recreate the object when the stored id was made in the other mode (`livemode` mismatch) or the gateway answers "no such object". This is what makes the sandbox-to-live key swap work with no data fix.

### 3.2 Normalized events

One dataclass: `type, provider, provider_event_id, occurred_at, livemode, order_id, provider_customer_id, provider_payment_id, provider_subscription_id, provider_invoice_id, amount_minor, tax_minor, currency, period_start, period_end, payment_method (summary dict), failure_code, attempt, action_url, invoice_url`.

| Normalized type | Effect in our system (applied in one DB transaction, section 4) |
|---|---|
| `payment.succeeded` | Payment `succeeded`; money entries; grant the plan's minutes (packs: expires `now + validity_days`; top-ups: same) |
| `payment.failed` | Payment `failed` with `failure_code`; for `auto_topup`: `auto_topup_failures += 1`, disable at 2 |
| `payment.action_required` | Payment `requires_action`, keep `action_url`; email + banner |
| `subscription.renewed` | Upsert subscription `active` with the new period; create the `subscription_initial`/`subscription_renewal` payment (unique on invoice id); money entries; grant minutes expiring at `period_end` |
| `subscription.past_due` | Subscription `past_due`; dunning email (attempt n) |
| `subscription.updated` | Sync `cancel_at_period_end`, status, period. Ignored if `occurred_at < last_event_at` |
| `subscription.canceled` | Subscription `canceled`; email; recompute status (often `read_only`) |
| `payment_method.saved` | Upsert `payment_methods`; set account default if none or if this came from a setup checkout |
| `payment_method.removed` | Mark `detached`; clear default if it was the default |
| `refund.succeeded` | `refunded_minor += x`; reverse money entries; full refund revokes that lot's remaining minutes |
| `dispute.opened` | Payment `needs_review`; disable auto top-up; alert super admins |

### 3.3 Stripe adapter (UK/EU entity)

Decisions:

| Question | Decision | Why |
|---|---|---|
| Checkout or Payment Element? | **Stripe-hosted Checkout (redirect) for everything**: `mode=payment` (packs), `mode=subscription`, `mode=setup` (save/change the default method) | No Stripe.js, no card fields on our pages (PCI SAQ-A), SCA handled by Stripe, Apple Pay / PayPal / Revolut Pay appear automatically, and Apple Pay needs no domain verification on Stripe's hosted page. The existing code already uses Checkout |
| SetupIntents | Yes, through Checkout `mode=setup` (it creates the SetupIntent). On completion the method becomes `customer.invoice_settings.default_payment_method` and the live subscription's default | Same redirect flow as buying |
| Payment method list | Do not send `payment_method_types`; let Stripe's dynamic payment methods pick what is eligible for the currency and mode | PayPal and Revolut Pay do not support every currency (for example AED); Stripe hides them where they cannot be used |
| Subscriptions | Stripe Subscriptions, created by Checkout. Minutes are granted on `invoice.paid`, never on session completion | One rule covers the first period and every renewal |
| Auto top-up | A one-off **Stripe Invoice paid off-session** (`invoiceitem` + `invoice` + `pay` with `off_session=true`). Stripe creates and confirms the PaymentIntent underneath | Gives tax and a legal invoice for free, and SCA recovery needs no code: when the bank demands 3DS the invoice goes to `invoice.payment_action_required` and its `hosted_invoice_url` is the page where the user authenticates |
| SCA / 3DS on renewals | Same event, same hosted invoice link | - |
| Customer Portal | **Not used** | It has no Razorpay equivalent and cannot manage auto top-up. Our own page is four small endpoints |
| Dunning | Stripe's retry schedule + "cancel subscription when retries are exhausted". We send our own emails on each failure event | No dunning cron of our own |
| SDK | Keep raw httpx as in `stripe_client.py`; pin the API version with a `Stripe-Version` header (constant in code) | House style, no new dependency |
| Invoices | Stripe is the legal document for this entity: `invoice_creation[enabled]=true` on pack checkouts; subscriptions and top-ups have invoices natively. We store `invoice_url` | `invoice_pdf.py` is not used for Stripe purchases |

Checkout parameters (all modes): `customer`, `client_reference_id = payments.id`, `metadata[order_id]`, `success_url = {UI_APP_URL}/billing?order={id}`, `cancel_url = {UI_APP_URL}/billing?checkout=cancelled`, `billing_address_collection=required`, `customer_update[address]=auto`, `customer_update[name]=auto`, `tax_id_collection[enabled]=true`, `automatic_tax[enabled]=<STRIPE_AUTOMATIC_TAX>`. Payment mode adds `payment_intent_data[setup_future_usage]=off_session` (so the method can be used for auto top-up) and `invoice_creation[enabled]=true`. Subscription mode adds `subscription_data[metadata][order_id]`.

Stripe event mapping:

| Stripe event | Normalized |
|---|---|
| `checkout.session.completed` (`mode=payment`, paid), `checkout.session.async_payment_succeeded` | `payment.succeeded` + `payment_method.saved` |
| `checkout.session.completed` (`mode=subscription`) | `subscription.updated` (links our order to the Stripe subscription) + `payment_method.saved` |
| `checkout.session.completed` (`mode=setup`) | `payment_method.saved` (as new default) |
| `checkout.session.async_payment_failed`, `checkout.session.expired` | `payment.failed` |
| `invoice.paid` (subscription) | `subscription.renewed` |
| `invoice.paid` (top-up invoice, has `metadata.order_id`) | `payment.succeeded` |
| `invoice.paid` (pack invoice made by Checkout) | none; only attaches `invoice_url` to the payment |
| `invoice.payment_failed` | `subscription.past_due` (subscription) or `payment.failed` (top-up) |
| `invoice.payment_action_required` | `payment.action_required` |
| `customer.subscription.updated` | `subscription.updated` |
| `customer.subscription.deleted` | `subscription.canceled` |
| `payment_method.detached` | `payment_method.removed` |
| `payment_method.updated`, `payment_method.automatically_updated` | `payment_method.saved` (card refreshed by the network) |
| `charge.refunded` | `refund.succeeded` |
| `charge.dispute.created` | `dispute.opened` |

Builder must verify against the docs of the pinned API version (field paths moved in 2025 versions): how an invoice points at its subscription and payment intent, and that `currency` is required for `mode=setup` with dynamic payment methods.

### 3.4 Razorpay adapter (Indian entity, INR)

| Question | Decision |
|---|---|
| One-time packs | Razorpay **Payment Links** (hosted page, `callback_url` back to `/billing?order=`). UPI, Indian cards, netbanking. `notes.order_id = payments.id` |
| Auto-renew | **Razorpay Subscriptions** with the mandate authorised at first checkout on Razorpay's hosted subscription page (`short_url`). This covers **UPI Autopay and cards with e-mandate** through one API; Razorpay registers the mandate, sends the RBI pre-debit notification and retries failed debits |
| Why not card-only auto-renew | UPI is how most Indian customers pay. UPI Autopay through Subscriptions costs us no extra code compared with card mandates, because the same webhooks arrive for both |
| UPI Autopay limit | Recurring UPI debits above the regulatory per-debit cap need extra authentication. If a plan's INR price is above the cap, the hosted page offers card mandate only. Builder confirms the current cap in Razorpay's docs and documents it in the plan editor hint |
| Users who will not give a mandate | They buy packs (one-time UPI). We send low-balance and expiry emails with a pay link. There is no "manual renew" variant of a subscription |
| Auto top-up | **Not available in v1** (`supports_off_session = False`). An on-demand debit against an Indian mandate requires a pre-debit notice roughly a day ahead, so it cannot rescue a balance that is running out now. Indian orgs get the low-balance email + link; the settings UI says so |
| Changing the payment method | The mandate belongs to the subscription. v1: cancel at period end and subscribe again |
| International cards | Left **disabled** on the Razorpay account. This is the main guard against buying the INR price from abroad |
| Invoices | Our `invoice_pdf.py`, extended with the Indian entity's seller block and GST lines (legal details are open, section 9.4) |

Razorpay event mapping: `payment_link.paid` -> `payment.succeeded`; `payment.failed` -> `payment.failed`; `subscription.authenticated` -> `subscription.updated` + `payment_method.saved`; `subscription.charged` -> `subscription.renewed`; `subscription.pending` -> `subscription.past_due`; `subscription.halted`, `subscription.cancelled`, `subscription.completed` -> `subscription.canceled`; `refund.processed` -> `refund.succeeded`. Signature: HMAC-SHA256 of the raw body with the webhook secret, header `X-Razorpay-Signature`; dedupe key is the `x-razorpay-event-id` header.

Builder must verify in Razorpay's current docs before coding: (a) Payment Links and Subscription Links are enabled for the account and return to `callback_url`; (b) whether a cancellation scheduled for cycle end can be undone. If it cannot, "resume" returns `409 not_supported` for Razorpay; (c) the required `total_count` for long-running subscriptions; (d) auto-capture is on.

---

## 4. Webhook handling

Route: `POST /api/v1/billing/webhooks/{provider}` (no auth; the signature is the auth). `POST /plans/stripe/webhook` forwards to it until removed.

| Stage | Where | Behaviour |
|---|---|---|
| 1. Verify | route | Read the **raw** body. `provider.verify_webhook`. Bad signature -> `400 invalid_signature`. Unknown provider -> `404`. Provider not configured -> `503` |
| 2. Persist | route -> `db/` | `INSERT ... ON CONFLICT (provider, event_id) DO NOTHING`. Duplicate -> `200` immediately |
| 3. Enqueue | route | ARQ job `process_billing_webhook(event_row_id)` with `_job_id = "bwh:{id}"`. Respond `200` (nothing slow happens in the request) |
| 4. Normalize | ARQ job | `provider.normalize(raw)` (gateway lookups allowed here, outside any DB transaction) |
| 5. Apply | ARQ job -> `db/` | **One DB transaction**: lock the event row (`FOR UPDATE SKIP LOCKED`); if already `processed`, stop; lock the org's `billing_accounts` row; apply every normalized event (section 3.2); mark the event `processed`. Either all of it commits or none |
| 6. Retry | ARQ | On exception: `attempts += 1`, store `last_error`, retry with backoff (30 s, 2 min, 10 min, 1 h, 6 h). After 5 attempts: `failed`, shown in the super-admin list with a retry button |
| 7. Sweep | ARQ cron, every 5 min | Re-enqueue events still `pending` after 2 minutes (lost job, worker restart). Same pattern as `sweep_webhook_deliveries` |

Exactly-once is guaranteed twice over: the unique `(provider, event_id)` stops a redelivered event, and the ledger `idempotency_key` stops two different events (or a retry after a partial failure) from granting the same thing.

Ordering: events are not assumed to arrive in order. Grants are keyed by payment/invoice, so order cannot change money or minutes. Subscription state uses `last_event_at`: an older event never overwrites newer state.

Safety checks inside Apply:

- `event.livemode` must equal the adapter's `livemode`; otherwise mark `ignored` (a test event can never credit a live account).
- The org is resolved from **our own rows** (`payments.id` from metadata, or `subscriptions.provider_subscription_id`, or `billing_accounts.provider_customer_id`). If metadata names an org that does not match the customer's org, the event fails.
- `amount_minor` and `currency` in a success event must equal the `payments` row (plus tax). Mismatch -> payment `needs_review`, no grant.
- A second live subscription for one org (two checkouts completed at once) hits the partial unique index: payment `needs_review`, super admin refunds through the admin endpoint. Rare; not automated.

Not built: a return-visit "confirm with the gateway" path (today's `/plans/confirm`). The UI polls `GET /billing/orders/{id}`; in local development use `stripe listen --forward-to`.

---

## 5. Trial and read-only mode

### 5.1 State machine

Status is **derived from facts on every check**; the stored `billing_accounts.status` is only a cache used to detect transitions (to send each email once) and to list orgs in admin.

| Status | Rule (first match wins) | Start calls/runs | Create or edit | Read |
|---|---|---|---|---|
| `past_due` | Live subscription in dunning | Yes, while minutes remain | Yes | Yes |
| `active` | Live subscription, or an unexpired paid lot with minutes left | Yes, while `available > 0` | Yes | Yes |
| `trialing` | Unexpired trial lot with minutes left, never paid | Yes | Yes | Yes |
| `read_only` | None of the above | No | No | Yes |

```
signup --trial granted--> trialing --buys--> active --renewal fails--> past_due --pays--> active
   |                         |                  |                          |
   +--trial denied--> read_only <--14 days or minutes used                 +--retries exhausted--> read_only (if no minutes left)
                         ^   |                  |
                         |   +--buys--> active  +--cancel at period end, period ends, no minutes--> read_only
                         +----------------------+
```

"14 days or the minutes cap, whichever ends first" needs no special code: the trial is one lot of `trial.minutes` that expires at `now + trial.days`.

Scope of the write gate (read-only): **customer orgs only** (`organizations.org_type = 'customer'`). Partner orgs keep today's behaviour (calls need minutes; editing is never blocked). Super admins are never gated.

Consequence to be aware of: a paying customer who uses every minute and has no live subscription also becomes `read_only` until they buy again (one rule, no special cases). A subscriber who runs out mid-period stays `active` and can edit, but cannot call until they top up.

### 5.2 Trial

Config in `platform_configurations`, key `billing.trial` (super admin edits, no deploy): `{"enabled": true, "days": 14, "minutes": 30, "max_per_ip_per_day": 3, "blocked_email_domains": [...]}`. Changes apply to trials granted afterwards; a running trial keeps its terms (super admin can extend one org through the admin endpoint).

Granted in `create_self_signup_account` (after the email is proven by OTP or OAuth). One trial per person:

| Signal | Check | On hit |
|---|---|---|
| Email | Normalise (lower case, drop `+tag`, drop dots for gmail), SHA-256, unique in `trial_grants.email_hash` | No trial |
| Disposable domain | Domain in `blocked_email_domains` | No trial |
| Device | Signed, httpOnly, 1-year cookie `v42_tid` set at signup; its hash must not exist in `trial_grants.device_hash` | No trial |
| IP | More than `max_per_ip_per_day` trials from this IP in 24 h (Redis counter through the existing `rate_limiter`) | No trial |
| Card | Cannot gate the trial because the trial takes no card. `payment_methods.fingerprint` is stored; the admin org view shows "same card used by N other orgs" | Signal for a human, no automatic action |

A denied trial still creates the account. It starts `read_only` with `trial_denied_reason`, and the UI says "A free trial has already been used. Choose a plan to start." Signup itself is never blocked.

Emails (housekeeping cron, each sent once using the cached status and a `meta` marker): day 7, day 12, trial ended. Banner from day 1.

### 5.3 Enforcement points

| # | What is blocked in `read_only` | Where | How |
|---|---|---|---|
| 1 | Every call, test call, web call, text chat, campaign dial, public-API and embed run, inbound call | `authorize_workflow_run_start` (`api/services/quota_service.py:740`), already the single choke point for all 14 call sites | Reserve fails -> `QuotaCheckResult(error_code=...)`. Codes: `trial_expired`, `minutes_exhausted`, `plan_required`. Refused calls still go to `plan_blocked_calls` |
| 2 | Campaign that hits the gate mid-run | `api/services/campaign/campaign_call_dispatcher.py:251` | Pause the campaign with a reason and return the claimed queued runs, instead of failing each contact |
| 3 | Creating or changing billable work: workflows (create, duplicate, update, publish), campaigns (create, start, resume), telephony configurations and phone numbers, tools, knowledge-base uploads, embed tokens, agent triggers, API keys, credentials, calendar connections, folders | Dependency `require_billing_write` in `api/services/billing/access.py`, added to every user-authenticated `POST`/`PUT`/`PATCH` route in those routers. `DELETE` and all `GET` stay allowed (people may view and clean up their data) | `402` with `{"code": "billing_read_only", "message": ..., "upgrade_url": "/billing"}` |
| 4 | Always allowed | `auth/*`, `billing/*`, `plans/*`, user profile, organization read, downloads of recordings/transcripts/reports | Explicit allowlist |

Guard against a forgotten route: a test walks `app.routes` and fails if any non-GET, non-DELETE route under `/api/v1` is neither gated nor on the allowlist. Provider webhooks (telephony, billing) are on the allowlist; they are covered by row 1.

The gate is behind flag `billing.flags.read_only_enforced` (off until the UI banner ships).

### 5.4 UI states

| State | Banner (app shell) | Controls |
|---|---|---|
| `trialing` | "Free trial: N days and M minutes left. Upgrade" | Everything enabled |
| `active`, low balance | "M minutes left" + Top up (shown under the auto top-up threshold or 10% of the last grant) | Enabled |
| `active`, zero minutes | "You are out of minutes. Calls are paused." + Top up | Editing enabled; call buttons open the upgrade dialog |
| `past_due` | "We could not renew your plan. Update your payment method" (+ "Authenticate payment" when `action_url` exists) | Enabled |
| `read_only` | "Your trial has ended. Your agents, calls and recordings are safe and viewable. Choose a plan to continue." (wording differs for lapsed payers) | Create/edit/start buttons disabled with a tooltip; any `402 billing_read_only` opens the existing `PlanRequiredDialog` |

---

## 6. API contracts

Client routes need `get_user`; the org is `user.selected_organization_id`. Paying, changing methods and changing settings need `require_billing_admin`: the org's creator (`organizations.created_by_user_id`), a `partner_admin` of that org, or a super admin. Everyone in the org may read.

### 6.1 Client: `/api/v1/billing`

| Route | Request | 200 response | Errors |
|---|---|---|---|
| `GET /state` | - | `{status, can_start_runs, can_write, minutes: {available, reserved, next_expiry}, trial: {active, ends_at, minutes_total, minutes_left} \| null, trial_denied_reason, subscription \| null, country, currency, country_locked, provider, default_payment_method \| null, auto_topup: {supported, enabled, threshold_minutes, plan_price_id, monthly_cap}, action_url \| null}` | - |
| `GET /plans` | - | `{currency, country, country_source: "account"\|"ip"\|"default", plans: [{plan_id, plan_price_id, name, description, kind, interval, minutes, validity_days, price: {amount_minor, currency}}]}` | - |
| `PUT /profile` | `{country, name?, address?, tax_id?}` | state | `409 country_locked`, `409 region_mismatch` (includes `allowed_country`), `422` |
| `POST /checkout` | `{plan_price_id}` | `{order_id, checkout_url}` | `403 not_billing_admin`, `404 plan_not_found`, `409 currency_mismatch`, `409 subscription_exists`, `409 region_mismatch`, `422 billing_country_required`, `429`, `502 provider_error`, `503 provider_not_configured` |
| `GET /orders/{order_id}` | - | `{order_id, status, kind, minutes_granted, invoice_url}` | `404` |
| `GET /subscription` | - | `{status, plan, price, current_period_end, cancel_at_period_end, provider} \| null` | - |
| `POST /subscription/cancel` | `{at_period_end: true}` | subscription | `404 no_subscription` |
| `POST /subscription/resume` | - | subscription | `404`, `409 not_supported`, `409 already_ended` |
| `GET /payment-methods` | - | `[{id, type, brand, last4, exp_month, exp_year, is_default}]` | - |
| `POST /payment-methods/setup` | - | `{order_id, checkout_url}` | `409 not_supported`, `503` |
| `POST /payment-methods/{id}/default` | - | list | `404` |
| `DELETE /payment-methods/{id}` | - | `204` | `404`, `409 method_in_use` (default while a subscription or auto top-up is live) |
| `PUT /auto-topup` | `{enabled, threshold_minutes, plan_price_id, monthly_cap}` | state | `409 no_default_payment_method`, `409 not_supported`, `422` (price must be an active pack in the org's currency) |
| `GET /ledger?cursor=&limit=` | - | `{entries: [{id, created_at, kind, minutes_delta, ref_type, ref_id, memo}], next_cursor}` (wallet entries only) | - |
| `GET /invoices` | - | `[{payment_id, paid_at, amount_minor, tax_minor, currency, description, invoice_number, invoice_url}]` | - |
| `GET /invoices/{payment_id}/pdf` | - | Stripe: `302` to Stripe's PDF. Razorpay and legacy: our PDF | `404` |

Kept and re-pointed at the ledger: `GET /plans/my-wallet` (same shape plus `trial`), `GET /plans/blocked-calls`, `GET /plans/purchases/{id}/invoice` (legacy invoices).

### 6.2 Super admin

All require `get_superuser`; every write adds an `admin_audit_log` row with before/after.

| Route | Purpose |
|---|---|
| `POST /plans/admin/plans`, `PUT /plans/admin/plans/{id}` (existing, extended) | Body gains `kind`, `interval`, `prices: [{currency, amount_minor}]`. `PUT` diffs the price list: changed amount = deactivate + insert. `422 unsupported_currency`, `422 inr_requires_razorpay_min` (gateway minimum charge) |
| `GET /plans/admin/overview` (existing, extended) | Adds `prices` per plan, `providers_configured: {stripe, razorpay}`, `livemode` |
| `GET /billing/admin/settings`, `PUT /billing/admin/settings` | `billing.trial`, `billing.regions` (currency -> country list; anything unlisted is USD), `billing.flags` (`ledger_reads`, `read_only_enforced`) |
| `GET /billing/admin/orgs/{org_id}` | State, lots, last 50 ledger entries, payments, subscription, shared-card signal |
| `POST /billing/admin/orgs/{org_id}/adjust` | `{minutes, expires_at?, reason}`: positive = grant a lot, negative = clawback |
| `POST /billing/admin/orgs/{org_id}/extend-trial` | `{days?, minutes?, reason}` |
| `POST /billing/admin/orgs/{org_id}/rebind` | `{country, reason}`; `409 subscription_active` |
| `POST /billing/admin/payments/{id}/refund` | `{amount_minor?, revoke_minutes: bool, reason}` |
| `GET /billing/admin/webhook-events?status=`, `POST /billing/admin/webhook-events/{id}/retry` | Failed events |
| `GET /billing/admin/reconciliation` | Latest report (section 8.3) |

### 6.3 Webhooks

`POST /api/v1/billing/webhooks/stripe`, `POST /api/v1/billing/webhooks/razorpay` -> `200 {"received": true}` | `400 invalid_signature` | `404` | `503`.

### 6.4 Gateway and entity binding, geo pricing

| Step | Rule |
|---|---|
| IP country | Header named by `BILLING_COUNTRY_HEADER` (set to `CF-IPCountry` when the site is behind Cloudflare, proxied DNS or tunnel; the browser calls the API directly, so the header reaches FastAPI). Used **only** when the env var is set, because anyone can forge the header if Cloudflare is not in front. Not set or value `XX`/`T1`: country unknown -> `BILLING_DEFAULT_COUNTRY` (default `US`) for display |
| Display currency before binding | `billing.regions` maps country -> currency; unlisted -> USD. `GET /billing/plans` shows that list with `country_source: "ip"` |
| Entity | Country `IN` -> entity `in` (Razorpay, INR). Anything else -> entity `uk` (Stripe) |
| Plan visibility | A plan is offered when it has an active price in the org's currency. Stripe-entity orgs fall back to the USD price if their currency has none. No fallback for INR |
| **Binding** | Happens at the first checkout, when the user confirms the billing country (`PUT /billing/profile`). The account stores `country`, `currency`, `entity`; on the first successful payment `bound_at` is set and the three are **locked** |
| Arbitrage rule 1 (binding) | The chosen billing country is accepted only if it maps to the same currency as the IP country, or the IP country is unknown, or the target currency is USD. Otherwise `409 region_mismatch` with `allowed_country` (they may proceed at the price list of where they are, or contact support) |
| Arbitrage rule 2 (instrument) | Razorpay has international cards off, so INR can only be paid with Indian instruments. On Stripe, after the first payment, if the card's issuing country maps to a different currency than the account's and the account is not USD, set `region_flag` for super-admin review. No automatic refund or block |
| After binding | IP is never checked again (travel and VPNs do not break a paying customer) |
| Country changes, same currency | Self-serve address edit |
| Country changes, different currency or entity | Super-admin `rebind`: requires no live subscription (cancel at period end first). Existing minutes stay (the ledger does not care which gateway sold them). A new gateway customer is created; old ids go to the audit log; saved methods on the old gateway are detached |

Not built: per-region prices finer than currency (for example two different USD price lists), FX conversion, and automatic Radar rules.

---

## 7. UI screens

API access follows the existing thin-wrapper pattern (`ui/src/lib/plansApi.ts`): new `ui/src/lib/billingApi.ts`. No Stripe.js or Razorpay script is loaded anywhere.

| Screen | Path / file | Contents |
|---|---|---|
| Billing page (replaces the MPS credits page) | `ui/src/app/billing/page.tsx`, parts in `ui/src/components/billing/` | Tabs: **Overview** (minutes available, next expiry, status, subscription card with renew date and Cancel/Resume, trial card), **Plans** (subscription plans and packs priced in the org currency; billing-country step on first purchase), **Payment methods**, **Invoices**, **Usage** (ledger) |
| Checkout | redirect only | "Buy" -> `POST /billing/checkout` -> gateway page -> back to `/billing?order=<id>` -> poll `GET /billing/orders/{id}` every 2 s for 30 s -> success card, or "Payment received, minutes will appear shortly" |
| Payment methods | tab | List with default badge; "Add or change" -> setup checkout; Make default; Remove. Razorpay orgs: shows the mandate and the note that changing it means re-subscribing |
| Auto-renew and top-up settings | Overview tab cards | Auto-renew switch = cancel/resume. Auto top-up: switch, threshold (minutes), pack picker, monthly cap. Disabled with an explanation for Razorpay orgs and when no default method is saved |
| Trial banner / read-only banner | `ui/src/components/billing/BillingBanner.tsx`, mounted in `ui/src/components/layout/AppLayout.tsx`; state from a small `BillingProvider` context that calls `GET /billing/state` | States in section 5.4 |
| Read-only handling | `ui/src/lib/apiClient.ts` interceptor, `ui/src/lib/planRequired.ts` | React to `402` + `billing_read_only` and to the `plan_required` family **by code**, not by message text |
| `/plans` | `ui/src/app/plans/page.tsx` | Redirect to `/billing?tab=plans` |
| Super-admin plan editor | `ui/src/app/superadmin/plans/page.tsx` | Plan form gains Kind (pack/subscription), Interval, and a **price list table** (currency, amount, add/remove row). The calculator's USD figure pre-fills the USD row. Warning when a subscription plan has no INR price (hidden for India). Mode badge: TEST or LIVE |
| Super-admin billing settings | new section on the same page | Trial days/minutes/abuse limits, region map, the two flags, failed webhook events, reconciliation result |
| Super-admin org billing | `ui/src/app/superadmin/users/[id]/page.tsx` and `partners/[id]/page.tsx` (existing detail pages) | State, adjust minutes, extend trial, rebind, refund |

---

## 8. Migration of existing purchases and balances

### 8.1 Order of events

| Step | What | Reads come from |
|---|---|---|
| 1 | Deploy schema + ledger code. Nothing uses it | old |
| 2 | Deploy **dual write**: inside `plan_client.deduct_usage` and `mark_purchase_paid`, in the *same DB transaction*, lock the org's `billing_accounts` row and, if `ledger_since IS NOT NULL` for that org, mirror the change into the ledger (in a SAVEPOINT: a mirror failure is logged and never breaks the old path) | old |
| 3 | Run the backfill (`python -m scripts.billing_backfill`) | old |
| 4 | Reconciliation runs nightly and on demand; fix any drift | old |
| 5 | Clean for 3 days -> super admin sets `billing.flags.ledger_reads = true`. From here the gate reserves and settles on the ledger, `my-wallet` reads the ledger, and the old tables stop being written | **ledger** |
| 6 | New checkout, subscriptions, trial, read-only gate ship on top | ledger |
| 7 | Cleanup slice removes the old write paths | ledger |

`billing_accounts.ledger_since` (one extra nullable timestamp column) marks the instant an org was backfilled. Because the backfill and the dual-write hook both hold the same row lock, every run is either inside the backfill snapshot or mirrored afterwards, never both and never neither.

### 8.2 Backfill (per org, one transaction, re-runnable)

1. Lock `billing_accounts` (create it) and the org's `plan_purchases` rows `FOR UPDATE`. Skip the org if `ledger_since` is set.
2. For each paid purchase: insert a `payments` row (`kind='migration'`, `provider='stripe'`, `status='succeeded'`, amount and currency from the purchase, `livemode` per open question Q1, legacy invoice number kept); insert a lot (`source='migration'`, `amount = minutes`, `remaining = minutes`, `expires_at`); post the grant (`mig:grant:{purchase_id}`).
3. Post the difference: `used = minutes - minutes_remaining` as one aggregated usage transaction (`mig:usage:{purchase_id}`); if the purchase is already expired, post `minutes_remaining` as an expiry (`mig:expire:{purchase_id}`). `plan_usage` rows are **not** replayed one by one (they are not linked to a purchase and are already inside the aggregate).
4. Seed `plan_prices`: one active USD row per plan from `price_usd_cents`.
5. Set `ledger_since = now()`.
6. Optional flag `--grant-trial-to-existing`: customer orgs with no purchase get a fresh trial lot dated from the cutover, so nobody turns read-only by surprise. Recommended.

### 8.3 Reconciliation check

Function in `db/` + script `--check` + nightly cron + admin endpoint. Per org, tolerance 0.001 minute:

| Check | Expectation |
|---|---|
| A | Old `get_wallet().minutes_remaining` = sum of unexpired lot `remaining` (only meaningful until step 5) |
| B | Every transaction sums to zero per unit |
| C | Every lot: sum of its wallet entries = `remaining` |
| D | Every `succeeded` payment has exactly one grant; every grant with a `payment_id` points at a `succeeded` payment |
| E | No `held` reservation older than its `expires_at` + 1 h (stuck settle) |

Any failure is logged as an error and listed in the admin report. Flipping `ledger_reads` requires A-D clean.

### 8.4 Flags

`platform_configurations` key `billing.flags`: `ledger_reads` (default false) and `read_only_enforced` (default false). Read through one helper with a 30-second in-process cache (no cross-worker sync needed at that TTL). No other flags.

---

## 9. Security, compliance, and what the owner must configure

### 9.1 Security rules for builders

| Rule | Detail |
|---|---|
| Card data never touches us | Hosted pages only (Stripe Checkout, Razorpay Payment/Subscription Links). No card inputs, no gateway JS on our origin. Target: **PCI SAQ-A**. We store brand, last4, expiry, fingerprint, issuing country only |
| Webhooks | Raw-body HMAC verification, constant-time compare, 300 s timestamp tolerance (Stripe), secrets only from env, livemode check, events stored before processing |
| Idempotency on our side | Unique `(provider, event_id)`; unique ledger `idempotency_key`; unique `usage_reservations.workflow_run_id`; unique gateway payment and invoice ids; gateway idempotency keys derived from `payments.id` |
| Amounts | Server-side from `plan_prices` only; success events are checked against the stored amount and currency before any grant |
| Tenant isolation | Every billing query takes `organization_id`. Webhook events resolve the org from our rows, never from payload fields alone |
| Redirects | Return URLs are built from `UI_APP_URL` only |
| Admin power | Every adjust/refund/rebind/trial/price/flag change writes `admin_audit_log` with a required `reason` |
| Abuse | Rate-limit `POST /billing/checkout` and `/payment-methods/setup` per org with the existing `rate_limiter`; auto top-up has a monthly cap and stops after 2 failures |
| Keys | Use a Stripe **restricted** key limited to the objects in section 3.3. Never log keys or full webhook payloads |
| PII | Webhook payloads pruned after 90 days; billing address and tax id are org-scoped and shown only to billing admins and super admins |
| Disputes | `dispute.opened` freezes auto top-up and alerts super admins; no automatic suspension |

### 9.2 Environment variables

The code behaves the same in test and live. The mode is read from the key itself (`sk_test_`/`rk_test_` vs `sk_live_`/`rk_live_`; Razorpay `rzp_test_` vs `rzp_live_`) and stamped on every row as `livemode`. Going live = swap the values below and restart. Never mix a test key with a live webhook secret.

| Variable | Meaning |
|---|---|
| `STRIPE_SECRET_KEY` | Secret or restricted key of the UK/EU entity's Stripe account (existing) |
| `STRIPE_WEBHOOK_SECRET` | Signing secret (`whsec_...`) of the endpoint **in the same mode** as the key (existing) |
| `STRIPE_AUTOMATIC_TAX` | `true` once Stripe Tax registrations exist; default `false` |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | Indian entity's Razorpay keys |
| `RAZORPAY_WEBHOOK_SECRET` | Secret typed into the Razorpay webhook form |
| `BILLING_COUNTRY_HEADER` | `CF-IPCountry` when Cloudflare is in front; empty otherwise |
| `BILLING_DEFAULT_COUNTRY` | Fallback country for price display, default `US` |
| `BILLING_DEVICE_COOKIE_SECRET` | Signs the trial device cookie (do not reuse `OSS_JWT_SECRET`) |
| `INVOICE_COMPANY_*` (existing) | Seller block of the UK/EU entity (legacy invoices) |
| `INVOICE_IN_COMPANY_NAME`, `_ADDRESS`, `_EMAIL`, `_GSTIN` | Seller block of the Indian entity (Razorpay invoices) |
| `UI_APP_URL`, `BACKEND_API_ENDPOINT` (existing) | Return URLs and the webhook URL; must be the public HTTPS addresses in live |

No publishable key is needed (no Stripe.js).

### 9.3 Stripe dashboard checklist (repeat in test mode and live mode)

| Setting | Value |
|---|---|
| Account | Activated for the UK/EU entity; public business details, statement descriptor, Checkout branding |
| Webhook endpoint | `{BACKEND_API_ENDPOINT}/api/v1/billing/webhooks/stripe`; copy its signing secret to `STRIPE_WEBHOOK_SECRET` |
| Webhook events | `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `invoice.paid`, `invoice.payment_failed`, `invoice.payment_action_required`, `customer.subscription.updated`, `customer.subscription.deleted`, `payment_method.detached`, `payment_method.updated`, `payment_method.automatically_updated`, `charge.refunded`, `charge.dispute.created` |
| Payment methods | Cards (Visa, Mastercard, Amex), Apple Pay, Google Pay, PayPal (also request **recurring** PayPal payments; it needs Stripe's approval), Revolut Pay. Leave the rest off unless wanted |
| Apple Pay domain verification | **Not needed** while we use Stripe-hosted Checkout. Needed only if Checkout is later moved to a custom domain or card fields are embedded in our site; then register the domain under Payment method domains |
| Customer Portal | Not used. Leave unconfigured |
| Billing -> Subscriptions and emails | Retry schedule: 3 retries over about 7 days (or Smart Retries with a 1-week window). After all retries fail: **cancel the subscription**. Turn **off** Stripe's own failed-payment and expiring-card customer emails (we send ours) |
| Invoices | Invoice numbering prefix; company and tax details shown on invoices |
| Stripe Tax | Enable, set origin address, add tax registrations, pick the SaaS product tax code as default, prices "exclusive of tax". Then set `STRIPE_AUTOMATIC_TAX=true` |
| Products and prices | Do not create by hand. The app creates them on first use (`ensure_price`) |
| Radar | Defaults. Optional later: a rule on card country vs billing country |
| API version | Nothing to set; the code pins it per request |

Razorpay dashboard: live keys; webhook `{BACKEND_API_ENDPOINT}/api/v1/billing/webhooks/razorpay` with a secret and the events in section 3.4; Subscriptions product activated with **UPI Autopay and card recurring** approved; Payment Links enabled; automatic capture on; international payments **off**; GST details filled in.

### 9.4 Tax and legal: flagged, not guessed

| Topic | Design stance | Needs a human answer |
|---|---|---|
| UK/EU VAT | Prices stored tax-exclusive; Stripe Tax computes VAT; `tax_id_collection` enables B2B reverse charge | Which legal entity exactly (UK Ltd or an EU company), where it is VAT-registered, whether sales to consumers are allowed, and OSS / non-Union scheme obligations |
| India GST | INR prices tax-exclusive; GST added at checkout and shown on our invoice | GST rate and SAC code for the service, GSTIN collection for B2B buyers, e-invoicing threshold, whether Razorpay-issued invoices suffice |
| Auto-renewal consent | Stripe Checkout and Razorpay mandate pages show recurring terms | Whether extra pre-contract wording, renewal reminders or cooling-off/refund rights apply (UK/EU consumer rules; RBI e-mandate notices are Razorpay's job) |
| Trial and read-only data | Data is kept and viewable in `read_only` | Retention period for read-only orgs and release of platform-provisioned phone numbers |
| Terms | - | Refund policy and Terms of Service must exist before live keys go in |

### 9.5 Recommendation on unused minutes

Subscription minutes **expire at the end of the period they were granted for** (no rollover): simplest to explain, and it falls out of the lot model with no extra code. Pack and top-up minutes keep their own `validity_days` and are used after sooner-expiring subscription minutes (first-expiring-first). An annual plan grants the whole year's minutes at once, expiring at year end; the super admin sets the annual plan's `minutes` accordingly.

---

## 10. Build slices

Each slice is shippable and testable on its own. Tests run as in `AGENTS.md` (`api/.env.test`). Tier = cheapest model expected to do it well.

| # | Slice | Scope | Files | Depends on | Acceptance | Tier |
|---|---|---|---|---|---|---|
| 1 | **Scaffold and schema** | Migration `v42_018` with every table, trigger and constraint in section 2 (+ `ledger_since`); models; env constants; empty stub modules so later slices never share a file: three DB mixins registered in `db_client`, four routers registered in `main.py`, four task modules registered in `arq.py` | `api/alembic/versions/v42_018_billing_ledger.py`, `api/db/models.py`, `api/constants.py`, `api/db/{billing_ledger_client,billing_client,billing_events_client}.py` (stubs), `api/db/db_client.py`, `api/routes/{billing,billing_payments,billing_webhooks,billing_admin}.py` (stubs), `api/routes/main.py`, `api/tasks/{billing_webhooks,billing_housekeeping,billing_reconcile,billing_topup}.py` (stubs), `api/tasks/arq.py` | - | Migration up and down clean on the test DB; `UPDATE ledger_entries` raises; an unbalanced transaction fails at commit; existing test suite green | Sonnet |
| 2 | **Ledger core** | `ensure_account`, `grant`, `reserve`, `settle`, `release`, `post_expiries`, `billing_state` (derived status + available), ledger listing. All locking and idempotency from sections 2.2-2.4 | `api/db/billing_ledger_client.py`, `api/tests/test_billing_ledger.py` | 1 | 20 concurrent `reserve` calls on a 5-minute balance with a 5-minute hold: exactly 1 succeeds; `settle` twice changes the balance once; expired lot is ignored before the cron and zeroed after; overage recorded and balance never negative; invariants B and C hold after a randomized sequence | **Opus** |
| 3 | **Billing data access** | Plain CRUD: accounts profile, `plan_prices`, payments, subscriptions, payment methods, trial grants, webhook event store (insert-if-new, list, mark) | `api/db/billing_client.py`, `api/tests/test_billing_client.py` | 1 | Every function takes `organization_id` where the row is org-scoped; price edit deactivates + inserts; uniques enforced | Sonnet |
| 4 | **Backfill, dual write, reconciliation** | Section 8: mirror hooks in the old paths, backfill script, reconcile function, nightly cron | `api/db/plan_client.py`, `scripts/billing_backfill.py`, `api/tasks/billing_reconcile.py`, `api/tests/test_billing_migration.py` | 2 | On a fixture with active, used-up and expired purchases: checks A-D pass after backfill; a run settling concurrently with the backfill is counted exactly once; re-running the backfill changes nothing; a forced mirror failure does not break the old deduction | **Opus** |
| 5 | **Gate cutover** | Flag helper; `plan_minutes_block_reason` and `deduct_completed_run` route to reserve/settle when `ledger_reads` is on; `get_wallet` reads the ledger when on; new error codes; campaign dispatcher releases on dial failure and **pauses the campaign** on a billing refusal | `api/services/billing/settings.py`, `api/services/plans/wallet.py`, `api/services/quota_service.py`, `api/tasks/workflow_completion.py`, `api/services/campaign/campaign_call_dispatcher.py`, `api/tests/test_quota_service.py`, `api/tests/test_workflow_run_billing.py` | 4 | Flag off: behaviour identical to today (existing tests unchanged). Flag on: two simultaneous call starts on the last minute -> one refused; DB error -> refused (fail closed); campaign with no minutes ends `paused` with zero failed contacts | Sonnet |
| 6 | **Geo, profile, catalog API** | Country from header, region map, entity binding and both arbitrage rules; `GET /billing/state`, `GET /billing/plans`, `PUT /billing/profile`; plan editor API with `kind`, `interval`, `prices`; settings endpoints for trial/regions/flags | `api/services/billing/geo.py`, `api/routes/billing.py`, `api/routes/plans.py`, `api/schemas/billing.py`, `api/tests/test_billing_geo.py`, `api/tests/test_plans.py` | 2, 3 | Table-driven tests for section 6.4 (IP IN + billing IN -> INR/razorpay; IP GB + billing IN -> `region_mismatch`; header unset -> default country, no mismatch; bound account -> `country_locked`); plan without a price in the org currency is hidden, with USD fallback on Stripe only | Sonnet |
| 7 | **Trial** | Grant at self-signup with the abuse checks, device cookie, denial reason; trial emails and status-sync + expiry cron | `api/services/billing/trial.py`, `api/services/accounts.py`, `api/routes/auth.py`, `api/services/billing/emails.py`, `api/tasks/billing_housekeeping.py`, `api/tests/test_billing_trial.py` | 2, 3 | New signup gets `trial.minutes` expiring in `trial.days`; changing the config changes the next signup only; same normalised email, same device cookie, or 4th signup from one IP gets no trial but a working account; each trial email is sent once | Sonnet |
| 8 | **Webhook pipeline and event application** | Protocol + dataclasses + fake provider; webhook route; ARQ process and sweep; the transactional `apply` for every normalized event (section 3.2) with the safety checks of section 4 | `api/services/billing/providers/{base,fake}.py`, `api/services/billing/events.py`, `api/db/billing_events_client.py`, `api/routes/billing_webhooks.py`, `api/tasks/billing_webhooks.py`, `api/tests/test_billing_webhooks.py` | 2, 3 | Same event delivered 5 times concurrently -> one grant; `invoice.paid` before `checkout.completed` -> correct final state; older `subscription.updated` after a newer one -> ignored; amount mismatch -> `needs_review`, no grant; test-mode event on a live adapter -> `ignored`; handler crash mid-apply -> nothing committed, retried, then succeeds | **Opus** |
| 9 | **Stripe adapter** | Extend the httpx client (customers, prices, three Checkout modes, subscription cancel/resume, default method, detach, off-session invoice, refund, pinned version, idempotency keys); mapping table of section 3.3 | `api/services/plans/stripe_client.py`, `api/services/billing/providers/stripe.py`, `api/tests/test_billing_stripe.py` (recorded JSON fixtures, no network) | 8 | Each Stripe event fixture maps to the documented normalized events; requests carry `Stripe-Version` and `Idempotency-Key`; an id stored in the other mode triggers re-creation; no code path depends on test vs live except `livemode` | Sonnet |
| 10 | **Client payment routes** | `POST /checkout`, orders, subscription get/cancel/resume, payment methods, invoices, ledger; `require_billing_admin`; rate limit. Built and tested against the fake provider | `api/routes/billing_payments.py`, `api/services/billing/checkout.py`, `api/services/billing/access.py` (billing-admin part), `api/tests/test_billing_routes.py` | 6, 8 | Every error code of section 6.1 has a test; a user of another org gets 404 on orders, methods and invoices; second subscription checkout -> `409 subscription_exists` | Sonnet |
| 11 | **Razorpay adapter** | Payment Links, Subscriptions with mandate, cancel, refund, webhook verification and mapping; GST seller block on `invoice_pdf.py` | `api/services/billing/providers/razorpay.py`, `api/services/plans/invoice_pdf.py`, `api/tests/test_billing_razorpay.py` | 8 | Fixtures map as in section 3.4; signature test vectors pass; `supports_off_session` is false and auto top-up returns `409 not_supported`; the four "verify in docs" items are answered in the PR description | Sonnet |
| 12 | **Auto top-up and dunning** | Trigger after settle; ARQ job with lock, in-flight guard, monthly cap, 2-failure stop; SCA path via `action_url`; `PUT /billing/auto-topup`; dunning, action-required, canceled and low-balance emails | `api/tasks/billing_topup.py`, `api/services/billing/topup.py`, `api/services/billing/emails.py`, `api/routes/billing_payments.py`, `api/tests/test_billing_topup.py` | 9, 10 | Balance crossing the threshold triggers exactly one charge even with 10 calls settling together; `requires_action` -> email with link, no second charge; cap reached -> no charge; simulated failed renewal -> `past_due` email per attempt, then `canceled` and `read_only` when no minutes remain | Sonnet |
| 13 | **Read-only write gate** | `require_billing_write` and its use on the routers of section 5.3; the route-coverage test | `api/services/billing/access.py` (write part), `api/routes/{workflow,campaign,telephony,tool,knowledge_base,workflow_embed,credentials,calendar,calendar_connections,service_keys,folder}.py`, `api/tests/test_billing_read_only.py` | 2, 5 | Flag off: no behaviour change. Flag on: a read-only customer org gets `402 billing_read_only` on create/update/start, `200` on every GET and on delete; partner orgs and super admins unaffected; the coverage test fails when an ungated write route is added | Sonnet |
| 14 | **Super-admin operations** | Org billing view, adjust, extend trial, rebind, refund, webhook event list/retry, reconciliation report; finance summary reads `payments` per currency | `api/routes/billing_admin.py`, `api/services/billing/admin.py`, `api/services/plans/finance.py`, `api/db/plan_client.py` (finance queries), `api/tests/test_billing_admin.py`, `api/tests/test_plans_finance.py` | 8, 10 | Each action writes one audit row with reason; adjust is idempotent per audit id; rebind refused with a live subscription; non-super-admin gets 403 | Sonnet |
| 15 | **Client billing UI** | Everything in section 7 for clients: billing page and tabs, checkout return polling, payment methods, auto-renew/top-up cards, banner + provider, code-based refusal handling, `/plans` redirect | `ui/src/app/billing/page.tsx`, `ui/src/components/billing/*`, `ui/src/lib/billingApi.ts`, `ui/src/lib/planRequired.ts`, `ui/src/lib/apiClient.ts`, `ui/src/components/layout/AppLayout.tsx`, `ui/src/app/plans/page.tsx` (+ tests) | Contracts of section 6 (can start after slice 1; finish after 10 and 12) | Component tests for each banner state and each tab; return-from-checkout poll shows success and timeout states; no gateway script tags in the built pages | Sonnet |
| 16 | **Super-admin UI** | Plan editor with kind/interval/price list; trial, region and flag settings; failed events; org billing actions | `ui/src/app/superadmin/plans/page.tsx` (+ test), `ui/src/lib/plansApi.ts`, `ui/src/app/superadmin/users/[id]/page.tsx`, `ui/src/app/superadmin/partners/[id]/page.tsx`, `ui/src/components/admin/*` | Contracts (finish after 6 and 14) | Price rows add/edit/remove round-trip; editing an amount shows the "existing subscribers keep the old price" note; settings save and reload | Sonnet |
| 17 | **Env and runbook docs** | `.env.example` entries; a docs page with the checklists of sections 9.2-9.3 and the cutover steps of section 8.1 | `api/.env.example`, `docs/` (new billing page) | 1 | Every variable in section 9.2 is present with a comment; docs build | **Haiku** |
| 18 | **Cleanup after cutover** | Remove `/plans/{id}/checkout`, `/plans/confirm`, `/plans/stripe/webhook`, the old write paths and dual-write hooks, `org_subscriptions` (migration `v42_019`) and its three DB functions, the dashboard subscription read, the Razorpay UI stub; hide the MPS credit screen | `api/routes/plans.py`, `api/db/plan_client.py`, `api/db/platform_client.py`, `api/db/dashboard_client.py`, `api/routes/dashboard.py`, `api/db/models.py`, `api/alembic/versions/v42_019_drop_org_subscriptions.py`, `ui/src/lib/billing/topup.ts`, `ui/src/components/billing/BuyCreditsControl.tsx`, `ui/src/lib/plansApi.ts` | All, and `ledger_reads` on in production for one release | Suite green; grep finds no reference to the removed names; `plan_purchases` and `plan_usage` remain as read-only history | Sonnet |

### Parallel groups (no shared files inside a group)

| Group | Slices | Starts when |
|---|---|---|
| A | 1 | now |
| B | 2, 3, 17, and the static parts of 15 and 16 | 1 is merged |
| C | 4, 6, 7, 8 | 2 and 3 are merged |
| D | 5, 9, 11, 10 | 5 needs 4; 9 and 11 need 8; 10 needs 6 and 8 |
| E | 12, 13, 14, finish 15 and 16 | 12 needs 9 and 10; 13 needs 5; 14 needs 8 and 10 |
| F | 18 | after production cutover |

Shared-file notes: `api/services/billing/emails.py` is created by 7 and extended by 12; `api/services/billing/access.py` is created by 10 and extended by 13; `api/routes/billing_payments.py` is created by 10 and extended by 12; `api/db/plan_client.py` is edited by 4, then 14, then 18. Those pairs are in different groups on purpose. Slices 2, 4 and 8 should each get an Opus review before merge even if a cheaper model is tried first: a mistake there is paid in customers' money.

Go-live order: 1 -> 2/3 -> 4 -> backfill -> 5 -> flip `ledger_reads` -> the rest -> flip `read_only_enforced` once slice 15's banner is live -> swap to live keys -> 18.

---

## 11. Open questions that block a slice

| # | Question | Blocks | Default if unanswered |
|---|---|---|---|
| Q1 | Are today's `paid` rows in `plan_purchases` real money or Stripe sandbox payments? | 4 (backfill) | Carry every minute over; mark the payments `livemode=false` so finance excludes them from revenue |
| Q2 | Is the Razorpay account approved for Subscriptions with UPI Autopay and card recurring, and are Payment Links available? | 11 | Build packs only for India; Indian orgs have no auto-renew until approved |
| Q3 | Who may pay inside an org, and for partner orgs does the partner pay for all its clients (one wallet, as today)? | 10, 13 | Org creator, that org's `partner_admin`, or a super admin. Partner org = one wallet, partner pays, never read-only |
| Q4 | Tax go-live facts in section 9.4 (entity, VAT registrations, GST rate/SAC, inclusive or exclusive prices) | Live switch of 9 and 11, not the build | Tax-exclusive prices; `STRIPE_AUTOMATIC_TAX=false` and no GST line until answered. **Do not go live without this** |
| Q5 | Should a paying customer with no live subscription who uses every minute become read-only (section 5.1), or keep editing rights? | 13 | Read-only, as designed (one rule) |

Not blocking, decide any time: trial minutes value (config, default 30); whether existing customer orgs get a fresh trial at cutover (recommended yes); data retention for read-only orgs.
