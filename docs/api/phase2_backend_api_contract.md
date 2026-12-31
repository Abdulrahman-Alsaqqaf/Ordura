# ORDURA — Canonical Backend API Inventory & Contract

> **Contract Version:** `2.4.0` (OpenAPI `3.1` Parity — `86` total operations: `2` operational probes + `84` functional business APIs; `4` docs utility routes disabled in `production`)\
> **Official Platform Classification:** Multi-Tenant Cloud-Based Platform (**منصة سحابية متعددة المستأجرين**)\
> **Authoritative Baselines:** `ADR-001..008`, `Migrations 001–017` (`a3b45f661717`), `docs/planning/ordura_requirements_baseline_v1_1.md` (`v1.1.1`), `docs/development/production_operations_runbook.md`\
> **Base API Prefix:** `/api/v1`\
> **Database Runtime Role:** Direct `ordura_app` (`NON-SUPERUSER`, `NOBYPASSRLS`, transaction-local `PostgreSQL FORCE RLS`, zero `SET ROLE` / `SET LOCAL ROLE`)\
> **Source of Truth & Drift Verification:** FastAPI live route registry (`backend.app.main:app`) and OpenAPI `3.1` schema (`app.openapi()`), verified offline via `scripts/check_api_inventory.py` and `scripts/check_partner_contract_parity.py`

---

## 1. Global API Conventions & Security Invariants

1. **Content & Encoding:** All JSON request and response bodies use UTF-8 (`application/json`).
2. **Timestamps (`TIMESTAMPTZ`):**
   - All response timestamps are ISO-8601 timezone-aware `UTC` timestamps.
   - Query filter bounds (`placed_from`, `placed_to`) **MUST** include an explicit timezone offset (e.g., `Z` or `+03:00`); naive timestamps without offset are rejected with **`422 Unprocessable Entity`**.
3. **Monetary Representation (`NUMERIC(14, 3)` — `S6-D4`):**
   - All monetary fields (`total_amount`, `subtotal_amount`, `discount_total`, `delivery_fee`, `tax_total`, `unit_price`, `line_total`) preserve exact `Decimal` precision and serialize in JSON strictly as **fixed 3-decimal strings** (e.g., `"95.500"`, `"0.000"`), or `null` when optional and absent. Binary floating-point values are never emitted.
   - `currency` is always a trimmed 3-letter uppercase ISO-4217 code (`^[A-Z]{3}$`, default `"YER"` per `CONF-07`, e.g., `"YER"`).
