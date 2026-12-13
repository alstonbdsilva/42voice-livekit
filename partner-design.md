# Voice42 partner/client separation and partner commission: design and build plan

Status: built on branch v2 (uncommitted, 2026-12-09); see section 9 for slices. Next migration: `v42_019`. Builds on `billing-design.md` (same conventions: money is `amount_minor BIGINT` + `currency CHAR(3)`; errors are `{"detail": {"code", "message"}}` via `auth_error`; all SQL lives in `api/db/`; every org-scoped read/write filters by `organization_id`).

Rates are stored as basis points (`bps`, 1500 = 15%). Months are calendar months in **UTC**, written `YYYY-MM`.

## 0. Decisions made here that the owner should confirm

**Owner confirmed (2026-12-09):** D1 trial = yes (with D2 cap). D16 copy partner dependencies into the client org = yes. D5 read-only client blocks the partner too = yes. **D4 changed: partners get FULL campaign control** in act-as (create, edit, start, resume, redial, leads) - campaign writes are on the act-as allowlist and spend the client's minutes. Billing, API keys, users and org-settings writes stay excluded. Other decisions stand as written.

| # | Decision | Why / alternative |
|---|---|---|
| D1 | Migrated clients and partner-created clients get the **standard self-signup trial** (`start_trial`, one per email). Paid minutes start at zero as decided | Without it, a migrated client has zero minutes and, once `read_only_enforced` is on, is read-only the moment it is moved: every embed, inbound number and campaign of that client stops. Flip `--no-trial` to get a hard zero |
| D2 | Trial farming guard: a partner may create at most `partner.trial_cap_per_30d` (default 5) trial-granted clients per rolling 30 days; further clients are created with no trial (`trial_denied_reason='partner_cap'`). Super admin can still extend a trial | Partner-created accounts have no device cookie or IP signal |
| D3 | Partner access is a **per-request header** (`X-Act-As-Org`), not a stored switch of `selected_organization_id` | A stored switch leaks into everything that reads the partner's home org (client lists, demotion checks, the partner's own runs) and goes stale across tabs |
| D4 | Act-as covers the agent-building surface plus telephony (section 3.3). **Not** covered: billing, API keys, users, org settings writes, calendar/integration OAuth, **campaign writes** | Campaign writes spend the client's minutes in bulk; add later if partners run campaigns for clients |
| D5 | A partner **cannot edit a read-only client** (same 402 as the client gets) | Read-only is a property of the org; otherwise the partner is a bypass for the gate. Alternative: let partners build before the client pays |
| D6 | No client opt-out of partner access in v1 | Not asked for |
| D7 | Tier rate applies to the **whole month's revenue** (not marginal bands). Tier revenue = all commissionable client payments net of tax, both categories | Reading of "tier by monthly revenue" |
| D8 | Commission is paid **in the currency of the payment** (statement totals per currency). FX is used only to compute tier-qualifying revenue in GBP | Owner scoped FX to tier qualification; avoids FX disputes on payouts |
| D9 | Override = two nullable per-category rates on the partner; the API accepts one value (applied to both) or two. The override **in force when the month is closed** applies to that whole month | Tier is only known at month end, so rates are fixed at close |
| D10 | Category is taken from `plans.commission_category` when set, else from `payments.kind`. | India has one-off packs only in v1, so an Indian "monthly package" is a `pack` and would otherwise earn the top-up rate |
| D11 | Statements are **closed by a super-admin action** ("Close month", one partner or all), not by a timer. Until then the statement is a live preview | Closing is irreversible and the owner pays by hand anyway |
| D12 | Partners earn nothing on their own org's purchases; only on orgs with `partner_org_id` = their org, and only on payments made after the link date | "Clients' revenue" |
| D13 | A disabled partner no longer disables its clients (they are separate, paying orgs). Only the partner's own logins and act-as stop | Behaviour change from today, where clients sit inside the partner org |
| D14 | One client user = one client org. Two users of the same client company each get their own org | Owner wording; merging is manual later |
| D15 | Client sees everything in its own org, including agents the partner created there (today clients see only rows with their own `user_id`) | Otherwise partner-built agents are invisible to the client |
| D16 | Partner-org credentials, tools, KB documents and telephony configs that a client's agent depends on are **copied** into the client org | Keeps agents working; the client was already using them. It does put partner secrets (webhook credentials, carrier credentials, BYO model keys) under the client's org. Dry-run lists every one |

## 1. Audit of what exists

