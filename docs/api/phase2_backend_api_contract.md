# ORDURA — Phase 2 Backend API Contract

> **Contract Version:** `2.0.0` (Phase 2 MVP — OpenAPI `3.1` Parity)\
> **Authoritative Baselines:** `ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md (v1.7.0-draft)`, `UD-P2-01..07`, `S6-D1..S6-D6`\
> **Base API Prefix:** `/api/v1`\
> **Database Runtime Role:** Direct `ordura_app` (`NON-SUPERUSER`, `NOBYPASSRLS`, transaction-local `PostgreSQL FORCE RLS`, zero `SET ROLE` / `SET LOCAL ROLE`)

---

## 1. Global API Conventions & Security Invariants

1. **Content & Encoding:** All JSON request and response bodies use UTF-8 (`application/json`).
2. **Timestamps (`TIMESTAMPTZ`):**
   - All response timestamps are ISO-8601 timezone-aware `UTC` timestamps.
   - Query filter bounds (`placed_from`, `placed_to`) **MUST** include an explicit timezone offset (e.g., `Z` or `+03:00`); naive timestamps without offset are rejected with **`422 Unprocessable Entity`**.
3. **Monetary Representation (`NUMERIC(14, 3)` — `S6-D4`):**
   - All monetary fields (`total_amount`, `subtotal_amount`, `discount_total`, `delivery_fee`, `tax_total`, `unit_price`, `line_total`) preserve exact `Decimal` precision and serialize in JSON strictly as **fixed 3-decimal strings** (e.g., `"95.500"`, `"0.000"`), or `null` when optional and absent. Binary floating-point values are never emitted.
   - `currency` is always a trimmed 3-letter uppercase ISO-4217 code (`^[A-Z]{3}$`, e.g., `"SAR"`).
4. **Strict Non-Disclosure Exclusions:**
   - The following fields are **NEVER** exposed by any Phase 2 HTTP endpoint:
     - `raw_payload` (raw partner webhook bytes)
     - `source_extras` (excluded from Slice 6 Read APIs per `S6-D4`)
     - `content_hash`, `content_hash_version` (internal deduplication fields)
     - `menu_item_id` (deferred per `B-3` / `OD-01`)
     - `tenant_id`, `integration_id` (internal tenancy/integration routing identifiers on order DTOs)
     - `actor_user_id`, `external_event_id`, `dedup_key`, `dedup_key_type`, `raw_event_id`, `job_id` (internal audit/traceability fields on status history DTOs)
     - Any database DSN, password, `dev_secret`, signing key, or unfiltered security header.