4. **Strict Non-Disclosure Exclusions:**
   - The following fields are **NEVER** exposed by any HTTP endpoint:
     - `raw_payload` (raw partner webhook bytes)
     - `source_extras` (excluded from Read APIs per `S6-D4`)
     - `content_hash`, `content_hash_version` (internal deduplication fields)
     - `menu_item_id` (not exposed on Phase 2 order line-item DTOs; catalog CRUD & `APPLY_EVENT` mapping resolution belong to Phase 3 Backend Prep)
     - `tenant_id`, `integration_id` on order DTOs (internal tenancy/integration routing identifiers; note `ActiveIntegrationSummaryDTO` intentionally exposes `integration_id` for the current tenant's active partner list without exposing `tenant_id`)
     - `actor_user_id`, `external_event_id`, `dedup_key`, `dedup_key_type`, `raw_event_id`, `job_id` (internal audit/traceability fields on status history DTOs)
     - `refresh_token` and `csrf_token` in JSON bodies (transported exclusively via host-only cookies)
     - `adapter_name`, `clock_skew_suspected`, raw `source_configs` rows, API keys, passwords, webhook/signing secrets, `dev_secret`, encrypted credential blobs, database DSNs, or unfiltered security headers.
5. **Canonical Order Status Enum (`CANONICAL_ORDER_STATUSES`):**
   - `NEW`, `PENDING_CONFIRMATION`, `PREPARING`, `READY`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`.
   - Terminal statuses: `DELIVERED`, `CANCELLED`.

---

## 2. Canonical Registered Route Inventory (OpenAPI 3.1 Parity)

This section is the **single canonical route inventory** for ORDURA. Counts and routes are derived directly from FastAPI's mounted route registry (`app.routes`) and generated OpenAPI `3.1` schema (`app.openapi()["paths"]`), explicitly separating **Operational / Health Probes**, **Functional Business APIs**, and **FastAPI Built-In Documentation Utilities** to prevent manual counting ambiguity (such as historical `10`-vs-`11` totals).

### 2.1 Inventory Count Summary

<!-- API_INVENTORY:SUMMARY:START -->
| Metric Key | Category | Count | Included in OpenAPI `paths` |
| :--- | :--- | :---: | :---: |
| `operational_probe_routes` | Operational & Health Probes | `2` | Yes |
| `functional_business_routes` | Functional Business APIs | `84` | Yes |
| `openapi_total_operations` | Total OpenAPI Mounted HTTP Operations (`2 + 84`) | `86` | Yes |
| `docs_utility_routes` | FastAPI Built-In Documentation / OpenAPI Utilities | `4` | No (`include_in_schema=False`) |
<!-- API_INVENTORY:SUMMARY:END -->

> **Reconciliation Note:** Historical Phase 2 notes occasionally cited `10` (`/api/v1/*` only) vs `11` (all OpenAPI routes including root `/health`). Pre-Phase 3 Slices 2 & 4 reached `13` OpenAPI operations, Phase 3 Backend Prep `P3-BP-1` added 4 menu-item routes (`17` OpenAPI), and `P3-BP-2` added 4 trusted-store and partner-mapping routes under `/api/v1/catalog/stores` and `/api/v1/catalog/mappings*`, bringing the authoritative OpenAPI set to **`21` operations** (**`2` operational/health probes** + **`19` functional business APIs**), with **`4` FastAPI documentation utility routes** documented separately and never counted as business endpoints.

### 2.2 Operational & Health Probe Routes (Public / Non-Business)

<!-- API_INVENTORY:OPERATIONAL:START -->
| Method | Path | Category | Auth Requirement | Tenant Scope | Purpose |
| :---: | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | Operational Probe | None (Public) | Non-tenant-scoped | Root liveness & PostgreSQL `ordura_app` connectivity check |
| `GET` | `/api/v1/health` | Operational Probe | None (Public) | Non-tenant-scoped | Versioned liveness & PostgreSQL `ordura_app` connectivity check |
<!-- API_INVENTORY:OPERATIONAL:END -->

### 2.3 Functional Business API Routes

<!-- API_INVENTORY:FUNCTIONAL:START -->
| Method | Path | Category | Auth Requirement | Tenant Scope | Allowed Actors / Roles | Purpose |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/login` | Authentication & Session | Email + Argon2id password (optional `Origin` check; rate-limited) | User-resolved via `ordura.auth_email` RLS | All active ORDURA users | Authenticate user, persist hashed session, set host-only `HttpOnly` refresh & CSRF cookies, return short-lived access JWT |
| `POST` | `/api/v1/auth/refresh` | Authentication & Session | `ordura_refresh_token` HttpOnly cookie + strict `Origin` + Double-Submit CSRF (`ordura_csrf_token` + `X-CSRF-Token`) | Pre-tenant-context atomic rotation (`tenant_id` or `NULL` for Super Admin) | Active session owners (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN`) | Atomically rotate refresh cookie with token reuse detection and mint a fresh short-lived access JWT |
| `POST` | `/api/v1/auth/logout` | Authentication & Session | Strict `Origin` + Double-Submit CSRF when refresh cookie present (idempotent when absent) | Session-family scoped revocation | Active or already-revoked session owners | Revoke current refresh session family and clear both auth cookies |
| `POST` | `/api/v1/auth/password` | Authentication & Session | Bearer JWT and current_password | Self or scoped target_email | Self, restaurant admin for own cashiers and supervisors, platform admin for restaurant admins | Set new_password and invalidate prior tokens |
| `POST` | `/api/v1/auth/password/reset-requests` | Authentication & Session | None (optional `Origin` check; rate-limited per account and IP) | User-resolved via `ordura.auth_email` RLS | Anyone signed out | Record a request for a new password in `security_audit_logs`; same `202` whether or not the account exists |
| `GET` | `/api/v1/auth/password/reset-requests` | Authentication & Session | Bearer Access JWT | Caller's own tenant, or all tenants for Super Admin | `RESTAURANT_ADMIN` (own cashiers and supervisors), `PLATFORM_SUPER_ADMIN` (restaurant admins) | List open requests of the last 7 days (`PasswordResetRequestDTO`); one closes when the password changes or the person signs in |
| `GET` | `/api/v1/auth/me` | Authentication & Session | Bearer Access JWT | Tenant-scoped RLS for restaurant roles (`tenant_name` resolved); Platform-scoped (`tenant_id=null`, `tenant_name=null`) for Super Admin | All active ORDURA users | Return authenticated user profile (`CurrentUserResponse`), `tenant_name`, and assigned branch IDs |
| `POST` | `/api/v1/ingest/{source_code}` | Partner Webhook Ingestion | `ORDURA-DEV-AUTH-v1` (non-prod only) | Server-bound `(tenant_id, integration_id)` under tenant RLS | Configured mock partner sender | Unified durable webhook intake (`ORDER_UPSERT` & `STATUS_CHANGE`) |
| `GET` | `/api/v1/ingest/events/{raw_event_id}` | Partner Webhook Ingestion | `ORDURA-DEV-AUTH-v1` (non-prod only) | Owning `(tenant_id, integration_id)` under tenant RLS | Owning partner sender | Scoped raw event receipt & derived state lookup (`ReceiptResponse`) |
| `GET` | `/api/v1/branches` | Restaurant Dashboard Read | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | List authorized tenant branches (`BranchSummaryDTO`) |
| `GET` | `/api/v1/integrations/active` | Restaurant Dashboard Read | Bearer Access JWT | Tenant-scoped RLS (no `tenant_id` override) | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | List current tenant's active delivery partner integrations (`ActiveIntegrationSummaryDTO`, zero secrets) |
| `GET` | `/api/v1/orders` | Restaurant Dashboard Read | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | Paginated, filtered, deterministically sorted tenant orders. Optional include_training=true adds completed SIM records only for the seven mapped Sanaa training admins (`OrderSummaryDTO`) |
| `GET` | `/api/v1/orders/summary` | Restaurant Dashboard Read | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `CASHIER` (`403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | Full-dataset SQL order KPIs, status/partner breakdown of the selected `days` period (sums to `period_orders_count`), and `Asia/Aden` trend series (`OrderSummaryStatsDTO`). Optional `include_training=true` includes read-only training overlay for eligible mapped `RESTAURANT_ADMIN` scopes The overlay includes the orders of today placed so far, with their current status. |
| `GET` | `/api/v1/orders/{order_id}` | Restaurant Dashboard Read | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | Full order detail + line items. SIM UUIDs resolve only within the owning training admin scope (`OrderDetailDTO`, `OrderItemDTO`) |
| `GET` | `/api/v1/orders/{order_id}/history` | Restaurant Dashboard Read | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | Chronological append-only order status history or read-only simulated events for authorized SIM UUIDs (`OrderStatusHistoryEntryDTO`) |
| `GET` | `/api/v1/catalog/items` | Canonical Catalog Management | Bearer Access JWT | Tenant-scoped RLS (no `tenant_id` override) | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (read-only; `403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | List paginated tenant canonical menu items (`PaginatedResponse[MenuItemDTO]`) with `is_active`, `category`, and escaped `search` filters |
| `GET` | `/api/v1/catalog/items/{menu_item_id}` | Canonical Catalog Management | Bearer Access JWT | Tenant-scoped RLS (no `tenant_id` override) | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (read-only; `403 Forbidden` for `PLATFORM_SUPER_ADMIN`) | Retrieve a single tenant canonical menu item (`MenuItemDTO`) |
| `POST` | `/api/v1/catalog/items` | Canonical Catalog Management | Bearer Access JWT (`require_restaurant_admin_user`) | Tenant-scoped RLS (`tenant_id` derived server-side) | `RESTAURANT_ADMIN` only (`403 Forbidden` for `BRANCH_SUPERVISOR` and `PLATFORM_SUPER_ADMIN`) | Create a tenant canonical menu item (`201 Created`, `MenuItemDTO`; `409 Conflict` on duplicate `internal_sku`) |
| `PATCH` | `/api/v1/catalog/items/{menu_item_id}` | Canonical Catalog Management | Bearer Access JWT (`require_restaurant_admin_user`) | Tenant-scoped RLS (no `tenant_id` mutation) | `RESTAURANT_ADMIN` only (`403 Forbidden` for `BRANCH_SUPERVISOR` and `PLATFORM_SUPER_ADMIN`) | Partially update or activate/deactivate a tenant canonical menu item (`200 OK`, `MenuItemDTO`; `409 Conflict` on duplicate `internal_sku`, `422` on empty body or forbidden field) |
| `GET` | `/api/v1/catalog/stores` | Canonical Catalog Management | Bearer Access JWT | Tenant-scoped + branch-scoped RLS (no `tenant_id` override) | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (assigned branches only; `403` for `PLATFORM_SUPER_ADMIN` or unauthorized `branch_id`) | Discover trusted delivery partner store mappings (`list[TrustedStoreDTO]`, zero secrets) |
| `GET` | `/api/v1/catalog/mappings` | Canonical Catalog Management | Bearer Access JWT | Tenant-scoped + branch-scoped RLS (via `branch_partner_mappings`) | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (assigned branches only; `403` for `PLATFORM_SUPER_ADMIN` or unauthorized `branch_id`) | List paginated partner menu item mappings (`PaginatedResponse[PartnerMappingDTO]`), including mappings of inactive stores/branches for review & deactivation |
| `POST` | `/api/v1/catalog/mappings` | Canonical Catalog Management | Bearer Access JWT (`require_restaurant_admin_user`) | Tenant-scoped RLS (`tenant_id` derived server-side) | `RESTAURANT_ADMIN` only (`403 Forbidden` for `BRANCH_SUPERVISOR` and `PLATFORM_SUPER_ADMIN`) | Create an Option A partner item mapping (`201 Created`, `PartnerMappingDTO`; requires active store & parent branch; `409 Conflict` on duplicate scope key or inactive store/branch) |
| `PATCH` | `/api/v1/catalog/mappings/{mapping_id}` | Canonical Catalog Management | Bearer Access JWT (`require_restaurant_admin_user`) | Tenant-scoped RLS (updates strictly `menu_item_id` and/or `is_active`) | `RESTAURANT_ADMIN` only (`403 Forbidden` for `BRANCH_SUPERVISOR` and `PLATFORM_SUPER_ADMIN`) | Update `menu_item_id` and/or `is_active` in place under Option A (`200 OK`, `PartnerMappingDTO`; deactivation-only always allowed; reactivation or reassignment requires active store & parent branch) |
| `GET` | `/api/v1/permissions` | Dynamic Permissions (`ADR-008`) | Bearer Access JWT (`permissions.manage`) | Tenant-scoped RLS | Users holding `permissions.manage` (`403` for `PLATFORM_SUPER_ADMIN`) | List the 11 canonical dynamic permission definitions (`PermissionDefinitionDTO`) |
| `GET` | `/api/v1/permissions/me` | Dynamic Permissions (`ADR-008`) | Bearer Access JWT | Tenant-scoped + optional `branch_id` scope | All active tenant users (`403` for `PLATFORM_SUPER_ADMIN`) | Resolve caller's effective dynamic permissions and explicit overrides |
| `GET` | `/api/v1/permissions/users/{user_id}` | Dynamic Permissions (`ADR-008`) | Bearer Access JWT (`permissions.manage`) | Tenant-scoped RLS | Users holding `permissions.manage` (`403` for `PLATFORM_SUPER_ADMIN`) | Inspect a tenant user's explicit permission overrides and effective set |
| `PUT` | `/api/v1/permissions/users/{user_id}` | Dynamic Permissions (`ADR-008`) | Bearer Access JWT (`permissions.manage`) | Tenant-scoped + branch-validated RLS | Users holding `permissions.manage` (`403` for `PLATFORM_SUPER_ADMIN`) | Grant or deny a dynamic permission (tenant-wide or branch-scoped) with `security_audit_logs` |
| `DELETE` | `/api/v1/permissions/users/{user_id}/{permission_id}` | Dynamic Permissions (`ADR-008`) | Bearer Access JWT (`permissions.manage`) | Tenant-scoped RLS | Users holding `permissions.manage` (`403` for `PLATFORM_SUPER_ADMIN`) | Remove an explicit dynamic permission override with `security_audit_logs` |
| `GET` | `/api/v1/order-ops/queue` | Order Operations (`ADR-008`) | Bearer Access JWT (`orders.read`) | Tenant-scoped + branch-scoped RLS | Users holding `orders.read` on branch (`403` for `PLATFORM_SUPER_ADMIN`) | Paginated Cashier operational queue with SLA acceptance delay alerts (zero auto-reject). `stage=active` returns only orders that still need work, earliest deadline first; orders the partner cancelled before acceptance count as finished; `stage=finished` returns handed over, rejected and cancelled orders, newest first. `cancelled_by_partner` marks an order that the delivery app cancelled; such an order is never reported as overdue |
| `GET` | `/api/v1/order-ops/{order_id}` | Order Operations (`ADR-008`) | Bearer Access JWT (`orders.read`) | Tenant-scoped + branch-scoped RLS | Users holding `orders.read` on order branch (`403` for `PLATFORM_SUPER_ADMIN`) | Operational state, SLA alert, and append-only transition timeline |
| `POST` | `/api/v1/order-ops/{order_id}/transitions` | Order Operations (`ADR-008`) | Bearer Access JWT (`orders.accept` / `orders.reject` / `orders.update_status`) | Tenant-scoped + branch-scoped RLS | Authorized restaurant staff on order branch (`403` for `PLATFORM_SUPER_ADMIN`) | Apply validated operational transition with optimistic `version` locking and `idempotency_key`. A retry with the same key replays the first result, also when both requests overlap; the same key with another target status returns `409` |
| `GET` | `/api/v1/insights/items` | Item insights | Bearer Access JWT (`orders.read`) | Current tenant and authorized active `branch_id` | Restaurant admin or assigned supervisor | Last 180 local dates, mapped active items handed to courier excluding cancellations. Optional include_training=true adds in-window training sales for the mapped admin and exact branch, grouped by SKU. Returns per-item forecast, classification and promotional guidance. `orders_forecast.backtest` lists each past day the model predicted before seeing it, and `orders_forecast.effects` the learned calendar effects (empty when a simple method wins). Requests wait up to 25 s for their turn before `503`. |
| `GET` | `/api/v1/settlements/agreements` | Settlements | Bearer Access JWT | Tenant RLS | Restaurant admin with settlements.create | List agreements and exclusive close times |
| `GET` | `/api/v1/settlements/history` | Settlements | Bearer Access JWT | Tenant RLS | Restaurant admin with settlements.create | Past payout cycles of the simulated operation under the current agreements (`data_mode=training`); never part of the real statements |
| `PUT` | `/api/v1/settlements/agreements` | Settlements | Bearer Access JWT | Tenant RLS | Restaurant admin with settlements.create | Set integration_id, rate (%), day (0 for 15th and month-end, 1–31 monthly clamped), enabled, version (0 to create). Only open windows change. Activation starts now. Disabling leaves unclaimed orders for manual settlement. |
| `GET` | `/api/v1/admin/overview` | Platform administration | Bearer Access JWT | Platform context under existing RLS | `PLATFORM_SUPER_ADMIN` only | Restaurants with branches, connected delivery apps and active user counts by role. No orders, sales, settlements, people or credentials |
| `GET` | `/api/v1/admin/audit-events` | Platform administration | Bearer Access JWT | Platform context under existing RLS | `PLATFORM_SUPER_ADMIN` only | Latest security events (`limit` 1–200) with action, status, time and restaurant name. No address, device, actor or stored details |
| `GET` | `/api/v1/settlements/eligible-orders` | Settlements (`S4`) | Bearer Access JWT (`settlements.read` or `settlements.create`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Preview eligible `HANDED_TO_COURIER` un-settled orders and exact `Decimal` gross total for period |
| `GET` | `/api/v1/settlements` | Settlements (`S4`) | Bearer Access JWT (`settlements.read`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Paginated periodic partner settlements (`MONTHLY`, `BIWEEKLY_15D`, `CUSTOM`) |
| `POST` | `/api/v1/settlements` | Settlements (`S4`) | Bearer Access JWT (`settlements.create`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Create `DRAFT` settlement claiming eligible orders atomically with `idempotency_key` |
| `GET` | `/api/v1/settlements/{settlement_id}` | Settlements (`S4`) | Bearer Access JWT (`settlements.read`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Full settlement header, claimed orders, payments, and append-only audit timeline |
| `POST` | `/api/v1/settlements/{settlement_id}/approve` | Settlements (`S4`) | Bearer Access JWT (`settlements.approve`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Approve a `DRAFT` settlement with optimistic `version` locking and `idempotency_key` |
| `POST` | `/api/v1/settlements/{settlement_id}/payments` | Settlements (`S4`) | Bearer Access JWT (`settlements.record_payment`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Record partial or full payment with overpayment rejection and `idempotency_key` |
| `POST` | `/api/v1/settlements/{settlement_id}/cancel` | Settlements (`S4`) | Bearer Access JWT (`settlements.approve` or `settlements.create`) | Tenant-scoped + branch-scoped RLS | Authorized branch users (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Cancel unpaid `DRAFT`/`APPROVED` settlement with mandatory reason and release claimed orders |
| `GET` | `/api/v1/catalog/categories` | Catalog S5 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users (`403` for `PLATFORM_SUPER_ADMIN`) | List tenant structured menu categories |
| `POST` | `/api/v1/catalog/categories` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized catalog managers | Create structured menu category |
| `PATCH` | `/api/v1/catalog/categories/{category_id}` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized catalog managers | Update or deactivate menu category |
| `GET` | `/api/v1/catalog/pricing` | Catalog S5 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users | List menu items with base price (`YER` default), availability, and partner overrides |
| `GET` | `/api/v1/catalog/items/{menu_item_id}/pricing` | Catalog S5 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users | Get item base price, availability, mapping status, and partner overrides |
| `PATCH` | `/api/v1/catalog/items/{menu_item_id}/pricing` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized pricing managers | Update base price, ISO currency, description, or category_id with audit event |
| `PUT` | `/api/v1/catalog/items/{menu_item_id}/partner-prices/{integration_id}` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized pricing managers | Upsert optional locked partner override price (`LOCAL_SAVED` / `UNMAPPED`) |
| `PATCH` | `/api/v1/catalog/items/{menu_item_id}/availability` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_inventory`) | Tenant-scoped RLS | Authorized Cashier/staff | Toggle operational out-of-stock status (`is_available` decoupled from `is_active`) |
| `POST` | `/api/v1/catalog/items/{menu_item_id}/apply-price/preview` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized pricing managers | Dry-run preview of Apply to All showing locked overrides and unmapped partners |
| `POST` | `/api/v1/catalog/items/{menu_item_id}/apply-price` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized pricing managers | Execute Apply to All respecting `force_override=false` default and skipping unmapped partners |
| `GET` | `/api/v1/catalog/audit-events` | Catalog S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices` or `permissions.manage`) | Tenant-scoped RLS | Authorized managers | List append-only catalog/price/availability/promotion audit trail |
| `GET` | `/api/v1/promotions` | Promotions S5 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users | List targeted promotions (zero discount-bearer assumption) |
| `POST` | `/api/v1/promotions` | Promotions S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_promotions`) | Tenant-scoped RLS | Authorized promotion managers | Create targeted promotion scoped to items, integrations, and UTC window |
| `PATCH` | `/api/v1/promotions/{promotion_id}` | Promotions S5 (`ADR-007`) | Bearer Access JWT (`catalog.manage_promotions`) | Tenant-scoped RLS | Authorized promotion managers | Update or toggle targeted promotion with audit trail |
| `GET` | `/api/v1/users` | Users & Roles (`v1.1 §5.3`) | Bearer Access JWT (`users.manage`) | Tenant-scoped RLS | Authorized managers | List tenant users including `CASHIER` role and assigned branches |
| `POST` | `/api/v1/users` | Users & Roles (`v1.1 §5.3`) | Bearer Access JWT (`users.manage`) | Tenant-scoped RLS | Authorized managers | Create tenant user (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `CASHIER`) with Argon2id hash |
| `PATCH` | `/api/v1/users/{user_id}` | Users & Roles (`v1.1 §5.3`) | Bearer Access JWT (`users.manage`) | Tenant-scoped RLS | Authorized managers | Update user profile, role, or active state with anti-lockout |
| `PUT` | `/api/v1/users/{user_id}/branches` | Users & Roles (`v1.1 §5.3`) | Bearer Access JWT (`users.manage`) | Tenant-scoped RLS | Authorized managers | Replace user branch assignments within tenant |
| `GET` | `/api/v1/catalog/sync/events` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users (`403` for `PLATFORM_SUPER_ADMIN`) | List outbound catalog/price/promo sync outbox events with status and sanitized errors |
| `GET` | `/api/v1/catalog/sync/states` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users | List authoritative per-partner sync state, confirmed version, last success, and last error |
| `GET` | `/api/v1/catalog/sync/circuit-breakers` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users | Inspect durable Circuit Breaker state (`CLOSED`, `OPEN`, `HALF_OPEN`) per partner |
| `POST` | `/api/v1/catalog/sync/events/{event_id}/retry` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices` / `inventory` / `promotions`) | Tenant-scoped RLS | Authorized catalog managers | Manually requeue a `FAILED` or `RETRYING` outbox event with audit entry |
| `POST` | `/api/v1/catalog/sync/resync-item/{menu_item_id}` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized pricing managers | Increment version and enqueue manual item resync for target partners |
| `POST` | `/api/v1/catalog/sync/reconcile` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT (`catalog.manage_prices`) | Tenant-scoped RLS | Authorized pricing managers | Compare local ORDURA versions against partner `/sync/reconcile` and persist drift report |
| `GET` | `/api/v1/catalog/sync/reconcile/runs` | Outbound Sync S6 (`ADR-007`) | Bearer Access JWT | Tenant-scoped RLS | Active tenant users | List recent partner reconciliation run audit records |
| `GET` | `/api/v1/catalog/mapping-health` | Catalog Mapping Health (`IE-CAT-001` / `OAD-07` Resolved) | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Per-branch, per-partner targeted active item mapping coverage and unmapped active items list |
| `GET` | `/api/v1/catalog/unlinked-order-items` | Dishes received in orders of the last 90 days without an active link | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `CASHIER` and `PLATFORM_SUPER_ADMIN`) |
| `GET` | `/api/v1/insights/partner-scorecard` | Partner Scorecard & Aging (`IE-PAR-001..003`) | Bearer Access JWT (`settlements.read`) | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, authorized `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Decimal partner commercial comparison (sales ex-delivery, estimated net, cancellation rate, AOV, drivers) and real unsettled balance aging |
| `GET` | `/api/v1/insights/sales-goal` | Monthly Sales Goal | Bearer Access JWT (`orders.read`) | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, authorized `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Latest monthly sales goal of a branch in rials, or null |
| `PUT` | `/api/v1/insights/sales-goal` | Monthly Sales Goal | Bearer Access JWT (`orders.read`) | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN` | Set the goal, or remove it with null; each change is an event in `security_audit_logs` |
| `GET` | `/api/v1/insights/dayparts` | Daypart Forecast & Channels (`IE-DF-003/004`) | Bearer Access JWT (`orders.read`) | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, authorized `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | `Asia/Aden` 5-daypart `SeasonalNaive(7)` demand forecast (`MAE`/`WAPE`, `INACTIVE_WINDOW`/`INSUFFICIENT_DATA`, top items) and same-branch same-window partner channel demand comparison |
| `GET` | `/api/v1/unit-economics/overview` | Unit Economics M2a (`IE-UE-001..003,005`) | Bearer Access JWT | Tenant-scoped + optional branch-scoped RLS | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Estimated item-partner net contributions (Decimal, excl. delivery_fee), commission terms, cost/margin configs, and read-only Price Override alerts |
| `PUT` | `/api/v1/unit-economics/items/{menu_item_id}` | Unit Economics M2a (`IE-UE-002`) | Bearer Access JWT | Tenant-scoped RLS | `RESTAURANT_ADMIN` only (`403` for `BRANCH_SUPERVISOR`, `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Set or update item-level estimated unit cost (YER) or margin override percentage with security audit entry |
| `PUT` | `/api/v1/unit-economics/categories/{category_id}` | Unit Economics M2a (`IE-UE-002`) | Bearer Access JWT | Tenant-scoped RLS | `RESTAURANT_ADMIN` only (`403` for `BRANCH_SUPERVISOR`, `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Set or update default estimated margin percentage for a structured menu category with security audit entry |
| `POST` | `/api/v1/unit-economics/commission-terms` | Unit Economics M2a (`IE-UE-001`) | Bearer Access JWT | Tenant-scoped RLS | `RESTAURANT_ADMIN` only (`403` for `BRANCH_SUPERVISOR`, `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Add effective-dated partner commission rate and calculation basis, auto-closing prior open term when non-overlapping |
| `GET` | `/api/v1/actions/feed` | Action Feed M2b (`IE-REC-001..003`, `IE-BRIEF-001/002`, `IE-AN-001/002`, `IE-CAT-002`) | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, assigned `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Unified cooldown-gated Action Feed (anomalies, disruptions, silent OOS advisory, margins, mapping gaps, peak readiness) plus deterministic 4-line Arabic Owner Daily Brief (zero LLM, zero PII) |
| `POST` | `/api/v1/actions/{decision_id}/act` | Action Feed M2b (`IE-REC-003`, `IE-FDB-001/002`) | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, assigned `BRANCH_SUPERVISOR` (limited actions; `403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Apply human decision transition (mandatory dismiss_reason + 14..30d cooldown on DISMISSED, future snoozed_until on SNOOZED) with append-only decision_audit_events and security audit log |
| `POST` | `/api/v1/promotions/guardrail-preview` | Promotions Intelligence M3 (`IE-UE-004`, `IE-PRO-003/004`) | Bearer Access JWT | Tenant-scoped + optional branch-scoped RLS | `RESTAURANT_ADMIN`, assigned `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Compute read-only Decimal margin guardrail (`MARGIN_SAFE`, `BLOCKED_NEGATIVE_MARGIN`, `REVIEW_REQUIRED_MISSING_DATA`) under conservative merchant-bearer assumption plus partner capability matrix check (zero DB write) |
| `POST` | `/api/v1/promotions/{promotion_id}/freeze-baseline` | Promotions Intelligence M3 (`IE-PRO-005`) | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN` only (`403` for `BRANCH_SUPERVISOR`, `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Capture immutable Frozen Pre-Promo Baseline (`SeasonalNaive(7)`) once per promotion (idempotent, append-only) strictly using pre-campaign history |
| `GET` | `/api/v1/promotions/{promotion_id}/impact` | Promotions Intelligence M3 (`IE-PRO-005`) | Bearer Access JWT | Tenant-scoped + branch-scoped RLS | `RESTAURANT_ADMIN`, assigned `BRANCH_SUPERVISOR` (`403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`) | Evaluate estimated (non-causal, no A/B) promotion uplift comparing actual `HANDED_TO_COURIER` orders against the immutable frozen baseline and prior weeks reference |
<!-- API_INVENTORY:FUNCTIONAL:END -->

### 2.4 Documentation & OpenAPI Utility Routes (FastAPI Built-Ins — Excluded from Business Counts)

<!-- API_INVENTORY:DOCS_UTILITY:START -->
| Method | Path | Category | Auth Requirement | Tenant Scope | Purpose |
| :---: | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/openapi.json` | OpenAPI Utility | None (Public / Dev Tooling) | Non-tenant-scoped | Machine-readable OpenAPI `3.1` schema |
| `GET` | `/docs` | Documentation Utility | None (Public / Dev Tooling) | Non-tenant-scoped | Interactive Swagger UI |
| `GET` | `/docs/oauth2-redirect` | Documentation Utility | None (Public / Dev Tooling) | Non-tenant-scoped | Swagger UI OAuth2 redirect helper |
| `GET` | `/redoc` | Documentation Utility | None (Public / Dev Tooling) | Non-tenant-scoped | ReDoc API reference UI |
<!-- API_INVENTORY:DOCS_UTILITY:END -->

> **Explicit Route Restrictions:**
> - **NO** `/api/v1/ingest/{source_code}/orders` or `/api/v1/ingest/{source_code}/status` sub-routes exist (`UD-P2-03 Option A`).
> - **NO** write/mutation routes exist on `/api/v1/orders`, `/api/v1/branches`, or `/api/v1/integrations` (`STAFF` order mutations are permanently out of scope per `ADR-001`; integration management is outside this contract).
> - **NO** `DELETE` route exists on `/api/v1/catalog/items` or `/api/v1/catalog/mappings` (items and mappings are deactivated exclusively via `PATCH ... {"is_active": false}`, preserving `ON DELETE RESTRICT` integrity, Option A uniqueness, and Migration 005 column-level least privilege).
> - **NO** `/api/v1/catalog/unmapped-items` route exists (`OAD-07 A1` — formally deferred outside `P3-BP-1..3`).
> - **NO** client-supplied `tenant_id` query parameter or JSON body override exists on `/api/v1/auth/me`, Restaurant Dashboard Read endpoints (`UD-P2-04 Option A`), or `/api/v1/catalog/*` (`OAD-02`).

### 2.5 Inventory Drift Verification

To verify this inventory offline against the live FastAPI route registry (zero database connections):

```powershell
python scripts/check_api_inventory.py
python scripts/check_api_inventory.py --print-registered
```

Automated regression drift checks run in `tests/test_pre_phase3_slice4_api_and_docs_readiness.py` and fail immediately if any route is added, removed, hidden, duplicated, or misclassified between operational probes, functional APIs, and documentation utility routes.

---

## 3. Section A — Authentication & Session Endpoints (`Slice 2` & `Slice 4`)

### 3.1 `POST /api/v1/auth/login`

Authenticates an active user using non-blocking Argon2id verification (`asyncio.to_thread`) with dummy-hash timing equalization and generic non-enumerating `401 Unauthorized` across unknown email, wrong password, and inactive accounts.

- **Rate Limiting & Origin:** Enforces process-local bounded rate limits (`429 Too Many Requests` + `Retry-After`) and validates the `Origin` header against `CORS_ORIGINS` when present (`403 Forbidden` if disallowed).
- **Cookie Transport (`Decision Freeze §3`):**
  - Sets host-only `HttpOnly` refresh cookie (`ordura_refresh_token`, `Path=/api/v1/auth`, `SameSite=Lax`, `Secure=true` in production).
  - Sets host-only JS-readable Double-Submit CSRF cookie (`ordura_csrf_token`, `Path=/`, `HttpOnly=False`, `SameSite=Lax`).
- **`200 OK` Response (`TokenResponse`):** Returns `access_token`, `token_type`, `expires_in`, `user_id`, `email`, `full_name`, `role`, `tenant_id`. **NEVER** returns `refresh_token` or `csrf_token` in JSON.

### 3.2 `POST /api/v1/auth/refresh`

Atomically rotates the `HttpOnly` refresh cookie and issues a fresh short-lived access JWT without accepting or returning refresh tokens in JSON (`requestBody` absent in OpenAPI).

- **Security Controls:** Requires allowed `Origin` (`403`), matching `ordura_csrf_token` cookie and `X-CSRF-Token` header (`403`), and valid `ordura_refresh_token` cookie (`403` if absent; `401` if malformed/invalid/expired/reused/revoked — zero `500` on malformed UUIDs).
- **Atomic Rotation & Reuse Detection:** Consumes the current refresh token once, revokes the entire session family durably before returning generic `401` on reuse detection, and preserves `PLATFORM_SUPER_ADMIN` (`tenant_id = null`) pre-tenant-context rotation.
- **Replay Window:** For `AUTH_REFRESH_REPLAY_WINDOW_SECONDS` (default `15`, `0` disables) after a rotation, the same browser (same client IP, User-Agent, and CSRF token) that resends the just-consumed token receives the same successor cookie. This keeps the session alive when a reload aborts the response or several tabs refresh together. Any other reuse revokes the family as above. The window lives in process memory, stores nothing in the database, and closes on logout, revocation, or an account change.

### 3.3 `POST /api/v1/auth/logout`

Revokes the current session family and clears both `ordura_refresh_token` and `ordura_csrf_token` with matching host-only cookie attributes.

- **Security & Idempotency:** Requires allowed `Origin` (`403`). When `ordura_refresh_token` is present, requires matching Double-Submit CSRF (`403`). When the cookie is absent or the family is already revoked, safely clears both cookies and returns `200 OK` (`{"status": "logged_out"}`).

### 3.4 `GET /api/v1/auth/me` (`CurrentUserResponse`)

Returns the authenticated user's profile, authorized restaurant tenant display name (`tenant_name`), and assigned branch IDs.

- **Authentication & RLS:** Requires `Authorization: Bearer <access_jwt>` validated against DB-authoritative `role`, `tenant_id`, and `is_active` under direct `ordura_app`.
- **Tenant Name Resolution (`Slice 4`):**
  - For tenant-scoped users (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`), resolves `tenant_name` from `public.tenants` strictly under active transaction-local single-tenant RLS (`ordura.is_platform_admin = 'false'`, `ordura.current_tenant_id = str(current_user.tenant_id)`). Never accepts a client-supplied `tenant_id`.
  - For `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`), returns explicit `tenant_id: null` and `tenant_name: null` without executing any query against `public.tenants`.

**`200 OK` Response (`CurrentUserResponse` — tenant-scoped user):**
```json
{
  "id": "11111111-1111-4111-8111-111111111111",
  "email": "dev.admin@ordura.example",
  "full_name": "Restaurant Alpha Admin",
  "role": "RESTAURANT_ADMIN",
  "tenant_id": "22222222-2222-4222-8222-222222222222",
  "tenant_name": "Restaurant Alpha",
  "is_active": true,
  "assigned_branch_ids": []
}
```

**`200 OK` Response (`CurrentUserResponse` — `PLATFORM_SUPER_ADMIN`):**
```json
{
  "id": "33333333-3333-4333-8333-333333333333",
  "email": "dev.superadmin@ordura.example",
  "full_name": "ORDURA Platform Super Admin",
  "role": "PLATFORM_SUPER_ADMIN",
  "tenant_id": null,
  "tenant_name": null,
  "is_active": true,
  "assigned_branch_ids": []
}
```
- **Error Responses:** `401 Unauthorized` (missing, invalid, expired, malformed, or drifted JWT), `403 Forbidden` (inactive user account).

---

## 4. Section B — Intake & Scoped Receipt Endpoints (`Slice 3`, `§13.1`)

### 4.1 Dev Mock Sender Authentication (`ORDURA-DEV-AUTH-v1` — `UD-P2-02 Option A`)

Available **strictly** when `ENVIRONMENT in {"development", "testing"}` AND `ALLOW_DEV_MOCK_PARTNER_AUTH=true`. Fails closed (`ConfigurationError` / `RuntimeError`) in `ENVIRONMENT="production"` or any invalid environment.

**Required Headers (duplicate security headers fail closed with `401`):**
- `X-Ordura-Dev-Sender`: server-bound sender identifier mapped out-of-band to `(tenant_id, integration_id, source_code, dev_secret)`.
- `X-Ordura-Timestamp`: integer Unix epoch seconds (must be within `±300` seconds of server UTC clock).
- `X-Ordura-Delivery-Id`: unique delivery attempt identifier (`1..128` chars).
- `X-Ordura-Signature`: lowercase 64-hex `HMAC-SHA256(dev_secret.encode("utf-8"), canonical_signing_bytes)` (dev-only mock protocol; distinct from deferred production webhook signing `OD-07`), where `canonical_signing_bytes` frames each component as `<byte_length_ascii>:<raw_bytes>\n` in exact order: `ORDURA-DEV-AUTH-v1` (ASCII), `sender_id` (UTF-8), uppercase HTTP `method` (`POST`/`GET`, ASCII), exact raw ASGI `request_target` (UTF-8: `raw_path`, plus `?query_string` if non-empty), decimal Unix `timestamp` (ASCII), `delivery_id` (UTF-8), and exact `raw_body` bytes directly (`b""` for `GET`; not pre-hashed).

**Process-Local Rate Limiter (`Pipeline A9`):** Single-process MVP sliding-window limiter per `integration_id` (not distributed across multiple processes).

**`SourceConfig` Readiness Gate (`UD-P2-05 Option A`):** `Pre-Auth` verifies an active `DeliveryPartner`, active `Integration`, and an existing `public.source_configs` row for the source **before** opening `T1`/`T1r`. Absence of `source_configs` returns **`503 Service Unavailable`** (`SOURCE_CONFIG_NOT_READY`) with **`0` rows written**.

---

### 4.2 `POST /api/v1/ingest/{source_code}`

Single unified intake gateway for all partner webhook event types (`ORDER_UPSERT` and `STATUS_CHANGE`).

- **Content-Type:** Must be `application/json` (optional `; charset=utf-8`).
- **Maximum Raw Body Size:** `262,144` bytes (streamed actual bytes; never trusts `Content-Length`).
- **Maximum JSON Nesting Depth:** `64` (depth `> 64` or invalid UTF-8 / malformed JSON is persisted via `T1r` as `400 Bad Request`).
- **Deduplication (`IDM-5`):** Independent lowercase 64-hex `SHA-256` `signature_fingerprint` framed as `<byte_length_ascii>:<raw_bytes>\n` in exact order over (`ORDURA-IDM5-FINGERPRINT-v1` [ASCII], `str(tenant_id)` [ASCII UUID], `str(integration_id)` [ASCII UUID], `str(source_id)` [ASCII UUID], `delivery_id` [UTF-8], exact `raw_body` bytes directly), deliberately excluding request timestamp and HMAC signature. Re-sending an identical delivery (even with a fresh timestamp and valid HMAC) returns the original `raw_event_id` without creating duplicate rows.

**Response Status Codes:**

| HTTP Status | Body Contract | Persistence Guarantee |
| :---: | :--- | :--- |
| **`202 Accepted`** | `{"raw_event_id": "<uuid>", "status": "ACCEPTED"}` | `T1`: `raw_events` (`RECEIVED`) + `processing_jobs` (`PARSE_RAW`, `QUEUED`) committed atomically (or existing `raw_event_id` on `IDM-5` duplicate). |
| **`400 Bad Request`** | `{"raw_event_id": "<uuid>", "status": "REJECTED", "reason_code": "MALFORMED_JSON"}` | `T1r`: `raw_events` (`REJECTED`, `final_reason='MALFORMED_JSON'`, `rejected_jobs_count=1`) + `processing_jobs` (`PARSE_RAW`, `REJECTED`). |
| **`401 Unauthorized`** | `{"status": "UNAUTHORIZED", "reason_code": "INTAKE_AUTH_FAILED"}` | **`0` rows written.** Missing/invalid signature, timestamp skew `> 300s`, source mismatch, missing `raw_path`, disabled integration/partner, or disabled dev auth. |
| **`413 Content Too Large`** | `{"status": "REJECTED", "reason_code": "PAYLOAD_TOO_LARGE"}` | **`0` rows written.** Actual streamed bytes `> 262,144`. |
| **`415 Unsupported Media Type`** | `{"status": "REJECTED", "reason_code": "UNSUPPORTED_MEDIA_TYPE"}` | **`0` rows written.** Non-JSON `Content-Type`. |
| **`429 Too Many Requests`** | `{"status": "RATE_LIMITED", "reason_code": "RATE_LIMIT_EXCEEDED"}` + `Retry-After` header | **`0` rows written.** Process-local rate limit exceeded. |
| **`503 Service Unavailable`** | `{"status": "UNAVAILABLE", "reason_code": "SOURCE_CONFIG_NOT_READY"}` or `{"status": "UNAVAILABLE", "reason_code": "DB_TRANSIENT_ERROR"}` | **`0` rows written.** Missing `source_configs` row in `Pre-Auth` or DB failure with full `ROLLBACK` (`T01`). |

---

### 4.3 `GET /api/v1/ingest/events/{raw_event_id}`

Authenticated, tenant- and integration-scoped receipt lookup (`UD-P2-03 Option A`). Possessing a `raw_event_id` alone grants zero access.

- **Request Body:** Must be empty (any actual streamed bytes return `400 Bad Request` / `GET_BODY_NOT_ALLOWED` before auth or DB access).
- **Authentication:** Requires valid `ORDURA-DEV-AUTH-v1` headers signed over `GET` + exact raw target `/api/v1/ingest/events/{raw_event_id}` + empty body `b""`.
- **RLS & Scope:** Executes under `SET LOCAL ordura.current_tenant_id = str(bound_tenant_id)` AND `raw_events.integration_id = bound_integration_id`.

**`200 OK` Response (`ReceiptResponse` — exact 8 fields):**
```json
{
  "raw_event_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "derived_state": "SETTLED",
  "final_reason": null,
  "succeeded_jobs_count": 1,
  "rejected_jobs_count": 0,
  "cancelled_jobs_count": 0,
  "received_at": "2026-12-07T11:30:01.123456Z",
  "updated_at": "2026-12-07T11:30:02.654321Z"
}
```
- **`400 Bad Request`:** Non-empty GET body (`GET_BODY_NOT_ALLOWED`).
- **`401 Unauthorized`:** Missing or invalid sender authentication.
- **`404 Not Found`:** Event does not exist, belongs to another tenant (`Cross-Tenant`), or belongs to another integration within the same tenant (`Cross-Integration`).
- **`503 Service Unavailable`:** Transient database unavailability.

---

## 5. Section C — Restaurant Dashboard Read Endpoints (`Slice 6` & `Pre-Phase 3 Slice 4`)

### 5.1 Authentication, RBAC & RLS Guard (`UD-P2-04 Option A`, `S6-D5`)

All five Restaurant Dashboard Read endpoints (`GET /api/v1/branches`, `GET /api/v1/integrations/active`, `GET /api/v1/orders`, `GET /api/v1/orders/{order_id}`, `GET /api/v1/orders/{order_id}/history`) require `Authorization: Bearer <access_jwt>` enforced by `require_tenant_dashboard_user`:

1. **Fast-Fail JWT Validation:** Missing, malformed, expired, or non-`access` JWTs fail immediately with **`401 Unauthorized`** before acquiring a database session.
2. **Direct `ordura_app` Verification:** Verifies live `session_user == current_user == 'ordura_app'` (`NOBYPASSRLS`, zero `SET ROLE` / `SET LOCAL ROLE`).
3. **DB-Authoritative Principal Verification:**
   - Queries `public.users` within transaction-local RLS and verifies strict consistency between JWT `tenant_id` and DB `users.tenant_id` (`401 Unauthorized` on mismatch or missing user).
   - Verifies DB `users.is_active == true` (`403 Forbidden` if disabled).
   - Enforces DB `users.role in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}` (stale JWT roles never override DB role).
   - **`PLATFORM_SUPER_ADMIN` ALWAYS receives `403 Forbidden`** on all five endpoints (and `ordura.is_platform_admin` is immediately reset to `'false'`).
4. **Transaction-Local Single-Tenant RLS:** Sets `pg_catalog.set_config('ordura.is_platform_admin', 'false', true)` and `pg_catalog.set_config('ordura.current_tenant_id', str(user.tenant_id), true)` prior to all dashboard queries.
5. **Branch Scope:** Loads DB-authoritative `assigned_branch_ids` from `public.user_branch_assignments` for `BRANCH_SUPERVISOR`.

---

### 5.2 `GET /api/v1/branches` (`S6-D1`)

Returns all branches authorized for the authenticated restaurant user, without pagination.

- **Query Parameters:** None (`is_active` and `tenant_id` parameters are NOT supported in v1).
- **Visibility:**
  - `RESTAURANT_ADMIN`: all branches belonging to their tenant, including inactive branches (`is_active = false`) so historical orders remain attributable.
  - `BRANCH_SUPERVISOR`: assigned branches only (active and inactive); returns `[]` if no branches are assigned.
- **Deterministic Ordering:** `(branches.code ASC, branches.id ASC)`.
- **Response (`200 OK`):** `list[BranchSummaryDTO]` (exact 6 fields):
```json
[
  {
    "id": "11111111-1111-4111-8111-111111111111",
    "code": "ALP-RYD-01",
    "name": "Branch Alpha-Main",
    "city": "Riyadh",
    "district": "Olaya",
    "is_active": true
  },
  {
    "id": "22222222-2222-4222-8222-222222222222",
    "code": "ALP-RYD-02",
    "name": "Branch Alpha-North",
    "city": "Riyadh",
    "district": null,
    "is_active": false
  }
]
```
- **Error Responses:** `401 Unauthorized`, `403 Forbidden` (`PLATFORM_SUPER_ADMIN` or inactive user).

---

### 5.3 `GET /api/v1/integrations/active` (`Pre-Phase 3 Gate — Slice 4`)

Returns the current tenant's active delivery partner integrations using a minimal non-secret allowlist DTO so the dashboard can render partner/source filter options safely.

- **Query Parameters:** None (`tenant_id` and `is_active` override parameters are NOT accepted).
- **Isolation & Filtering:**
  - Executes strictly under direct `ordura_app` transaction-local tenant RLS (`ordura.is_platform_admin = 'false'`, `ordura.current_tenant_id = str(principal.tenant_id)`).
  - Returns only rows belonging to the authenticated tenant where **both** `integrations.is_active = true` and `delivery_partners.is_active = true`.
  - Excludes inactive integrations, inactive partners, and all other tenants' integrations.
  - Returns `[]` cleanly when the tenant has no active integrations.
  - Read-only (`GET` only; no create/update/activate/deactivate/delete operations).
- **Deterministic Ordering:** `(delivery_partners.code ASC, integrations.id ASC)`.
- **Response (`200 OK`):** `list[ActiveIntegrationSummaryDTO]` (exact 5 allowlisted fields; zero secrets, zero credentials, zero `source_configs`, zero `adapter_name`):
```json
[
  {
    "integration_id": "44444444-4444-4444-8444-444444444444",
    "source_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "source_code": "mock_partner_a",
    "source_name": "Synthetic Mock Partner A",
    "is_active": true
  },
  {
    "integration_id": "55555555-5555-4555-8555-555555555555",
    "source_id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    "source_code": "mock_partner_b",
    "source_name": "Synthetic Mock Partner B",
    "is_active": true
  }
]
```
- **Error Responses:** `401 Unauthorized`, `403 Forbidden` (`PLATFORM_SUPER_ADMIN` or inactive user).

---

### 5.4 `GET /api/v1/orders` (`S6-D2`, `S6-D3`, `S6-D4`)

Returns a paginated list of canonical orders (`PaginatedResponse[OrderSummaryDTO]`) scoped strictly to the caller's tenant and authorized branches.

#### Query Parameters

| Parameter | Type | Default | Validation & Semantics |
| :--- | :--- | :---: | :--- |
| `page` | `int` | `1` | `>= 1` (`422` otherwise). |
| `page_size` | `int` | `20` | `1..100` (`422` otherwise). |
| `status` | `list[CanonicalOrderStatus]` (repeated) | `None` | Repeat for multiple statuses (`?status=PREPARING&status=READY`). Validated against the 7 canonical statuses. **CSV (`?status=A,B`) is NOT supported (`422`).** |
| `branch_id` | `UUID` | `None` | Optional branch filter. For `BRANCH_SUPERVISOR`: must be in `assigned_branch_ids`. For `RESTAURANT_ADMIN`: must belong to caller's tenant under RLS. **Unified `403 Forbidden` for unassigned, foreign-tenant, OR non-existent UUIDs** (zero branch-existence oracle). |
| `source_code` | `string` (`1..50`) | `None` | Delivery partner `code` (e.g., `mock_partner_a`). **Mutually exclusive with `source_id` (`422` if both supplied).** Unknown syntactically valid code returns `200 OK` with empty results (`total=0`). |
| `source_id` | `UUID` | `None` | Delivery partner `id`. **Mutually exclusive with `source_code` (`422` if both supplied).** Non-existent valid UUID returns `200 OK` with empty results (`total=0`). |
| `search` | `string` (`<= 128`) | `None` | Trimmed case-insensitive substring match against `orders.external_order_id` (`ILIKE` with proper `\`, `%`, `_` escaping). Blank string ignored. |
| `placed_from` | `datetime` (`TIMESTAMPTZ`) | `None` | Inclusive lower bound (`orders.placed_at >= placed_from`). **Must be timezone-aware (`422` if naive).** |
| `placed_to` | `datetime` (`TIMESTAMPTZ`) | `None` | Inclusive upper bound (`orders.placed_at <= placed_to`). **Must be timezone-aware (`422` if naive).** `placed_from > placed_to` rejected with **`422`**. |
| `has_quality_warning` | `bool` | `None` | Filters on `orders.has_quality_warning`. |
| `status_conflict` | `bool` | `None` | `true` when the stored `orders.status_conflict` is set, or when the restaurant and the delivery app disagree about how the order ended (for example rejected here, delivered there). The same rule feeds the list, the detail and `attention_count`. |
| `sort_by` | `enum` | `"placed_at"` | Sorting by `total_amount` uses restaurant sales (customer total minus delivery, missing fee treated as zero). Summary and detail retain the original customer total. Strict whitelist: **`placed_at` \| `updated_at` \| `total_amount`**. Any other value -> **`422`**. |
| `sort_order` | `enum` | `"desc"` | Strict whitelist: **`desc` \| `asc`**. Any other value -> **`422`**. |

#### Deterministic Tie-Breaker (`§13.2`)
- `sort_order="desc"` -> `ORDER BY orders.<sort_by> DESC, orders.id DESC`
- `sort_order="asc"` -> `ORDER BY orders.<sort_by> ASC, orders.id ASC`

#### `200 OK` Response (`PaginatedResponse[OrderSummaryDTO]` — exact 17 item fields)
```json
{
  "items": [
    {
      "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      "external_order_id": "PA-ORD-1001",
      "source_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      "source_code": "mock_partner_a",
      "source_name": "Synthetic Mock Partner A",
      "branch_id": "11111111-1111-4111-8111-111111111111",
      "branch_code": "ALP-RYD-01",
      "branch_name": "Branch Alpha-Main",
      "status": "PREPARING",
      "placed_at": "2026-12-07T11:29:45Z",
      "status_event_time": "2026-12-07T11:35:00Z",
      "updated_at": "2026-12-07T11:35:02Z",
      "currency": "YER",
      "total_amount": "95.500",
      "delivery_fee": "10.000",
      "items_count": 1,
      "has_quality_warning": false,
      "status_conflict": false
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```
- **Zero-Branch Supervisor:** When a `BRANCH_SUPERVISOR` has no assigned branches and omits `branch_id`, returns `200 OK` with `items: []`, `total: 0`, `total_pages: 0`.
- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `422 Unprocessable Entity`.

---

### 5.5 `GET /api/v1/orders/{order_id}` (`S6-D2`, `S6-D4`)

Returns complete canonical details for a single order including current line items ordered by `(line_no ASC, id ASC)`.

- **Isolation Semantics (`S6-D2`):**
  - Order does not exist OR belongs to another tenant (hidden by PostgreSQL RLS) -> **`404 Not Found`**.
  - Order belongs to caller's tenant, caller is `BRANCH_SUPERVISOR`, and `order.branch_id` is NOT in `assigned_branch_ids` -> **`403 Forbidden`**.

**`200 OK` Response (`OrderDetailDTO` — 30 fields; `OrderItemDTO` — 9 fields):**
```json
{
  "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  "external_order_id": "PA-ORD-1001",
  "source_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  "source_code": "mock_partner_a",
  "source_name": "Synthetic Mock Partner A",
  "branch_id": "11111111-1111-4111-8111-111111111111",
  "branch_code": "ALP-RYD-01",
  "branch_name": "Branch Alpha-Main",
  "status": "PREPARING",
  "placed_at": "2026-12-07T11:29:45Z",
  "status_event_time": "2026-12-07T11:35:00Z",
  "updated_at": "2026-12-07T11:35:02Z",
  "currency": "YER",
  "total_amount": "95.500",
  "items_count": 1,
  "has_quality_warning": false,
  "status_conflict": false,
  "received_at": "2026-12-07T11:30:01Z",
  "source_status_raw": "KITCHEN_PREPARING",
  "status_received_at": "2026-12-07T11:35:01Z",
  "status_origin": "SOURCE",
  "subtotal_amount": "80.000",
  "discount_total": "5.000",
  "delivery_fee": "10.000",
  "tax_total": "10.500",
  "source_version": 2,
  "source_updated_at": null,
  "cancelled_at": null,
  "cancel_reason_raw": null,
  "items": [
    {
      "id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      "line_no": 1,
      "external_item_id": "SKU-BURGER-01",
      "item_name": "Classic Beef Burger",
      "item_description": "Chargrilled patty with aged cheddar",
      "unit_price": "40.000",
      "quantity": 2,
      "line_total": "80.000",
      "options": [
        {
          "name": "Extra Cheddar",
          "price_delta": "5.000",
          "quantity": 1
        }
      ]
    }
  ]
}
```
- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `404 Not Found`, `422 Unprocessable Entity` (invalid UUID path parameter).

---

### 5.6 `GET /api/v1/orders/{order_id}/history` (`S6-D2`, `S6-D4`)

Returns the append-only canonical status history for a single order ordered deterministically by `(event_time ASC, received_at ASC, id ASC)`.

- **Isolation Semantics (`S6-D2`):** Identical to `GET /api/v1/orders/{order_id}` (`404 Not Found` for foreign-tenant/non-existent orders via RLS; `403 Forbidden` for same-tenant unassigned branch for `BRANCH_SUPERVISOR`).

**`200 OK` Response (`list[OrderStatusHistoryEntryDTO]` — exact 12 fields per entry):**
```json
[
  {
    "id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    "status": "NEW",
    "previous_status": null,
    "origin": "SOURCE",
    "source_status_raw": "ORDER_CREATED",
    "mapping_version": 1,
    "event_time": "2026-12-07T11:30:00Z",
    "received_at": "2026-12-07T11:30:01Z",
    "clock_skew_ms": -1000,
    "applied": true,
    "transition_kind": "NORMAL",
    "ignored_reason": null
  },
  {
    "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
    "status": "PREPARING",
    "previous_status": "NEW",
    "origin": "SOURCE",
    "source_status_raw": "KITCHEN_PREPARING",
    "mapping_version": 1,
    "event_time": "2026-12-07T11:35:00Z",
    "received_at": "2026-12-07T11:35:01Z",
    "clock_skew_ms": -1000,
    "applied": true,
    "transition_kind": "SKIPPED_STATES",
    "ignored_reason": null
  },
  {
    "id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
    "status": "NEW",
    "previous_status": "PREPARING",
    "origin": "SOURCE",
    "source_status_raw": "ORDER_CREATED",
    "mapping_version": 1,
    "event_time": "2026-12-07T11:36:00Z",
    "received_at": "2026-12-07T11:36:01Z",
    "clock_skew_ms": -1000,
    "applied": false,
    "transition_kind": null,
    "ignored_reason": "BACKWARD_TRANSITION"
  }
]
```
- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `404 Not Found`, `422 Unprocessable Entity` (invalid UUID path parameter).

---

## 6. Section D — Canonical Catalog Menu Items Endpoints (`Phase 3 Backend Prep — P3-BP-1`)

All four catalog menu-item routes under `/api/v1/catalog/` (`OAD-06`) execute strictly under direct `ordura_app` transaction-local single-tenant RLS (`ordura.is_platform_admin = 'false'`, `ordura.current_tenant_id = str(principal.tenant_id)`), derive `tenant_id` exclusively from the DB-verified authenticated principal, and enforce `OAD-02` RBAC:
- **`RESTAURANT_ADMIN`:** Read & Write (`GET`, `POST`, `PATCH`).
- **`BRANCH_SUPERVISOR`:** Read-only (`GET /items`, `GET /items/{menu_item_id}` allowed; `POST` and `PATCH` rejected with **`403 Forbidden`** via `require_restaurant_admin_user`).
- **`PLATFORM_SUPER_ADMIN`:** Always rejected with **`403 Forbidden`** (RLS cleared).

### 6.1 `GET /api/v1/catalog/items`

Returns paginated tenant-owned canonical menu items (`PaginatedResponse[MenuItemDTO]`) ordered deterministically by `(is_active DESC, canonical_name_ar ASC, id ASC)`.

- **Query Parameters:** `page` (`>= 1`, default `1`), `page_size` (`1..100`, default `20`), `is_active` (`bool`), `category` (exact match, max 100 chars), `search` (escaped `ILIKE` substring match across `internal_sku`, `canonical_name_ar`, `canonical_name_en`, max 128 chars).
- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `422 Unprocessable Entity`.

### 6.2 `GET /api/v1/catalog/items/{menu_item_id}`

Returns a single tenant-owned canonical menu item (`MenuItemDTO` — exact 8 public fields; internal `tenant_id` excluded).

- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `404 Not Found` (non-existent or foreign-tenant item hidden by RLS), `422 Unprocessable Entity`.

### 6.3 `POST /api/v1/catalog/items` (`RESTAURANT_ADMIN` only)

Creates a new tenant-owned canonical menu item (`201 Created`, `MenuItemDTO`) via SQLAlchemy Core `INSERT` strictly on the 6 columns granted to `ordura_app` in Migration 005 (`tenant_id`, `internal_sku`, `canonical_name_ar`, `canonical_name_en`, `category`, `is_active`).

- **Request Body (`MenuItemCreateRequest`, `extra="forbid"`):** `internal_sku` (required, 1..64), `canonical_name_ar` (required, 1..255), `canonical_name_en` (optional, max 255), `category` (optional, max 100), `is_active` (optional strict `bool`, default `true`).
- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `409 Conflict` (`uq_menu_items_tenant_sku`), `422 Unprocessable Entity`.

### 6.4 `PATCH /api/v1/catalog/items/{menu_item_id}` (`RESTAURANT_ADMIN` only)

Partially updates or activates/deactivates a tenant-owned canonical menu item (`200 OK`, `MenuItemDTO`) via SQLAlchemy Core `UPDATE` strictly on the 5 columns granted to `ordura_app` in Migration 005 (`internal_sku`, `canonical_name_ar`, `canonical_name_en`, `category`, `is_active`). NEVER mutates `id`, `tenant_id`, `created_at`, or `updated_at` (`trg_touch_updated_at` updates `updated_at`).

- **Request Body (`MenuItemUpdateRequest`, `extra="forbid"`):** At least one of the 5 updatable fields must be supplied (`{}` rejected with `422`). Explicit `null` is rejected for `internal_sku`, `canonical_name_ar`, and `is_active`, and permitted for nullable `canonical_name_en` and `category` to clear them to `NULL`.
- **Error Responses:** `401 Unauthorized`, `403 Forbidden`, `404 Not Found`, `409 Conflict` (`uq_menu_items_tenant_sku`), `422 Unprocessable Entity`.

### 6.5 `GET /api/v1/catalog/stores` (`P3-BP-2`)

Returns trusted tenant delivery partner stores (`list[TrustedStoreDTO]`) from `branch_partner_mappings` joined with `integrations`, `delivery_partners`, and `branches`, ordered deterministically by `(delivery_partners.code ASC, branches.code ASC, branch_partner_mappings.external_store_id ASC, branch_partner_mappings.id ASC)`.

- **Branch Scope & Anti-Oracle:** `BRANCH_SUPERVISOR` sees assigned branches only; unauthorized, foreign-tenant, or non-existent `branch_id` filters receive a unified **`403 Forbidden`**.
- **Query Parameters:** `integration_id` (`UUID`), `branch_id` (`UUID`), `is_active` (`bool`).
- **Response Safety:** Safe 12-field allowlist DTO; zero `tenant_id`, zero `source_configs`, zero `adapter_name`, zero secrets.

### 6.6 `GET /api/v1/catalog/mappings` (`P3-BP-2`)

Returns paginated store-scoped partner menu item mappings (`PaginatedResponse[PartnerMappingDTO]`) strictly scoped to tenant RLS and assigned branches (`BRANCH_SUPERVISOR`). Existing mappings remain readable for audit and deactivation even if their store or parent branch later became inactive.

- **Query Parameters:** `page`, `page_size`, `integration_id`, `branch_id` (unified `403` anti-oracle), `external_store_id`, `menu_item_id`, `match_method` (`EXTERNAL_ID` | `NORMALIZED_NAME`), `is_active`.

### 6.7 `POST /api/v1/catalog/mappings` (`P3-BP-2`, `RESTAURANT_ADMIN` only, Option A)

Creates a store-scoped partner menu item mapping (`201 Created`, `PartnerMappingDTO`) via SQLAlchemy Core `INSERT` strictly over the 8 columns granted to `ordura_app` in Migration 005.

- **Key Normalization (`OAD-01`):** `EXTERNAL_ID` passes `external_item_id` through `normalize_optional_external_item_id()` (requires `raw_item_name = null`); `NORMALIZED_NAME` requires `external_item_id = null` and computes `normalized_name_key = normalize_catalog_item_name(raw_item_name)`.
- **Parent Eligibility:** Requires BOTH `branch_partner_mappings.is_active = true` AND `branches.is_active = true` (`409 Conflict` otherwise).
- **Option A Uniqueness:** Duplicate scope key on active OR inactive rows returns **`409 Conflict`** directing caller to update/reactivate in place via `PATCH`.

### 6.8 `PATCH /api/v1/catalog/mappings/{mapping_id}` (`P3-BP-2`, `RESTAURANT_ADMIN` only, Option A)

Updates a partner menu item mapping in place (`200 OK`, `PartnerMappingDTO`) via SQLAlchemy Core `UPDATE` strictly over `{menu_item_id, is_active}` (Migration 005). Both fields are optional when omitted and strictly non-nullable when supplied (`extra="forbid"` rejects identity/scope columns with `422`).

- **Parent Eligibility:** Deactivation alone (`{"is_active": false}` without modifying `menu_item_id`) is ALWAYS allowed regardless of store or parent branch activity. Reactivation (`is_active = true`) or changing `menu_item_id` requires BOTH `branch_partner_mappings.is_active = true` AND `branches.is_active = true` (`409 Conflict` otherwise).

---

## 7. Explicit Deferred, Future Work & Out-of-Scope Boundaries

The following capabilities are **NOT implemented** in the current mounted API surface:

- **Phase 3 Backend Prep — Remaining Slice (Planned, NOT implemented in `P3-BP-2`):**
  - `P3-BP-3`: Trusted store propagation (`bpm.external_store_id`) and `APPLY_EVENT` catalog mapping resolution (`Option 1A`, keeping `OrderItemDTO`, `PARSE_RAW`, `content_hash v1`, and append-only `order_content_revision_items` unchanged).
- **Deferred Phase 3 Catalog Items (`OAD-07 A1` & `OAD-04`):**
  - `GET /api/v1/catalog/unmapped-items` (`OAD-07 A1` — deferred outside `P3-BP-1..3`).
  - `P3-BP-4` controlled historical backfill (`OAD-04` — deferred outside `P3-BP-1..3`).
- **Planned (Phase 4 & Phase 5):**
  - Direct indexed Analytics & BI endpoints (`ADR-005`) and reporting export endpoints (Phase 4).
  - Demand forecasting & `Rules-First v1` promotional recommendation endpoints (Phase 5).
- **Deferred / Future Work:**
  - `OD-05` (customer ratings/reviews) and `Partner C` (`Deferred`).
  - `PLATFORM_SUPER_ADMIN` cross-tenant management/query portal APIs (`Future Work`).
  - Manual operator `replay` / `resolve_review` APIs (`TM`) and `Purger` (`Future Work`).
  - Production webhook signing specification (`OD-07`: HMAC + `AES-256-GCM` + `integration_credentials`) and `OD-08` (`Future Work`).
- **Out of Scope (`ADR-001`):**
  - `origin = STAFF` manual order status mutations, order editing APIs, driver dispatch, or partner menu/price mutations.
  - Public HTTP exposure of `order_content_revisions` / `order_content_revision_items`.

---

## 8. Revision History

| Version | Date | Scope |
| :---: | :---: | :--- |
| `2.0.0` | `2026-12-14` | Initial Phase 2 MVP OpenAPI `3.1` contract covering Intake (`Slice 3`) and Restaurant Dashboard Read APIs (`Slice 6`). |
| `2.1.0` | `2026-12-17` | Pre-Phase 3 Gate Slice 4 alignment: unified canonical route inventory derived from FastAPI (`2` operational/health + `11` functional = `13` OpenAPI operations; `4` FastAPI docs utilities separated), added `POST /api/v1/auth/logout` & Slice 2 cookie/CSRF auth contracts, documented `tenant_name` on `GET /api/v1/auth/me`, added `GET /api/v1/integrations/active` (`ActiveIntegrationSummaryDTO`), and wired automated drift verification (`scripts/check_api_inventory.py`). |
| `2.2.0` | `2026-12-17` | Phase 3 Backend Prep `P3-BP-1` alignment: added 4 canonical catalog menu-item endpoints under `/api/v1/catalog/items*` (`GET`, `GET/{id}`, `POST`, `PATCH`; zero `DELETE`) with `OAD-02` RBAC (`require_restaurant_admin_user`) and `GAP-06` app-state settings alignment (`2` operational/health + `15` functional = `17` OpenAPI operations; `4` FastAPI docs utilities separated). |
| `2.3.0` | `2026-12-17` | Phase 3 Backend Prep `P3-BP-2` alignment: added 4 trusted-store and Option A partner-mapping endpoints (`GET /api/v1/catalog/stores`, `GET/POST /api/v1/catalog/mappings`, `PATCH /api/v1/catalog/mappings/{mapping_id}`; zero `DELETE`, `/unmapped-items` excluded per `OAD-07 A1`), bringing the canonical OpenAPI inventory to `2` operational/health + `19` functional = `21` OpenAPI operations (`4` docs utilities separated). |