| Thing | Where | Verdict |
|---|---|---|
| Client creation puts the user **into the partner org** | `api/routes/superuser.py::create_normal_user_by_superadmin` (~1112), `api/routes/partner.py::create_user_by_partner` | **Replace** with `accounts.create_partner_client_account` (own org) |
| "My clients" = users whose `selected_organization_id` is my org | `superuser.py::list_all_users`, `_get_manageable_user`, `get_partner_detail/overview`, `organization_client.set_user_partner_status` (demote precondition), `dashboard_client.py:137`, `plan_client.finance_organization_names` | **Rewrite** on `organizations.partner_org_id` |
| Client isolation inside the shared org = `_user_id_scope` (normal_user sees only own `user_id` rows) | copies in `routes/workflow.py`, `campaign.py`, `folder.py`, `organization_usage.py`, `plans.py:341`, `services/dashboard/scope.py` | **Consolidate** into one helper (section 3.5) |
| Super admin cross-org access | `depends.py::ActingInOrganization` + `get_user_for_workflow` (workflow routes only) | **Reuse** the wrapper for partners |
| Billing subject of a run | `quota_service.authorize_workflow_run_start(organization_id=workflow org)` | Already correct: once the workflow is in the client org, the client pays. No change |
| Billing admin | `billing/access.py::require_billing_admin` = super admin or `created_by_user_id` of selected org | Works unchanged **if the client user is the creator of the client org** |
| Read-only gate | `require_billing_write` (customer orgs only) | Unchanged; applies to the acting partner too (D5) |
| `payments.kind='setup'` | reserved, never written | Used for manual setup/build fees (section 5.6) |
| Dispute | `billing_events_client._on_dispute_opened` sets `payments.status='needs_review'`; `clear-review` returns it to `succeeded` | Commission reads the status (section 5.4) |
| `admin_audit_log` | v42_016, `db_client.write_admin_audit` | **Reuse** for partner actions and every commission admin action |
| Sessions | in-house JWT carries only user id; org is read from the DB per request. Stack path overwrites `selected_organization_id` from the Stack team on every request | Migration is instant for in-house users and **unsafe for Stack users** (section 4.6) |

## 2. Data model and migration `v42_019`

One migration creates everything, so later slices never touch alembic or `models.py`.

### 2.1 Altered tables

| Table | Change |
|---|---|
| `organizations` | `partner_org_id INT NULL REFERENCES organizations(id) ON DELETE RESTRICT`, indexed; `partner_linked_at TIMESTAMPTZ NULL`; `commission_package_bps_override INT NULL`, `commission_topup_bps_override INT NULL` (each `CHECK BETWEEN 0 AND 10000`). `CHECK (partner_org_id IS NULL OR (partner_org_id <> id AND org_type = 'customer'))` (no nesting; a partner org is never a client). "Target is a partner org" is enforced in the DB client, in the same transaction as the write |
| `plans` | `commission_category VARCHAR(16) NULL` (`package`/`topup`; NULL = derive from payment kind) |

### 2.2 New tables

| Table | Key columns | Notes |
|---|---|---|
| `commission_accruals` | `id BIGSERIAL`; `partner_org_id` FK RESTRICT; `client_org_id INT` (no FK, survives org deletion); `payment_id UUID NULL` FK `ON DELETE SET NULL`; `kind` (`earn`/`clawback`/`reinstate`/`adjustment`); `category` (`package`/`topup`); `period CHAR(7)`; `paid_at`; `currency`; `net_minor BIGINT` (amount minus tax; 0 for non-earn rows); `gbp_minor BIGINT NULL`; `rate_bps INT NULL`; `commission_minor BIGINT NULL`; `statement_id` FK NULL; `voided_at NULL`; `memo`; `idempotency_key TEXT UNIQUE`; `created_at` | The accrual table. `earn` rows get `rate_bps`/`commission_minor`/`gbp_minor` only at close. Index `(partner_org_id, period) WHERE statement_id IS NULL` |
| `commission_statements` | `id`; `partner_org_id` FK RESTRICT; `period`; `status` (`closed`/`paid`); `tier_name`; `revenue_gbp_minor`; `package_rate_bps`, `topup_rate_bps`; `override_applied BOOL`; `tiers JSONB`, `fx_rates JSONB` (snapshots); `totals JSONB` (`{currency: {package_net, topup_net, earned, clawed_back, adjustments, payable}}`); `closed_at`, `closed_by`; `paid_at`, `paid_by`, `paid_reference`, `paid_note` | `UNIQUE (partner_org_id, period)`. No `open` rows: an open month is computed on read |
| `org_migration_log` | `id BIGSERIAL`; `batch_id UUID`; `partner_org_id`; `client_user_id`; `client_org_id`; `table_name`; `row_pk TEXT`; `action` (`create_org`/`move`/`copy`/`rewrite`/`membership`); `old_value JSONB`, `new_value JSONB`; `created_at`; `rolled_back_at NULL` | Manifest for rollback and audit of the client migration (section 4) |

Settings (existing `plan_settings` via `get_billing_setting`/`upsert_billing_setting`; no table):

- `commission.tiers`: `[{"name":"Bronze","min_gbp_minor":0,"package_bps":1500,"topup_bps":1000},{"name":"Silver","min_gbp_minor":200000,"package_bps":2000,"topup_bps":1200},{"name":"Gold","min_gbp_minor":1000000,"package_bps":2500,"topup_bps":1500}]` (seeded by the migration; validated on write: first `min` is 0, strictly increasing, bps 0..10000).
- `commission.fx_rates`: `{"USD":"0.79","EUR":"0.85","INR":"0.0094"}` = GBP per 1 unit, decimal strings. GBP is implicitly 1.
- `partner.trial_cap_per_30d`: `5`.