5. **Canonical Order Status Enum (`CANONICAL_ORDER_STATUSES`):**
   - `NEW`, `PENDING_CONFIRMATION`, `PREPARING`, `READY`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`.
   - Terminal statuses: `DELIVERED`, `CANCELLED`.

---

## 2. Mounted Route Inventory (`/api/v1` — OpenAPI 3.1 Parity)

| Method | Path | Auth Mechanism | Allowed Actors / Roles | Purpose |
| :---: | :--- | :--- | :--- | :--- |
| `GET` | `/health` | None | Public / Probes | Root health & DB connectivity check |
| `GET` | `/api/v1/health` | None | Public / Probes | Versioned health & DB connectivity check |
| `POST` | `/api/v1/auth/login` | Email + Argon2id Password | All active ORDURA users | Issue JWT access & refresh pair |
| `POST` | `/api/v1/auth/refresh` | Refresh JWT | Active user | Renew JWT access & refresh pair |
| `GET` | `/api/v1/auth/me` | Bearer Access JWT | All active ORDURA users | Authenticated user profile & assigned branches |
| `POST` | `/api/v1/ingest/{source_code}` | `ORDURA-DEV-AUTH-v1` (non-prod only) | Configured mock partner sender | Unified webhook intake (`ORDER_UPSERT` & `STATUS_CHANGE`) |
| `GET` | `/api/v1/ingest/events/{raw_event_id}` | `ORDURA-DEV-AUTH-v1` (non-prod only) | Owning `(tenant_id, integration_id)` sender | Scoped raw event receipt & derived state lookup |
| `GET` | `/api/v1/branches` | Bearer Access JWT | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `PLATFORM_SUPER_ADMIN`) | List authorized tenant branches |
| `GET` | `/api/v1/orders` | Bearer Access JWT | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `PLATFORM_SUPER_ADMIN`) | Paginated, filtered, sorted tenant orders |
| `GET` | `/api/v1/orders/{order_id}` | Bearer Access JWT | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `PLATFORM_SUPER_ADMIN`) | Full canonical order detail + line items |
| `GET` | `/api/v1/orders/{order_id}/history` | Bearer Access JWT | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`403` for `PLATFORM_SUPER_ADMIN`) | Chronological append-only status history |

> **Explicit Route Restrictions:**
> - **NO** `/api/v1/ingest/{source_code}/orders` or `/api/v1/ingest/{source_code}/status` sub-routes exist (`UD-P2-03 Option A`).
> - **NO** write/mutation routes exist on `/api/v1/orders` or `/api/v1/branches` in Phase 2 (`STAFF` status updates and CRUD are out of scope).
> - **NO** `tenant_id` query parameter override exists on any Restaurant Dashboard Read endpoint (`UD-P2-04 Option A`).

---

## 3. Section A — Intake & Scoped Receipt Endpoints (`Slice 3`, `§13.1`)

### 3.1 Dev Mock Sender Authentication (`ORDURA-DEV-AUTH-v1` — `UD-P2-02 Option A`)

Available **strictly** when `ENVIRONMENT in {"development", "testing"}` AND `ALLOW_DEV_MOCK_PARTNER_AUTH=true`. Fails closed (`ConfigurationError` / `RuntimeError`) in `ENVIRONMENT="production"` or any invalid environment.

**Required Headers (duplicate security headers fail closed with `401`):**
- `X-Ordura-Dev-Sender`: server-bound sender identifier mapped out-of-band to `(tenant_id, integration_id, source_code, dev_secret)`.
- `X-Ordura-Timestamp`: integer Unix epoch seconds (must be within `±300` seconds of server UTC clock).
- `X-Ordura-Delivery-Id`: unique delivery attempt identifier (`1..128` chars).
- `X-Ordura-Signature`: lowercase 64-hex `HMAC-SHA256(dev_secret.encode("utf-8"), canonical_signing_bytes)` (dev-only mock protocol; distinct from deferred production webhook signing `OD-07`), where `canonical_signing_bytes` frames each component as `<byte_length_ascii>:<raw_bytes>\n` in exact order: `ORDURA-DEV-AUTH-v1` (ASCII), `sender_id` (UTF-8), uppercase HTTP `method` (`POST`/`GET`, ASCII), exact raw ASGI `request_target` (UTF-8: `raw_path`, plus `?query_string` if non-empty), decimal Unix `timestamp` (ASCII), `delivery_id` (UTF-8), and exact `raw_body` bytes directly (`b""` for `GET`; not pre-hashed).

**Process-Local Rate Limiter (`Pipeline A9`):** Single-process MVP sliding-window limiter per `integration_id` (not distributed across multiple processes).

**`SourceConfig` Readiness Gate (`UD-P2-05 Option A`):** `Pre-Auth` verifies an active `DeliveryPartner`, active `Integration`, and an existing `public.source_configs` row for the source **before** opening `T1`/`T1r`. Absence of `source_configs` returns **`503 Service Unavailable`** (`SOURCE_CONFIG_NOT_READY`) with **`0` rows written**.

---

### 3.2 `POST /api/v1/ingest/{source_code}`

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

### 3.3 `GET /api/v1/ingest/events/{raw_event_id}`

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

## 4. Section B — Restaurant Dashboard Read Endpoints (`Slice 6`, `§13.2`)

### 4.1 Authentication, RBAC & RLS Guard (`UD-P2-04 Option A`, `S6-D5`)

All four Restaurant Dashboard Read endpoints require `Authorization: Bearer <access_jwt>` enforced by `require_tenant_dashboard_user`:

1. **Fast-Fail JWT Validation:** Missing, malformed, expired, or non-`access` JWTs fail immediately with **`401 Unauthorized`** before acquiring a database session.
2. **Direct `ordura_app` Verification:** Verifies live `session_user == current_user == 'ordura_app'` (`NOBYPASSRLS`, zero `SET ROLE` / `SET LOCAL ROLE`).
3. **DB-Authoritative Principal Verification:**
   - Queries `public.users` within transaction-local RLS and verifies strict consistency between JWT `tenant_id` and DB `users.tenant_id` (`401 Unauthorized` on mismatch or missing user).
   - Verifies DB `users.is_active == true` (`403 Forbidden` if disabled).
   - Enforces DB `users.role in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}` (stale JWT roles never override DB role).
   - **`PLATFORM_SUPER_ADMIN` ALWAYS receives `403 Forbidden`** on all four endpoints (and `ordura.is_platform_admin` is immediately reset to `'false'`).
4. **Transaction-Local Single-Tenant RLS:** Sets `pg_catalog.set_config('ordura.is_platform_admin', 'false', true)` and `pg_catalog.set_config('ordura.current_tenant_id', str(user.tenant_id), true)` prior to all dashboard queries.
5. **Branch Scope:** Loads DB-authoritative `assigned_branch_ids` from `public.user_branch_assignments` for `BRANCH_SUPERVISOR`.

---

### 4.2 `GET /api/v1/branches` (`S6-D1`)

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

### 4.3 `GET /api/v1/orders` (`S6-D2`, `S6-D3`, `S6-D4`)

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
| `status_conflict` | `bool` | `None` | Filters on `orders.status_conflict`. |
| `sort_by` | `enum` | `"placed_at"` | Strict whitelist: **`placed_at` \| `updated_at` \| `total_amount`**. Any other value -> **`422`**. |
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
      "currency": "SAR",
      "total_amount": "95.500",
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

### 4.4 `GET /api/v1/orders/{order_id}` (`S6-D2`, `S6-D4`)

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
  "currency": "SAR",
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

### 4.5 `GET /api/v1/orders/{order_id}/history` (`S6-D2`, `S6-D4`)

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

## 5. Explicit Out-of-Scope Boundaries (Phase 2)

The following capabilities are intentionally excluded from Phase 2 and reserved for subsequent approved phases:
- `STAFF` status mutation endpoints or order editing APIs.
- `PLATFORM_SUPER_ADMIN` cross-tenant order/branch query APIs.
- Public HTTP exposure of `order_content_revisions` / `order_content_revision_items`.
- Manual operator `replay` / `resolve_review` APIs (`TM`).
- Reporting export endpoints (`Excel` / `CSV` / `PDF` — Phase 4) and production partner webhook signing specifications (`OD-07`).
