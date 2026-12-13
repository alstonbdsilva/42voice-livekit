# 42Voice dashboard: phased plan of action

_Version 1 · 2026-12-07 · Based on the read-only audit of `42voice.zip` ([audit doc](https://claude.ai/artifact/Gz7iBhjj2nfwU47z2k7HBt))_

## How to use this file

Each phase stands on its own: it lists scope, what it depends on, data model changes, API contracts, background jobs, acceptance criteria, and the open questions that block it. Run them by name, for example "do Phase 2". Phases with no dependency between them can run in parallel.

Marketplace is out of scope everywhere in this plan.

Conventions used below:
- Paths are relative to the repo root (`api/` = FastAPI backend, `ui/` = Next.js app).
- All new API routes live under `/api/v1`. Errors use the existing `{"detail": ...}` shape, with a machine-readable `code` added where noted.
- Every migration goes through Alembic (`api/alembic/`). Every money amount is stored as integer minor units plus an ISO 4217 currency code.
- "Feature flag" means a row in `platform_configurations` (already exists) read at request time, so a phase can ship dark and be turned on later.

## Phase map

| Phase | Name | Depends on | Blocked by questions |
|---|---|---|---|
| 0 | Foundations and unblock test chat | none | Q1, Q2 |
| 1 | Signup with email OTP + Google / Microsoft OAuth | 0 | Q1 |
| 2 | Sign-in OTP with trusted devices + revocable sessions | 1 | Q3 |
| 3 | 14-day trial on signup | 0 (1 recommended for abuse control) | Q4 |
| 4 | Unified billing ledger + Stripe auto-renew | 0 | Q5 |
| 5 | Local-currency pricing + UPI, PayPal, Revolut | 4 | Q6, Q7 |
| 6 | New signup screen (reception.elevenlabs.ai style) | 1 | Q8 (Alston's spec) |
| 7 | Connect CTEL SIP | 0 | Q9 |
| S1 | Event backbone (outbox + bus) | 0 | Q10 |
| S2 | Scale and reliability hardening | S1 | Q10 |
| S3 | Industry-standard ops: observability, security, multi-region | S2 | Q11 |

Suggested order: 0, then 1 + 7 + S1 in parallel, then 2 + 3 + 4, then 5 + 6, then S2, then S3.

---

## Phase 0: Foundations and unblock test chat

**Goal.** Remove the problems that break the product today and that every later phase would trip over.

**Scope**
1. **Fix test chat.**
   - Text chat must not be blocked by the plan-minutes gate. In `api/services/quota_service.py::authorize_workflow_run_start`, skip `plan_minutes_block_reason` when the run mode is `TEXTCHAT`, or replace it with a separate text-chat allowance (decision in Q2). Today text chat is blocked but never charged (`deduct_completed_run` skips it), which is inconsistent.
   - Move the quota check before `create_workflow_run` in `api/routes/workflow_text_chat.py` so refused attempts stop leaving orphan runs.
   - New orgs must get usable model keys. `api/services/organization_bootstrap.py::provision_voice42_managed_model_configuration` writes BYOK config with `api_key=""`. Either turn on `ENFORCE_GLOBAL_AI_MODELS` with super-admin keys, or have bootstrap copy the platform default configuration.
   - Return a typed error code (`plan_required`, `model_keys_missing`, `provider_error`) so the tester panel can show a clear inline message instead of a toast.
2. **Cut the Dograh dependency.** Change the `MPS_API_URL` default (`api/constants.py:87`) to empty and treat "not configured" as "managed services off". Replace `app.voice42.com` / Dograh wording in user-facing error strings in `quota_service.py`.
3. **Auth hardening that every later auth phase needs.**
   - Refuse to boot in production when `OSS_JWT_SECRET` is the default.
   - Add Redis-based rate limits to `/auth/login`, `/auth/signup`, `/auth/forgot-password` by IP and by email, reusing `api/services/call_concurrency/rate_limiter.py`.
4. **Pick one auth mode for the SaaS** (Q1) and record it. This plan assumes in-house auth (local mode extended), because trusted-device policy and a fully custom signup screen are easier when we own the flow. If the answer is Stack Auth, Phases 1 and 2 shrink as noted in each.
5. **Transactional outbox table** (needed by Phases 3, 4, 5 and S1): see "Outbox" under Phase S1. Only the table and a writer helper ship here.
6. **Remove dead billing paths.** Mark `org_subscriptions` as deprecated (stop reading it in `dashboard_client.py`), and hide the Razorpay top-up control on `/billing` until Phase 5.

**Data model**
- `outbox_events` (see S1).
- No other schema changes.

**Acceptance criteria**
- A brand-new normal user can open an agent, start test chat, send 3 messages and get replies, with no paid plan.
- With model keys missing, the tester shows "Model keys are missing. Ask your admin or add keys in Model configurations." and no 500 appears in logs.
- `grep -ri dograh api ui/src` returns nothing user-facing.
- 20 bad logins from one IP in a minute return HTTP 429.
- API refuses to start with `ENVIRONMENT=production` and the default JWT secret.

---

## Phase 1: Signup with email OTP + Google / Microsoft OAuth

**Goal.** A new user can sign up with an emailed one-time code or with Google or Microsoft, and every account has a verified email before a workspace is created.

**If Stack Auth is chosen (Q1):** enable OTP, Google and Microsoft in the Stack dashboard, set redirect URLs, and keep only the UI work and the "create org after verified email" rule below.

**Flow**
```
Email signup:  enter email (+ name) -> POST /auth/otp/start -> email with 6-digit code
               -> POST /auth/otp/verify -> account created, email verified
               -> org bootstrapped -> trial granted (Phase 3) -> session issued
OAuth signup:  click Google/Microsoft -> GET /auth/oauth/{provider}/start
               -> provider consent -> GET /auth/oauth/{provider}/callback
               -> verify id_token, email_verified -> link or create user -> session
```

**Data model**
- `users`: add `email_verified_at TIMESTAMPTZ NULL`; make `password_hash` optional (already nullable in practice). Passwords become optional; keep password login for existing users.
- `auth_otp_challenges`: `id UUID PK`, `email CITEXT`, `purpose ENUM(signup, signin, step_up)`, `code_hash TEXT` (argon2 or HMAC-SHA256 with server pepper), `attempts INT DEFAULT 0`, `max_attempts INT DEFAULT 5`, `expires_at` (10 minutes), `consumed_at NULL`, `ip INET`, `user_agent TEXT`, `created_at`. Index on `(email, purpose, created_at DESC)`.
- `user_identities`: `id`, `user_id FK`, `provider ENUM(google, microsoft)`, `provider_subject TEXT`, `email`, `created_at`. Unique `(provider, provider_subject)`.

**API contracts**
```
POST /api/v1/auth/otp/start
  body:  { "email": "a@b.com", "purpose": "signup" | "signin", "name"?: "Ada" }
  200:   { "challenge_id": "uuid", "expires_in": 600, "resend_after": 30 }
  429:   { "detail": "Too many codes requested", "code": "otp_rate_limited", "retry_after": 60 }
  Always 200 for unknown emails on signin (no account enumeration).

POST /api/v1/auth/otp/verify
  body:  { "challenge_id": "uuid", "code": "123456", "trust_device"?: true }
  200:   AuthResponse (existing shape) + { "is_new_user": true }
  400:   { "code": "otp_invalid", "attempts_left": 3 }
  410:   { "code": "otp_expired" }

GET  /api/v1/auth/oauth/{provider}/start?return_to=/workflow
  302 to provider with state + PKCE (state and verifier stored in Redis, 10 min TTL)

GET  /api/v1/auth/oauth/{provider}/callback?code=...&state=...
  302 to UI /after-sign-in with session cookie set, or to /auth/login?error=oauth_failed
```
- Microsoft: use the `common` tenant so both work and personal accounts work, unless Q1 says work accounts only.
- Account linking rule: link an OAuth identity to an existing user only when the provider says the email is verified. Otherwise refuse with `code: "email_unverified_at_provider"`.

**Jobs.** OTP email sends go through the ARQ worker, not inline SMTP, so slow mail does not block the request. Move off the `onboarding@resend.dev` default sender to a 42Voice domain with SPF, DKIM and DMARC set.

**UI**
- `ui/src/app/auth/signup/page.tsx` and `login/LoginForm.tsx`: email step, code step (6 boxes, paste support, resend timer), Google and Microsoft buttons.
- Final look comes in Phase 6. Build these as components so Phase 6 only restyles.

**Acceptance criteria**
- Sign up with email OTP end to end; code expires after 10 minutes; 5 wrong codes lock that challenge.
- Max 5 codes per email per hour and 20 per IP per hour.
- Sign up with Google and with a personal and a work Microsoft account.
- Signing in with Google using an email that already has a password account links to that account, and the user lands in the same workspace.
- No org is created until the email is verified.
- Tests cover expiry, replay of a consumed code, wrong code, and OAuth `state` mismatch.

---

## Phase 2: Sign-in OTP with trusted devices + revocable sessions

**Goal.** Sign-in asks for an emailed code unless the browser is a trusted device. Users can see and revoke devices and sessions.

**If Stack Auth is chosen:** Stack handles OTP; the trusted-device skip and the device list are still ours, built as a check in `get_user` against our own device table.

**Policy (defaults, confirm in Q3)**
- Trust lasts 30 days and slides on each use, capped at 90 days.
- Trust is per browser (device cookie), not per IP.
- A new country (from IP geolocation) or a password change, email change or "sign out everywhere" revokes trust and forces OTP.

**Flow**
```
Password or OAuth OK
  -> has valid device cookie for this user, not revoked, not expired, same country?
       yes -> issue session
       no  -> POST /auth/otp/start (purpose=signin) -> verify -> optionally trust device -> issue session
```

**Sessions.** Replace the 30-day stateless JWT with:
- Access token: JWT, 15 minutes, carries `sid` (session id).
- Refresh token: opaque random value, stored hashed, rotated on every use, 30 days. Reuse of an old refresh token revokes the whole session family (theft detection).
- `get_user` checks `sid` against a Redis cache of revoked sessions, so revocation works in seconds.

**Data model**
- `trusted_devices`: `id UUID`, `user_id FK`, `device_token_hash`, `label` (parsed from user agent, for example "Chrome on macOS"), `first_ip`, `last_ip`, `last_country`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at NULL`.
- `user_sessions`: `id UUID (sid)`, `user_id`, `trusted_device_id NULL`, `refresh_token_hash`, `family_id`, `ip`, `user_agent`, `created_at`, `last_used_at`, `expires_at`, `revoked_at NULL`.

**API contracts**
```
POST /api/v1/auth/login            (existing, changed)
  200 either AuthResponse (trusted device)
      or { "otp_required": true, "challenge_id": "uuid" }

POST /api/v1/auth/token/refresh
  cookie: refresh token  ->  200 { "token": "<access jwt>", "expires_in": 900 }  (new refresh cookie set)

GET    /api/v1/auth/devices                -> [{ id, label, last_seen_at, last_country, current: bool }]
DELETE /api/v1/auth/devices/{id}           -> 204
GET    /api/v1/auth/sessions               -> [{ id, label, ip, last_used_at, current: bool }]
DELETE /api/v1/auth/sessions/{id}          -> 204
POST   /api/v1/auth/sessions/revoke-all    -> 204 (keeps current session)
```
- Device cookie: `__Host-42v_dev`, httpOnly, Secure, SameSite=Lax, 90 days.
- The Next.js session route (`ui/src/app/api/auth/session/route.ts`) and middleware must handle refresh before access token expiry.

**Acceptance criteria**
- First sign-in on a new browser asks for a code; ticking "Trust this device" skips the code next time.
- Revoking a device from Settings forces OTP on that browser on its next request (within 60 seconds).
- Changing password revokes all other sessions and devices.
- Replaying a used refresh token signs out that session family.
- Existing users with old 30-day JWTs are moved over without being forced to reset passwords (old tokens accepted until they expire, then refresh flow takes over).

---

## Phase 3: 14-day trial on signup

**Goal.** Every new workspace gets a 14-day trial with a minutes allowance, without new billing tables.

**Design.** On verified signup, insert a zero-price row into the existing `plan_purchases` table: `status='paid'`, `payment_method='trial'`, `price_usd_cents=0`, `minutes=<trial minutes>`, `expires_at=now()+14 days`. The existing wallet (`plan_client.get_wallet`), deduction (`wallet.deduct_completed_run`) and expiry logic then work unchanged. After Phase 4 the trial is a ledger grant of the same shape.

**Configuration** (in `platform_configurations`, editable by super admin): `trial.days=14`, `trial.minutes=30` (Q4), `trial.text_chat_counts=false`, `trial.enabled=true`.

**Abuse controls**
- One trial per verified email, and per email domain for free-mail-excluded business domains (configurable).
- One trial per device token (from Phase 2) and at most 3 per IP per day.
- Trial calls limited to 1 concurrent call and to verified caller destinations if desired (Q4).
- Disposable-email domain blocklist.

**Data model**
- `plan_purchases`: add `source ENUM(stripe, trial, admin_grant, ...)` (fills `payment_method` meaning cleanly), index `(organization_id, source)`.
- `trial_grants`: `organization_id UNIQUE`, `email_hash`, `device_token_hash`, `ip`, `granted_at`, for abuse checks.

**API contracts**
```
GET /api/v1/plans/my-wallet   (existing, extended)
  + "trial": { "active": true, "ends_at": "...", "minutes_total": 30, "minutes_left": 12.5 } | null
```

**Jobs (ARQ cron)**
- Daily: email at day 7, day 12, and on expiry; in-app banner from day 10.
- Hourly: mark expired trials; publish `trial.expired` event (outbox) for the CRM or analytics.

**UI.** Trial banner in the app shell with days and minutes left and an "Upgrade" link to `/plans`.

**Acceptance criteria**
- New user can place real calls immediately after signup until minutes or days run out, then sees the existing "plan required" message with an upgrade link.
- A second signup from the same device or email gets no second trial and sees a clear message.
- Super admin can change trial days and minutes without a deploy.

---

## Phase 4: Unified billing ledger + Stripe auto-renew

**Goal.** One source of truth for money and minutes, a provider-agnostic payment layer, and recurring plans that renew automatically.

**Why first.** Today there are four overlapping systems (Stripe packs in `plan_purchases`, dormant `org_subscriptions`, a Razorpay stub, upstream MPS credits). Adding PayPal, Revolut and UPI on top would multiply that. Build the ledger once, then gateways become adapters.

**Core model**
- **Ledger (double entry, append only).** Every change in minutes or money is a ledger entry; balances are sums, never edited in place.
- **Payment provider interface** (`api/services/billing/providers/base.py`):
  ```python
  class PaymentProvider(Protocol):
      code: str  # "stripe" | "razorpay" | "paypal" | "revolut"
      async def create_checkout(self, *, order: Order, customer: Customer, return_urls: ReturnUrls) -> CheckoutSession
      async def create_subscription(self, *, plan_price: PlanPrice, customer: Customer, return_urls: ReturnUrls) -> CheckoutSession
      async def cancel_subscription(self, provider_subscription_id: str, *, at_period_end: bool) -> None
      async def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[NormalizedEvent]  # verifies signature
      async def refund(self, provider_payment_id: str, amount_minor: int) -> Refund
  ```
- **Normalized events** that every adapter emits: `payment.succeeded`, `payment.failed`, `subscription.renewed`, `subscription.past_due`, `subscription.canceled`, `refund.succeeded`.

**Data model**
- `billing_customers`: `organization_id`, `provider`, `provider_customer_id`, `default_currency`, `country`, `tax_id NULL`.
- `plan_prices`: `id`, `plan_id FK`, `currency`, `unit_amount_minor`, `interval ENUM(one_time, month, year)`, `provider_price_ids JSONB` (per gateway), `active`. Replaces the single `price_usd_cents` column (kept for back-compat until removed).
- `subscriptions`: `id`, `organization_id`, `plan_price_id`, `provider`, `provider_subscription_id`, `status ENUM(trialing, active, past_due, canceled, incomplete)`, `current_period_start`, `current_period_end`, `cancel_at_period_end BOOL`, `created_at`. Replaces `org_subscriptions`.
- `payments`: `id`, `organization_id`, `provider`, `provider_payment_id UNIQUE`, `amount_minor`, `currency`, `status`, `subscription_id NULL`, `purchase_id NULL`, `raw JSONB`, `created_at`.
- `ledger_entries`: `id BIGSERIAL`, `organization_id`, `account ENUM(minutes, cash)`, `amount NUMERIC(14,3)` (positive grant, negative usage), `reason ENUM(purchase, renewal, trial, usage, refund, adjustment, expiry)`, `ref_type`, `ref_id`, `expires_at NULL`, `idempotency_key UNIQUE`, `created_at`. Minutes balance = sum of unexpired entries.
- `provider_webhook_events`: `provider`, `event_id`, `received_at`, `processed_at`, unique `(provider, event_id)` for exactly-once handling.

**Money and usage correctness**
- Reserve minutes at call start (a `reservation` row with a TTL, for example 10 minutes or the max call length), settle at call end, release on failure. This fixes the current overdraw when concurrent calls start on the last minutes.
- Decide fail-open vs fail-closed for the plan gate and document it (current code fails open on DB errors).
- All webhook handlers are idempotent by `provider_webhook_events` and ledger `idempotency_key`.

**Auto-renew (Stripe first)**
- Recurring plans use Stripe Subscriptions with a saved payment method. Each `subscription.renewed` grants the plan's minutes for the new period via a ledger entry that expires at period end (or rolls over, per Q5).
- Failed renewal: `past_due`, dunning emails at day 0, 3, 7, then cancel. Calls continue on remaining minutes only.
- Stripe Customer Portal or our own page for "update card" and "cancel at period end".

**API contracts**
```
GET  /api/v1/billing/plans?currency=INR         -> [{ plan_id, name, minutes, interval, price: { amount_minor, currency } }]
POST /api/v1/billing/checkout
  body: { "plan_price_id": 12, "provider"?: "stripe", "auto_renew": true }
  200:  { "checkout_url": "...", "order_id": "uuid" }
GET  /api/v1/billing/subscription               -> { status, plan, current_period_end, cancel_at_period_end, provider }
POST /api/v1/billing/subscription/cancel        body: { "at_period_end": true }   -> 200 subscription
POST /api/v1/billing/subscription/resume        -> 200 subscription
GET  /api/v1/billing/ledger?cursor=...          -> { entries: [...], next_cursor }
POST /api/v1/billing/webhooks/{provider}        -> 200 (signature verified per provider)
```
Keep `/plans/*` routes working by calling the new service underneath until the UI moves over.

**Migration**
- Backfill `plan_purchases` paid rows into `ledger_entries` (`reason=purchase`, plus `usage` from `plan_usage`). Reconcile: old wallet balance must equal new balance for every org before switching reads.
- Feature flag `billing.ledger_reads` to switch reads; keep dual writes for one release.

**Acceptance criteria**
- Buying a recurring plan creates a subscription; a simulated renewal (Stripe test clock) adds minutes for the next period.
- Failed renewal goes `past_due`, sends emails, and cancels after the grace period.
- Replaying the same webhook 5 times changes the ledger once.
- Two concurrent calls on the last 1 minute: second call is refused at start.
- Reconciliation report shows zero difference between old and new balances for all orgs.

---

## Phase 5: Local-currency pricing + UPI, PayPal, Revolut

**Goal.** Visitors see prices in their local currency and can pay with UPI (India), PayPal, or Revolut, on top of cards.

**Currency selection**
- Resolve country from the edge header (for example `CF-IPCountry` if Cloudflare is in front, which the repo's `cloudflared` service suggests) with a GeoIP database fallback (MaxMind GeoLite2) in the API.
- Order of precedence: user's saved billing currency > billing country on the customer record > IP country > USD.
- Prices come from `plan_prices` rows per currency set by the super admin (fixed local price lists, recommended), not live FX conversion. Optional helper in the super-admin UI suggests a local price from a daily FX rate.
- The currency is locked on the order and on the subscription. Changing currency later means a new subscription.
- Show tax-inclusive or exclusive prices per region (GST for India, VAT for EU/UK) per Q7.

**Gateways (each one is a `PaymentProvider` adapter from Phase 4)**

| Gateway | Use for | One-time | Recurring | Notes |
|---|---|---|---|---|
| Stripe | Cards globally, wallets | yes | yes | Default |
| Razorpay | India: UPI, cards, netbanking | yes | yes, UPI mandates via Razorpay subscriptions | Needs an Indian entity and INR settlement; UPI recurring has per-debit limits and pre-debit notification rules, so confirm current RBI limits during the phase |
| PayPal | Buyers who prefer PayPal | yes (Orders) | yes (Billing subscriptions) | Separate plan objects per currency on PayPal's side |
| Revolut | EU/UK merchant payments | yes (Merchant API orders) | confirm during the phase whether Revolut's merchant API supports the recurring model we need | Needs a Revolut Business merchant account |

Exact gateway capabilities and limits are to be checked against each provider's current docs at the start of the phase; they change often.

**Routing rule.** Checkout offers the gateways allowed for the resolved country and currency, from a `payment_routes` config: for example `IN/INR -> [razorpay, stripe]`, `EU/EUR -> [stripe, revolut, paypal]`, default `-> [stripe, paypal]`.

**Data model**
- `payment_routes` in `platform_configurations` (JSON).
- `plan_prices` rows per currency (from Phase 4) plus `provider_price_ids` for PayPal plan ids and Razorpay plan ids.
- `billing_customers.country`, `billing_customers.default_currency` (Phase 4) get filled at first checkout.

**API contracts**
```
GET  /api/v1/billing/context
  200: { "country": "IN", "currency": "INR", "providers": ["razorpay", "stripe"], "tax_mode": "inclusive" }
POST /api/v1/billing/checkout        (Phase 4 contract, provider now chosen by user from context.providers)
POST /api/v1/billing/webhooks/razorpay | /paypal | /revolut
```
UI: `/plans` shows prices in the resolved currency, a currency switcher for allowed currencies, and gateway buttons. The Razorpay seam in `ui/src/lib/billing/topup.ts` is replaced by the generic checkout call.

**Invoices.** `invoice_pdf.py` already takes a currency; add GST/VAT fields, seller tax ids per entity, and sequential numbering per entity if there are separate Indian and non-Indian entities (Q7).

**Acceptance criteria**
- A visitor from India sees INR prices and can pay by UPI in Razorpay test mode; a visitor from Germany sees EUR and can pay by card, PayPal or Revolut sandbox.
- Each gateway's webhook grants minutes exactly once through the ledger.
- Recurring renewal works on every gateway that supports it; where a gateway does not, that gateway is hidden for recurring plans.
- Finance dashboard shows revenue per currency and a USD-normalized total.

---

## Phase 6: New signup screen (reception.elevenlabs.ai style)

**Blocked by Q8:** Alston's spec.

**Scope (once the spec lands)**
- Restyle the components from Phase 1 (email step, code step, OAuth buttons) inside a new auth layout replacing `ui/src/components/auth/AuthShell.tsx` for signup and login.
- Optional onboarding steps after verification (company name, role, use case, expected call volume), saved to the org and sent to PostHog/CRM.
- Responsive, keyboard accessible, WCAG AA contrast, works with password managers and OTP autofill (`autocomplete="one-time-code"`).

**Needs from Alston:** Figma or screenshots, copy, which fields are required, order of OAuth vs email, any onboarding questions, brand assets, and whether it applies to login and password reset too.

**Acceptance criteria.** Matches the approved design at 375px, 768px and 1440px; Lighthouse accessibility 95+; signup conversion tracked as a PostHog funnel (visit, start, code sent, verified, first agent created).

---

## Phase 7: Connect CTEL SIP

**Goal.** Inbound and outbound calls through CTEL's SIP trunk, configured from the dashboard.

**Current state.** SIP is only reachable through an external Asterisk driven over ARI (`api/services/telephony/providers/ari/`). Asterisk is not in `docker-compose.yaml`. There is no UI for raw trunk details.

**Target architecture**
```
PSTN <-> CTEL SIP trunk <-> SBC/Asterisk (PJSIP trunk "ctel") <-> ARI <-> 42Voice ari-manager <-> Pipecat pipeline
                                   ^ RTP media stays here; only control goes over ARI
```

**Scope**
1. **Run Asterisk (or an SBC in front of it) as managed infrastructure:** a container or VM with a public IP, RTP port range open, TLS/SRTP if CTEL supports it, fail2ban or SBC ACLs. Add it to `deploy/` as an optional profile, not to every local setup.
2. **PJSIP trunk to CTEL:** registration or IP-auth (Q9), codecs (likely G.711 a-law/µ-law), DTMF mode (RFC 2833 or SIP INFO), caller ID format (E.164), inbound DIDs routed into the Stasis app.
3. **Dashboard:** add a "SIP trunk (via 42Voice Asterisk)" telephony configuration type that writes ARI config plus trunk settings, with dial template `PJSIP/{number}@ctel`. Generate the PJSIP config from these settings (templated, reloaded through Asterisk's config or ARI) so operators do not hand-edit files.
4. **Phone numbers:** import CTEL DIDs into `telephony_phone_numbers` bound to the CTEL trunk row (`telephony_trunks` already supports this).
5. **Health:** periodic OPTIONS ping or registration status per trunk, surfaced in the UI and as a Prometheus metric.

**Data model.** Trunk `settings` JSON for ARI gains: `sip_host`, `sip_port`, `transport`, `auth_mode (register|ip)`, `username`, `password` (encrypted with the existing credential encryption), `codecs[]`, `dtmf_mode`, `from_domain`, `allowed_ips[]`.

**Acceptance criteria**
- Outbound test call from an agent to a mobile number via CTEL connects, has two-way audio and correct caller ID.
- Inbound call to a CTEL DID reaches the assigned agent.
- DTMF and call transfer work.
- Trunk down shows as "Unreachable" in the UI within 2 minutes and alerts.
- Load test: N concurrent calls (Q9) with no audio drops above 1%.

---

## Phase S1: Event backbone

**Goal.** Decouple billing, usage metering, webhooks, notifications and analytics from the request path, with at-least-once delivery and replay.

**Where the platform is today.** One Postgres, one Redis, ARQ workers (`api/tasks/arq.py`, `max_jobs=10`), a DB-backed webhook delivery table with retries and dead-lettering (`api/tasks/webhook_delivery.py`, a good pattern), Prometheus, Sentry, Langfuse and PostHog.

### Kafka: where it fits and where it is overkill

| Workload | Needs | Recommendation now | When Kafka earns its place |
|---|---|---|---|
| Real-time call audio, STT/TTS streaming | Sub-100ms latency | **Never** a bus. Keep WebRTC/WebSocket/RTP direct | Never |
| Call lifecycle events (started, answered, ended, transferred) | Fan-out to billing, analytics, webhooks, CRM | Outbox + Redis Streams or NATS JetStream | Many independent consumer teams, replay of weeks of history, thousands of events per second |
| Usage metering (minutes, tokens, chars per run) | Exactly-once into the ledger, aggregation | Outbox -> worker -> ledger (idempotency keys) | Raw per-second metering feeding a warehouse (ClickHouse/BigQuery) |
| Outbound customer webhooks | Retries, backoff, DLQ, per-customer ordering | Keep the current DB-backed design; move dispatch to the bus consumer | Rarely needed |
| Payment provider webhooks | Idempotency, ordering per subscription | Store-then-process via `provider_webhook_events` | Not needed |
| Campaign dialing | Rate control, scheduling | ARQ/Redis with the existing rate limiter | Very large campaigns across regions |
| Analytics / audit trail | Durable, replayable, cheap storage | Outbox -> nightly export | Kafka + Kafka Connect into a warehouse |
| Emails, notifications | Simple background jobs | ARQ | Not needed |

**Verdict.** At today's size (single region, docker compose, one API image), running Kafka adds a cluster to operate, schema management and on-call load with little benefit. Start with a **transactional outbox in Postgres** and a lightweight stream (Redis Streams, since Redis is already deployed, or NATS JetStream if you want a dedicated bus). Design event names, schemas and consumers so moving to Kafka later is a transport swap, not a rewrite. Move to managed Kafka (MSK, Confluent Cloud, or Redpanda) when any of these is true: more than ~5k events/s sustained, more than ~5 independent consuming services, a data team needs long replay windows, or multi-region needs cross-region event replication.

### Outbox (ships in Phase 0, used from S1)

- Table `outbox_events`: `id BIGSERIAL`, `aggregate_type`, `aggregate_id`, `event_type`, `event_version INT`, `payload JSONB`, `organization_id`, `occurred_at`, `published_at NULL`, `attempts INT`.
- Written in the same DB transaction as the state change (for example, workflow run completed + `call.ended` event), so no event is lost and none is published for a rolled-back change.
- A relay process reads unpublished rows (`FOR UPDATE SKIP LOCKED`), publishes to the stream, marks `published_at`. Old rows pruned after 7 days.

### Event contract (CloudEvents-style envelope)
```json
{
  "id": "evt_01J...",
  "type": "call.ended",
  "version": 1,
  "source": "api/workflow_run",
  "time": "2026-12-07T10:00:00Z",
  "organization_id": 42,
  "subject": "workflow_run/9876",
  "data": { "workflow_run_id": 9876, "duration_seconds": 184.2, "channel": "outbound", "trunk_id": 3 }
}
```
Initial catalog: `user.signed_up`, `trial.granted`, `trial.expired`, `call.started`, `call.ended`, `chat.session.ended`, `usage.recorded`, `payment.succeeded`, `payment.failed`, `subscription.renewed`, `subscription.canceled`, `webhook.delivery.dead_lettered`, `trunk.health.changed`.
Schemas live in the repo (`api/events/schemas/*.json`) and are validated in CI; breaking changes bump `version`.

### Consumers (first set)
- `billing-consumer`: `call.ended`, `usage.recorded` -> ledger settle.
- `webhook-consumer`: call and chat events -> customer webhooks (existing delivery table).
- `notify-consumer`: trial and billing events -> email.
- `analytics-consumer`: everything -> PostHog and warehouse export.
Each consumer is idempotent by event `id` (processed-events table or Redis set with TTL).

**Acceptance criteria**
- Killing a consumer for 10 minutes loses no events; it catches up on restart.
- Event published for every committed `call.ended`, none for rolled-back runs (test with forced rollback).
- Consumer lag is visible as a metric and alerts above a threshold.

---

## Phase S2: Scale and reliability hardening

**API and workers**
- Split workloads into separately scaled deployments: `web` (stateless API), `voice` (Pipecat pipelines, CPU/network heavy), `ari-manager`, `arq-worker`, `campaign-orchestrator`, `outbox-relay`, consumers. Most already have run scripts in `scripts/`; package them as separate services.
- Autoscale `voice` on active calls per pod (the call concurrency service already counts these) rather than CPU.
- Graceful drain on deploy for active calls (`scripts/drain_web.sh` exists; extend to voice pods, max drain = max call length).
- Text chat turns: stream the LLM reply over SSE/WebSocket instead of holding a plain HTTP request open for the full turn.

**Data**
- Postgres: managed instance with PITR backups, PgBouncer in transaction mode, a read replica for dashboards/reports, and partitioning for the largest append tables (`workflow_runs`, `ledger_entries`, `outbox_events`, logs) by month.
- Redis: managed with replication; separate logical instances for cache, rate limits and ARQ so one cannot evict the other.
- Object storage: recordings to S3-compatible storage with lifecycle rules (for example, move to cold storage after 30 days, delete per retention policy).

**Caching**
- Cache org configuration, model configuration, plan prices and auth/session checks in Redis with short TTLs and explicit invalidation on write (publish `config.changed`).
- HTTP caching/CDN for UI static assets.

**Resilience**
- Timeouts, retries with jitter and circuit breakers around every external provider (LLM, STT, TTS, payment, telephony).
- Provider failover per model type (for example, a secondary STT provider when the primary errors).
- Idempotency keys on all POSTs that create money or calls (`Idempotency-Key` header).
- Per-org quotas and concurrency limits (already started) enforced at the edge for public APIs.

**Acceptance criteria**
- Load test: 500 concurrent calls (or the Q10 target) and 200 req/s on the dashboard API with p95 < 300ms for non-LLM endpoints.
- Rolling deploy during the load test drops zero active calls.
- Losing one Redis replica or one API pod causes no user-visible errors.

---

## Phase S3: Industry-standard operations

**Observability**
- OpenTelemetry tracing across UI proxy -> API -> workers -> providers, with `organization_id` and `workflow_run_id` on every span (the code already sets run context for logs). Export to a backend such as Grafana Tempo or Honeycomb.
- Metrics: Prometheus already present; add RED metrics per route, call setup time, time to first audio, STT/LLM/TTS latency per provider, consumer lag, ledger reconciliation drift.
- SLOs with alerting: call setup success >= 99.5%, time to first bot audio p95 < 1.5s, API availability 99.9%, webhook delivery within 5 minutes 99%.
- Centralized structured logs (Loki or similar) with retention and PII redaction.

**Security and compliance**
- Secrets in a manager (AWS Secrets Manager, Vault, Doppler), not `.env` files.
- Encrypt provider credentials at rest with per-environment keys and rotation.
- Audit log table and UI for admin actions, billing changes, auth events.
- Data retention and deletion jobs (recordings, transcripts) per org setting; DPA-ready for GDPR; India DPDP considerations for Indian users.
- SAST/dependency scanning and container image scanning in CI; quarterly pentest; SOC 2 readiness if selling to enterprises.

**Delivery**
- Infrastructure as code (Terraform) and Kubernetes (or ECS) instead of docker compose on a single host for production.
- CI/CD with staging, migrations gated before deploy, canary releases for the `voice` service.
- Feature flags for every phase above.

**Multi-region (only when Q11 says it is needed)**
- Place `voice` and the SBC/Asterisk close to callers (for example, India and EU) to cut audio latency; keep the control plane (API, Postgres primary) in one region with read replicas.
- Pin each org to a home region for data residency.
- Global DNS/anycast for SIP and WebRTC TURN.
- This is where Kafka (or MirrorMaker/managed replication) becomes worth it, for cross-region event replication.

**Acceptance criteria**
- One trace shows a full call from button click to provider calls.
- Every SLO has a dashboard and an alert routed to on-call.
- Disaster recovery drill: restore Postgres to a point in time in a staging environment within the agreed RTO.

---

## Decisions (2026-12-11)

- Q1: in-house auth (local mode extended). Not Stack Auth.
- Q2: test chat counts as minutes.
- Q4: trial is 30 call minutes; workspace becomes read-only after day 14.
- Q5: auto-renew re-buys the same minute pack.
- Q3, Q6, Q7: plan defaults assumed until confirmed.

## Open questions that block phases

| # | Question | Blocks |
|---|---|---|
| Q1 | Does production run Stack Auth or the built-in local login? Are we free to move to in-house auth (this plan's assumption)? | 0, 1, 2 |
| Q2 | Should test chat be free and unlimited, free with a daily cap, or count against minutes? | 0 |
| Q3 | Trusted device: trust length (30 days?), and should a new country or IP force OTP again? | 2 |
| Q4 | Trial: "30-40 mins" means call minutes? Exact number? Does text chat count? At day 14: lock, read-only, or convert to paid? Any destination limits during trial? | 3 |
| Q5 | Auto-renew model: renew the same minute pack, or monthly/annual subscriptions with included minutes and overage? Do unused minutes roll over? | 4 |
| Q6 | Which currencies first (INR, EUR, GBP, AED?) and fixed local price lists or converted from USD? | 5 |
| Q7 | Which legal entities sell (Indian entity for Razorpay/UPI and GST? EU/UK for VAT?), and do you already have Razorpay, PayPal and Revolut Business merchant accounts? | 5 |
| Q8 | When will Alston's signup spec be ready, and does it cover login too? | 6 |
| Q9 | CTEL details: SIP host, auth (registration or IP allow-list), codecs, DTMF, DID format, expected concurrent calls. Do you already run an Asterisk or SBC? | 7 |
| Q10 | Target scale for the next 12 months: concurrent calls, monthly minutes, number of orgs? This decides Redis Streams vs NATS vs Kafka and the load-test targets. | S1, S2 |
| Q11 | Do you need multi-region or data residency (India, EU) in the next 12 months? Where is production hosted today (Hostinger VPS per `deploy/hostinger`)? | S3 |