### 2.3 Immutability (triggers, same pattern as the ledger)

- `commission_statements`: `DELETE` rejected. `UPDATE` allowed only for `closed -> paid` touching `status` and `paid_*`.
- `commission_accruals`: `UPDATE`/`DELETE` rejected when `OLD.statement_id IS NOT NULL`.

Downgrade drops the new tables/columns; it refuses if any org has `partner_org_id` set (data would be lost).

## 3. Access model

### 3.1 Org shape

A client org is `org_type='customer'`, `partner_org_id=<partner org>`, `created_by_user_id=<the client user>` (this is what makes the client its own billing admin and the partner not), `provider_id='org_{user.provider_id}'`. The client user is its only member. No normal user is ever a member of a partner org again (guarded in `accounts.create_partner_client_account`, checked by `--verify`, section 4.5).

`promote-to-partner` gains a precondition `partner_org_id IS NULL` (`code: client_of_partner`). `demote-to-client` and `delete_partner` count clients as `organizations WHERE partner_org_id = :org` and refuse while any exist. Super admin can re-parent a client org (section 6.2); that sets `partner_linked_at = now()`.

### 3.2 "Act as client org": one resolver, per request

Header `X-Act-As-Org: <org id>` (WebSocket: query `act_as_org`). Resolved in **one function**, `api/services/auth/act_as.py::resolve_act_as(user, target_org_id, method, route_path)`, called from `get_user` (JWT paths only) and `get_user_ws`. `get_user` gains `request: Request`; `get_superuser`/`get_admin_user` call it without one, so super-admin and partner-admin routes can never act-as.

Checks, in order, all fail closed:

1. Authenticated by **API key** -> 403 `act_as_not_allowed`. Keys stay bound to their own org; MCP likewise.
2. `user.role == partner_admin`, not super admin, and `ensure_account_active` passed (partner user and partner org enabled). Home org = `user.selected_organization_id`, must be `org_type='partner'`.
3. `(method, route path template)` is in `ACT_AS_ROUTES` (section 3.3), read from `request.scope["route"].path` -> else 403 `act_as_not_allowed`. Header is ignored (not an error) only on `/auth/*` and `/user/me`-style identity routes.
4. Target lookup is one query: `organizations WHERE id=:target AND partner_org_id=:home AND org_type='customer'` (`db_client.get_client_org_for_partner`). No row -> **404** (does not reveal that another partner's client exists). Target `is_active=false` -> 403.
5. Non-GET request: write one `admin_audit_log` row before the handler runs (section 3.6).
6. Return `ActingInOrganization(user, target.id)` with two extra attributes: `acting_partner_org_id`, `is_acting=True`.

Because every route already scopes by `user.selected_organization_id`, the wrapper makes each allowlisted route operate on the client org with no per-route change, and the AGENTS.md rule holds unchanged: every query is still filtered by one `organization_id`, which is now the validated client org. `user.id` stays the partner's, so `created_by` on anything the partner makes is truthful.

Why not per-route checks: 100+ handlers would each need a second org branch; one missed branch is a tenant leak. Why not a stored switch: D3.

### 3.3 Routes covered (`ACT_AS_ROUTES`, an explicit allowlist by router prefix and method)

| Router | Methods | Note |
|---|---|---|
| `/workflow/**`, `/workflow-text-chat/**`, agent stream, node types | all | view, edit, publish, test chat, start test run, run history |
| `/tool`, `/knowledge-base`, `/credentials`, `/folder`, `/workflow-recordings`, workflow embed tokens | all | what the builder needs |
| `/telephony/**` (configs, trunks, numbers) | all | partner sets up the client's carrier |
| S3 signed URLs, WebRTC signalling (WS), TURN credentials | as needed by the above | uploads, recordings playback, test calls |
| `/campaign/**`, reports, dashboard, organization usage, organization model configuration, calendar | **GET only** | D4 |
| `/billing/**`, `/plans/**` writes, service/API keys, `/user`, `/organizations` writes, calendar connections, integrations, `/superuser`, `/partner`, `/email` | **never** | |

A test enumerates `app.routes` and snapshot-asserts the exact set of act-as-enabled `(method, path)` pairs, so a new route is denied until someone adds it on purpose.

### 3.4 Billing interaction

- **Who pays:** unchanged code path. The run's billing subject is the workflow's org, so a test call, test chat, or published-agent call on a client agent reserves and settles against the **client's** ledger no matter who started it. Partners have no "unlimited" exemption (`is_unlimited_user` is super admin only). A test asserts the partner org's balance is untouched.
- **`require_billing_admin`:** billing routes are outside the allowlist (step 3), and even if one were added by mistake, the acting user is not `created_by_user_id` of the client org -> 403. Two locks.
- **`require_billing_write`:** depends on `get_user`, so it sees the client org. Client `read_only` -> the partner gets the same 402 `billing_read_only` (D5); the UI shows "This client's trial has ended. They need to choose a plan." Partners see client balance and status through section 6.1, never payment methods or invoices.
- Out of minutes (paid before): partner can edit, cannot run. Same as the client.

### 3.5 Client sees its whole org (D15)

Replace the copies of `_user_id_scope` with `api/services/auth/scope.py::user_id_scope(user)`: returns `user.id` only when the user is a `normal_user` **and** their selected org is `org_type='partner'` (the legacy shared layout, which no longer exists after migration but stays as a safety net); otherwise `None`. `resolve_dashboard_scope` gets the same rule. Partner dashboard = the partner's own org only; client numbers come from section 6.1.

### 3.6 Audit

`admin_audit_log` row per mutating act-as request: `actor_user_id` = partner user, `actor_role='partner_admin'`, `action='partner.act_as'`, `target_type='organization'`, `target_id` = `organization_id` = client org, `after={"method","route","path"}`, `ip`, `user_agent`, `request_id`. No request bodies (prompts, secrets). `POST /partner/clients/{id}/act-as/start` writes `partner.act_as.start` so entering a workspace is logged even if the partner only reads. Index already exists on `(target_type, target_id, occurred_at)`.

## 4. Migration of existing clients

Files: `api/db/partner_migration_client.py` (all SQL), `api/services/partners/client_migration.py` (orchestration), `api/scripts/migrate_partner_clients.py` (CLI).

```
python -m api.scripts.migrate_partner_clients --dry-run [--partner-org ID]      # default mode
python -m api.scripts.migrate_partner_clients --execute --partner-org ID [--no-trial]
python -m api.scripts.migrate_partner_clients --verify
python -m api.scripts.migrate_partner_clients --rollback --batch UUID [--client-org ID]
```

### 4.1 Who is migrated

Every user who is a member of an `org_type='partner'` org, has `role='normal_user'`, is not a super admin, and is not that org's `created_by_user_id`. Partner admins and super admins stay.

### 4.2 Per client: one DB transaction, all or nothing

1. Lock the partner org row `FOR UPDATE`. Skip the user if already migrated (selected org has `partner_org_id` set): this is the idempotency check.
2. Create the client org (3.1), `ensure_organization_bootstrapped`, billing account.
3. Move/copy rows per 4.3, writing one `org_migration_log` row per touched row (old and new values).
4. Membership: remove from partner org, add to client org, set `selected_organization_id`.
5. Commit. Then (outside the transaction, idempotent): S3 copies for copied rows, `start_trial` unless `--no-trial`.

`--dry-run` runs steps 1 to 4 for real and then **rolls back**, so the report is exactly what execute would do. Report per client: row counts per table, every copy/clone, every `needs_manual` item, routing conflicts.

Refuses to start for a partner org that has a running campaign, a `queued_runs` row in `processing`, or a `held` usage reservation (calls in flight). Pause campaigns first.

### 4.3 Every org-scoped table

Anchor rule: **a workflow follows `workflows.user_id`; everything hanging off a workflow follows the workflow; library resources follow their creator; anything on the other side that references them gets a copy.**

| Table | Creator known from | Rule |
|---|---|---|
| `workflows` | `user_id` | Move if `user_id` = client. `user_id` NULL or a deleted user: **stays with partner**, listed in the report |
| `workflow_definitions`, `workflow_runs`, `workflow_run_text_sessions` | parent workflow / run | Follow implicitly (no org column) |
| `agent_triggers`, `embed_tokens` (+`embed_sessions`), `webhook_deliveries` | parent workflow / run | Follow the workflow; update `organization_id`. Tokens and trigger paths are unchanged, so embeds and triggers keep working |
| `workflow_recordings` | `workflow_id`, else `created_by` | With `workflow_id`: follow it. Without: library rule |
| `campaigns` (+`queued_runs`) | `workflow_id`, then `created_by` | Follow the campaign's workflow (workflow wins over creator). `telephony_configuration_id` re-pointed to the moved/cloned config |
| `tools`, `external_credentials`, `knowledge_base_documents` (+`knowledge_base_chunks`) | `created_by` | **Library rule:** move if created by the client. Then scan definitions (all versions and drafts) on both sides for `tool_uuids`, `document_uuids`, `*_credential_uuid`, `greeting_recording_id`: a resource referenced from the other org is **copied** there with a new uuid and the referencing definitions are rewritten by exact uuid string replacement (logged with the old JSON) |
| `folders` | none | Get-or-create a folder of the same name in the client org and re-point the moved workflows. Originals stay |
| `telephony_configurations` (+`telephony_trunks`) | none | Stays with partner, unless every number and campaign on it belongs to one moving client and no partner workflow uses it: then it moves whole |
| `telephony_phone_numbers` | `inbound_workflow_id` | A number routed to a moved workflow must move (a number and its inbound agent must share an org). If its config moved: follows. If the config is shared: the config is **cloned** into the client org (name suffixed, trunks cloned, ids re-pointed) and the number moves to the clone. Unrouted numbers stay. After the move run `find_inbound_routing_conflicts`; any hit aborts that client. **Persistent-connection providers (ARI) are never cloned**: reported `needs_manual` |
| `api_keys` | `created_by` | Client-created keys move (hash unchanged; they now authenticate into the client org). Partner-created keys stay |
| `integrations` | `created_by` | Follow creator |
| `calendar_connections`, `appointments` | `user_id` | Follow the user; `appointments.user_id` NULL stays |
| `organization_configurations` | none | New org is bootstrapped, then `MODEL_CONFIGURATION_V2` and `ORGANIZATION_PREFERENCES` are copied so agents behave the same. Report flags BYO provider keys in the copy (D16). Not copied: Langfuse, legacy telephony keys, concurrency limit (default) |
| `org_platform_config` | none | Copied |
| `user_configurations` | per user | Travels with the user, nothing to do |
| `organization_usage_cycles`, `plan_usage`, `plan_blocked_calls`, `plan_purchases` (legacy), `org_subscriptions` (dead) | - | Stay with partner as history |
| `billing_accounts`, `payment_methods`, `subscriptions`, `payments`, `ledger_*`, `usage_reservations`, `trial_grants` | - | Stay with partner. Client org starts with a fresh billing account, zero paid minutes |
| `admin_audit_log` | - | Untouched (append-only history) |
| `organization_users`, `users.selected_organization_id` | - | Step 4 |

Stored files: moved rows keep their stored `storage_key`/S3 key (old org id in the path is harmless). **Builder must confirm no reader recomputes a key from the org id** (`knowledge_base/{org}/...`, `recordings/{org}/...`, `campaigns/{org}/...`) before execute. Copied KB documents and recordings get a real S3 object copy under the new org prefix, so deleting one copy cannot break the other.

### 4.4 Rollback

`--rollback --batch` replays `org_migration_log` in reverse per client, in one transaction: moved rows go back by primary key, copies and clones are deleted, rewritten definitions get their old JSON, membership and selected org are restored, the client org is deleted. **Refused** for a client org that has a succeeded payment, a non-trial ledger grant, or any row created after the migration that the log does not know (reported, not guessed). So rollback is a tool for the first hours, not a permanent undo. A `pg_dump` before `--execute` is mandatory and is the only complete undo.

### 4.5 `--verify` (also the acceptance check)

Zero normal users are members of a partner org. Every client org has exactly one member, who is its `created_by_user_id`. No phone number has `inbound_workflow_id` in another org; no campaign, embed token, trigger, recording or definition reference crosses orgs. `find_inbound_routing_conflicts` is empty. Row counts per table before = after (moves) plus logged copies.

### 4.6 Risks

| Risk | What happens | Mitigation |
|---|---|---|
| Zero minutes on day one | Client embeds, inbound numbers and campaigns stop as soon as the client org has no balance | D1 trial; email clients before the run; super admin `adjust` for anyone who needs runway |
| Shared telephony config | Clone duplicates the partner's carrier credentials into the client org; the client's calls still bill the partner's carrier account | Listed in dry-run; partner replaces with the client's own carrier later. ARI never cloned |
| Phone numbers | A number can route to one org only; moving it removes it from the partner's caller-id pool. Default caller id may be lost | Report lists every moved number; `uq_phone_numbers_default_caller` re-checked |
| Partner API keys | A partner key used by a client's integration no longer reaches the moved agents (404) | Report lists partner keys with last-used time; client creates its own key |
| Client API keys | Keep working but now act in the client org: anything they did against partner-owned agents stops | Intended |
| Embed tokens / triggers | Keep working; usage now bills the client | Intended; covered by the zero-minutes risk |
| Copied secrets | Partner's webhook credentials and BYO model keys end up in the client org (D16) | Dry-run lists them; `--no-copy-credentials` leaves the reference dangling and reports it |
| In-house sessions | Org is read from the DB per request, so the move is effective on the next request. The UI still holds the old org id and org-keyed caches until reload | Run in a quiet window; a reload fixes it |
| Stack sessions | `get_user` (Stack path) re-adds the user to the Stack team's org and resets `selected_organization_id` on every request, undoing the move | Script refuses unless `AUTH_PROVIDER == 'local'` and reports any client whose `provider_id` is a Stack id as `needs_manual` |
| Worker caches and Redis | Cached telephony configs/credentials per worker and per-org concurrency counters still point at the old org | No calls in flight (4.2 precondition); restart API, ARQ and ARI workers after the run |
| Creator unknowable | `workflows.user_id` NULL, creator deleted, or a partner-built agent meant for a client | Stays with partner; partner or super admin re-creates/duplicates it into the client org through act-as |

## 5. Commission engine

Files: `api/db/commission_client.py`, `api/services/commission/engine.py`, `api/tasks/commission.py`.

### 5.1 Categories

| `payments.kind` | Category | Rate (Bronze / Silver / Gold) |
|---|---|---|
| `subscription_initial`, `subscription_renewal`, `setup` | `package` | 15% / 20% / 25% |
| `pack`, `auto_topup` | `topup` | 10% / 12% / 15% |
| `migration` | none | not commissionable |

`plans.commission_category`, when set, overrides the kind-derived category (D10).

### 5.2 Accrual: an idempotent sweep, not code inside the payment transaction

`engine.accrue(partner_org_id=None)` runs one `INSERT ... SELECT ... ON CONFLICT (idempotency_key) DO NOTHING`:

- for every `payments` row with `status='succeeded'`, a commissionable kind, `livemode=true` (or env `COMMISSION_INCLUDE_TEST_PAYMENTS=true` for staging), whose org has `partner_org_id` set and `paid_at >= partner_linked_at`;
- key `earn:{payment_id}`; `net_minor = amount_minor - tax_minor`; `period` = UTC month of `paid_at`; partner taken from the org at sweep time.

Called from three places: enqueued after commit in `services/billing/events.py::process_webhook_event` (next to `_notify`, never fails the webhook job); an hourly ARQ cron; and first thing inside statement close. Re-parenting a client runs it before changing the link.

Why not in `_grant_success`: a commission bug must never be able to fail or roll back a customer payment, and the sweep self-heals after any outage. The unique key makes the three callers safe to overlap.

### 5.3 Closing a month (`engine.close(partner_org_id, period, actor)`)

One transaction, partner org row locked `FOR UPDATE`. If a statement for `(partner, period)` exists, return it (idempotent). Periods close in order per partner; a period that is not over cannot be closed.

1. Run `accrue` for this partner.
2. Lines = this partner's unstatemented, un-voided `earn` rows with `period <= P` whose payment is `succeeded` **now**. Rows from an earlier month (late webhook, dispute won) simply land on this statement and count as this month's.
3. `revenue_gbp_minor` = sum of `net_minor x fx[currency]`, rounded half-up per line. A currency with no FX rate -> 409 `fx_rate_missing` (nothing is written).
4. Tier = highest tier with `min_gbp_minor <= revenue`. Rates = partner override per category when set, else the tier's.
5. Per line: `commission_minor = round_half_up(net_minor x rate_bps / 10000)`; store `rate_bps`, `gbp_minor`.
6. Add this partner's unstatemented `clawback`, `reinstate` and `adjustment` rows (they carry their own fixed `commission_minor`; they do not change tier revenue).
7. Insert the statement with snapshots of tiers, FX rates, rates, tier name and per-currency totals; set `statement_id` on every included row. From here the triggers make it immutable.

No statement is written for a month with no rows. A negative `payable` in a currency is allowed; `mark-paid` records it as settled and inserts an `adjustment` of the same negative amount into the next period (`carry:{statement_id}:{currency}`).

Preview (`engine.preview`) is the same computation without writes; it also returns "revenue to next tier".

### 5.4 Chargebacks and disputes (no refunds exist; this is the only clawback path)

The sweep also reconciles accruals against `payments.status`:

| Situation | Action | Key |
|---|---|---|
| `earn` not yet on a statement, payment no longer `succeeded` | Not payable (excluded at close). If the payment ends `refunded`: set `voided_at` | - |
| `earn` on a closed/paid statement, payment becomes `needs_review` (dispute opened) or `refunded` | Insert `clawback` = minus the commission originally paid (pro rata to `refunded_minor` for a partial), current period | `clawback:{payment_id}` |
| That dispute is won (`clear-review` -> `succeeded`) | Insert `reinstate` = plus the same amount | `reinstate:{payment_id}` |
| Anything messier (second dispute, gateway-dashboard refund after a reinstate) | Super admin `adjustment` with a reason | `adj:{uuid}` |

Closed statements are never edited: corrections are always new rows in the next statement.

### 5.5 Payout

`mark-paid` sets `status='paid'`, `paid_at`, `paid_by`, `paid_reference`, `paid_note`. Idempotent (already paid -> returns it). Money moves outside the platform.

### 5.6 Manual setup/build fees

Super admin records one as a `payments` row: `provider='manual'`, `kind='setup'`, `status='succeeded'`, `livemode=true`, `amount_minor`, `tax_minor`, `currency`, `paid_at`, client org, `provider_payment_id` = the caller's idempotency key (the existing unique index on `(provider, provider_payment_id)` makes the entry exactly-once), description in `payment_method_summary`. It posts the money ledger entries (`pay:{id}`) so revenue reports are right, grants no minutes, and is picked up by the sweep like any payment. Ledger invariant check D in `billing_cutover_client._CHECKS` gains `AND p.kind <> 'setup'`. A wrong entry is corrected with a commission `adjustment` plus a reversing manual fee (negative amounts are rejected; the reversal is a ledger adjustment by super admin).

## 6. Routes

### 6.1 Partner (`/api/v1/partner`, dependency `get_partner_admin`: partner_admin, home org is a partner org, not acting; every query filtered by `partner_org_id = home org`)

| Route | Returns |
|---|---|
| `GET /partner/clients` | Client orgs: id, owner name/email, active, billing status, minutes available, agents count, last run, created |
| `POST /partner/clients` | Create client (own org, D1/D2). `POST /partner/users` and `POST /superuser/users` become thin callers of the same service |
| `GET /partner/clients/{org_id}` | Detail; 404 if not mine |
| `GET /partner/clients/{org_id}/usage?from&to` | Minutes used per day, run counts, balance, next expiry, billing status, current plan name. No payment methods, no invoices |
| `POST /partner/clients/{org_id}/act-as/start` | Validates, writes the audit row, returns the client summary for the banner |
| `GET /partner/commission/summary?period` | Preview: revenue GBP, tier, rates, to-next-tier, provisional commission per currency |
| `GET /partner/commission/statements`, `GET .../{id}` | Closed statements and their lines (client, date, category, net, rate, commission) |

### 6.2 Super admin (`/api/v1/superuser/commission`, `get_superuser`, every write audited with before/after)

| Route | Purpose |
|---|---|
| `GET/PUT /tiers` | Tier table |
| `GET/PUT /fx-rates` | FX to GBP |
| `GET/PUT /partners/{partner_org_id}/override` | Body `{rate_bps}` or `{package_bps, topup_bps}`; `null` clears |
| `GET /statements?period&status&partner_org_id`, `GET /statements/{id}` | List, detail |
| `GET /statements/preview?partner_org_id&period` | Live preview |
| `POST /statements/close` | `{period, partner_org_id?}`; omitted partner = all partners with rows |
| `POST /statements/{id}/mark-paid` | `{paid_reference, paid_note?, paid_at?}` |
| `POST /manual-fees` | Section 5.6 |
| `POST /adjustments` | `{partner_org_id, currency, amount_minor, category, reason}` |
| `PUT /superuser/organizations/{org_id}/partner` | Link, move or unlink a client org `{partner_org_id|null, reason}` |

## 7. UI

| Page | Content |
|---|---|
| `/partner/clients` | Table from 6.1, "Add client" dialog, row action "Open workspace" |
| `/partner/clients/[orgId]` | Usage chart, balance and status, "Open workspace" |
| Act-as mode | `ui/src/lib/actAs.ts` keeps the org id in **`sessionStorage`** (per tab, never `localStorage`). The request interceptor in `ui/src/lib/apiClient.ts` adds `X-Act-As-Org`. Enter and exit are full page loads (drops org-keyed caches). `AppLayout` shows a fixed banner "Working in {client}. Exit"; `AppSidebar` shows only allowlisted sections; `BillingContext`, notifications and anything on a denied route do not fetch while acting. A 403 `act_as_not_allowed` or 404 exits the mode. `billingApi.ts`/`plansApi.ts` never send the header |
| `/partner/commission` | This month: tier, progress to next tier, provisional commission. Statements list and detail |
| `/superadmin/commission` | Tabs: Statements (preview, close month, mark paid), Tiers, FX rates, Manual fees and adjustments |
| `/superadmin/partners/[id]` | Clients by `partner_org_id`, override card, link to statements |
| `/superadmin/users/[id]` | "Assign to partner" for a client org |

Partner and commission calls use hand-written fetchers (`ui/src/lib/partnerApi.ts`, `commissionApi.ts`, like `billingApi.ts`), so UI slices do not wait for client regeneration.

## 8. Edge cases

- Another partner's client id in the header or a partner route: 404, identical to a non-existent org.
- Partner demoted or disabled mid-session: next request fails step 2. Client re-parented mid-session: step 4 returns 404.
- Client promoted to partner: refused while `partner_org_id` is set.
- Partner deleted: refused while it has clients or any accrual/statement (FK RESTRICT). Disable instead.
- Client org deleted: `payments` cascade away; accruals keep `net_minor`, currency and the id inside `idempotency_key` (`payment_id` goes NULL, treated as payable).
- Payment succeeds for a client linked later: no commission (`paid_at < partner_linked_at`).
- Test-mode payments: never accrued in production.
- Two workers close the same month: the org row lock plus `UNIQUE (partner_org_id, period)`; the second returns the first's statement.
- Tier table or FX edited after close: closed statements show their own snapshots.
- Override of 0 bps is valid (partner earns nothing in that category); NULL means "use tier".
- Partner at exactly £2,000.00 net: Silver (`>=`).
- A client user who is also a member of a second partner org: reported `needs_manual`, not migrated.
- Partner creates an agent in a client org while acting, then is unlinked: the agent stays with the client.

## 9. Build slices

Model tier: Sonnet unless marked. A slice owns its files; nothing else edits them.

| # | Slice | Files owned | Depends | Acceptance tests | Tier |
|---|---|---|---|---|---|
| 1 | Schema and scaffolding | `api/alembic/versions/v42_019_partner_clients_commission.py`, `api/db/models.py`, `api/db/db_client.py`, `api/routes/main.py`; empty stubs for `api/db/{partner_client,partner_migration_client,commission_client,commission_admin_client}.py`, `api/routes/{partner_clients,partner_commission,commission_admin}.py` | - | upgrade/downgrade round trip; CHECK rejects self-link and partner-as-client; triggers reject edits to a closed statement and its lines; tiers seeded | Sonnet |
| 2 | Act-as resolver | `api/services/auth/act_as.py`, `api/services/auth/depends.py`, `api/tests/test_act_as.py` | 1 | each of the 6 checks; other partner's client -> 404; API key -> 403; route snapshot test (3.3); mutating request writes one audit row; WS path; run on client agent debits client ledger and leaves partner's untouched; read-only client -> 402 for the partner | **Opus** |
| 3 | Client creation and linkage rewrite | `api/services/accounts.py`, `api/routes/superuser.py`, `api/routes/partner.py`, `api/db/organization_client.py`, `api/db/user_client.py`, `api/db/dashboard_client.py`, `api/db/plan_client.py` | 1 | new client gets own org with correct creator/link/trial; trial cap (D2); partner lists only own clients; partner cannot manage another partner's client; promote/demote/delete preconditions | Sonnet |
| 4 | Client sees whole org | `api/services/auth/scope.py`, `api/routes/{workflow,campaign,folder,organization_usage,plans}.py`, `api/services/dashboard/scope.py` | 1 | client in own org sees partner-created agent; normal user left in a partner org still sees only own rows; existing scope tests pass | **Opus** |
| 5 | Partner client routes | `api/routes/partner_clients.py`, `api/schemas/partner.py`, `api/db/partner_client.py` | 2, 3 | every route 404s for a foreign client; usage numbers match the ledger; act-as start is audited | Sonnet |
| 6 | Client migration script | `api/db/partner_migration_client.py`, `api/services/partners/client_migration.py`, `api/scripts/migrate_partner_clients.py`, `api/tests/test_partner_client_migration.py` | 1 | fixture partner with 2 clients sharing a tool, a KB doc, a telephony config and a folder: dry-run changes nothing; execute passes `--verify`; second execute is a no-op; rollback restores a byte-identical snapshot of the touched rows; refuses with a running campaign; Stack user reported, not moved | **Opus** |
| 7 | Commission engine | `api/db/commission_client.py`, `api/services/commission/engine.py`, `api/tasks/commission.py`, `api/services/billing/events.py`, `api/tasks/arq.py`, `api/tasks/function_names.py`, `api/tests/test_commission_engine.py` | 1 | sweep twice = same rows; tier boundaries (£1,999.99 / £2,000 / £10,000); mixed GBP+INR month; override one category only; missing FX blocks close; double close returns the same statement; closed statement cannot be changed; dispute after close -> clawback, won -> reinstate; held earn lands on the next statement; webhook job still succeeds when the sweep raises | **Opus** |
| 8 | Commission admin routes and manual fees | `api/routes/commission_admin.py`, `api/schemas/commission.py`, `api/db/commission_admin_client.py`, `api/db/billing_cutover_client.py` | 7 | non-super-admin 403 everywhere; tier validation; manual fee is exactly-once on a repeated key, posts balanced ledger entries, passes invariants, earns package rate; every write has an audit row; re-parent sweeps first | Sonnet |
| 9 | Partner commission routes | `api/routes/partner_commission.py` | 7 | partner sees only own statements and lines; preview equals what close then produces | Sonnet |
| 10 | UI: clients and act-as | `ui/src/lib/{actAs,partnerApi}.ts`, `ui/src/lib/apiClient.ts`, `ui/src/components/layout/{AppLayout,AppSidebar}.tsx`, `ui/src/context/BillingContext.tsx`, `ui/src/app/partner/clients/**`, `ui/src/components/partner/**` | 5 | header sent only while acting and never by billing fetchers; banner and exit; 403/404 exits the mode; two tabs hold different clients | Sonnet |
| 11 | UI: commission | `ui/src/lib/commissionApi.ts`, `ui/src/app/partner/commission/**`, `ui/src/app/superadmin/commission/**`, `ui/src/app/superadmin/partners/[id]/page.tsx`, `ui/src/app/superadmin/users/[id]/page.tsx` | 8, 9 (nav links are added by slice 10) | close and mark-paid flows; override form accepts one or two values; errors rendered through `detailFromError` | Sonnet |
| 12 | Client regeneration and docs | `ui/src/client/*`, `docs/**`, `api/.env.example` | 5, 8, 9 | `npm run generate-client` clean; type check passes | Haiku |
| 13 | Tenant-isolation review | none (review only; fixes go back to the owning slice) | 2, 3, 4, 5, 6 | cross-tenant matrix: partner A, partner B, client of A, client of B, unlinked customer, against every partner route and every act-as route | **Opus** |

Parallel groups (no shared files inside a group): **A** = 1. **B** = 2, 3, 4, 6, 7. **C** = 5, 8, 9. **D** = 10, 11. **E** = 12, 13.

Rollout: deploy 1 to 5 (new clients stop landing in partner orgs) -> `pg_dump` -> dry-run, owner reviews the report -> pause campaigns -> execute one partner at a time -> `--verify` -> restart workers -> deploy commission (7 to 11); commission needs no backfill because every earlier payment was sandbox.
