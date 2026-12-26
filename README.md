# ORDURA — Multi-Tenant Cloud-Based Order Data Integration & Analytics Platform

**ORDURA** is a **Multi-Tenant Cloud-Based Platform** (**منصة سحابية متعددة المستأجرين**) for order data integration and operational analytics designed for restaurant brands operating across multiple external delivery partner platforms. Built as a **Modular Monolith** (`Python 3.13` + `FastAPI` + `SQLAlchemy 2.0 Async` + `Pydantic v2` + `PostgreSQL 18.4`), ORDURA ingests, validates, standardizes, maps, and persists order lifecycle events in a unified, tenant-isolated operational data hub.

> **Architectural Boundary (`ADR-001` Baseline & `v1.1.1` Evolution Governance):** External delivery partner platforms remain the operational **Single Source of Truth** for dispatching, drivers, live GPS tracking, and courier logistics. In the current `REV_006` / `v2.3.0` backend implementation (`ADR-001`), ORDURA does not dispatch drivers, manage fleets, expose `STAFF` order-status mutations, mutate partner menus/prices, or include commercial subscription/billing tiers. Planned operational expansions (external partner simulator contracts in `Step 2`, and future `Step 3+` restaurant lifecycle up to `Handed Over`, outbound partner sync, dynamic RBAC, and initial settlements) are governed by [`docs/planning/ordura_requirements_baseline_v1_1.md`](./docs/planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`), where any backend/schema expansion beyond `ADR-001`..`ADR-006` requires an approved new sequential ADR before modifying `backend/` or `REV_006`.

---

## Problem Statement

Multi-delivery restaurants routinely face operational and analytical blind spots:

- **Data Fragmentation ("Tablet Hell"):** Each delivery partner exposes its own portal, payload schema, status taxonomy, and store workflow.
- **No Unified Operational Visibility:** Restaurant and branch managers lack a single consolidated view of orders and items across all branches and delivery channels.
- **Imprecise Performance Benchmarking:** Comparing kitchen preparation time, courier wait time, and delivery duration across partners is unreliable without normalized lifecycle timestamps.
- **Untracked Anomalies & Retries:** Out-of-order webhooks, duplicate retries, and skipped intermediate statuses corrupt naive state machines and analytical metrics.

---

## System Architecture & Core Components

ORDURA uses a **Modular Monolith** architecture that enforces database-level tenant isolation and durable asynchronous processing without premature microservices or external message brokers (`ADR-006`):

```text
Delivery Partners (Webhooks — Push Model, ADR-002)
        │
        ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                    ORDURA Modular Monolith (FastAPI)                    │
│                                                                         │
│  [1] Intake API (`ordura_app`)     ──► T1/T1r: raw_events + PARSE_RAW   │
│                                                                         │
│  [2] Durable Worker Runtime (`python -m backend.app.workers`)           │
│      ├── Queue & Maintenance (`ordura_worker_queue`) — SKIP LOCKED/CAS  │
│      ├── PARSE_RAW + Adapters (`ordura_worker_parse`) — Pure DTOs       │
│      └── APPLY_EVENT / T2 (`ordura_worker_apply`)                       │
│            └── Catalog Resolution (Option 1A) ──► Order Core            │
│                                                                         │
│  [3] Restaurant & Catalog APIs (`ordura_app`, JWT + RBAC + FORCE RLS)   │
│      └── /api/v1/auth/* · /branches · /integrations/active              │
│          /orders* · /catalog/{items*,stores,mappings*}                  │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
   PostgreSQL 18.4 (Migrations 001–006 / REV_006 · FORCE RLS · 8 Roles)
```

### Main Project Components

1. **Component 1 — Data Integration & Standardization:** Unified webhook intake (`POST /api/v1/ingest/{source_code}`), payload/depth/skew guards, process-local rate limiting, atomic `T1/T1r` persistence, and isolated pure partner adapters (`mock_partner_a`, `mock_partner_b`) behind a fail-closed registry.
2. **Component 2 — Data Engineering & Durable Pipeline:** Transactional PostgreSQL job queue (`processing_jobs` with `FOR UPDATE SKIP LOCKED`), standalone `WorkerRuntime` (`PARSE_RAW` -> `APPLY_EVENT`), lease/heartbeat `CAS` fencing, maintenance loops (`Reaper`, fair multi-page `Releaser`, `Sweeper`), idempotent `content_hash v1`, `Freshness Decision Tree`, `SAVEPOINT Option B`, append-only `order_status_history` (`ADR-004`), and `APPLY_EVENT` catalog resolution (`Option 1A`).
3. **Component 3 — Database Management, Multi-Tenancy & Security:** SQLAlchemy 2.0 Async models, linear frozen Alembic chain **`001 → 006`** (**`REV_006 = b2c3d4e5f606`**, no `Migration 007`), **`24` application tables** (`23` active + `1` quarantined `partner_api_credentials`), **`8` least-privilege PostgreSQL roles** (`5` `LOGIN`: `ordura_migrator`, `ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`; `3` `NOLOGIN` `SECURITY DEFINER`: `ordura_definer_order_core`, `ordura_definer_releaser`, `ordura_definer_auth`), and fail-closed `ENABLE + FORCE RLS` with zero `SET ROLE` / `SET LOCAL ROLE` (`F-14`).
4. **Component 4 — Restaurant Dashboard, Catalog APIs & Analytics (`ADR-005`):** Authenticated restaurant read APIs (`/branches`, `/integrations/active`, `/orders*`), canonical catalog CRUD/mapping APIs (`/catalog/items*`, `/catalog/stores`, `/catalog/mappings*`), the Arabic-First RTL SPA (`React + TypeScript + Vite`), and direct indexed SQL Analytics/BI queries over 180-day historical datasets.
5. **Component 5 — Demand Forecasting & Recommendations:** `SeasonalNaive(7)` baseline, `StatsForecast` / `Scikit-learn` (when empirically justified), and explainable `Rules-First v1` promotional recommendations.

**Architectural Boundaries & Decision Status:** ORDURA adheres to a lean Modular Monolith design without premature distributed brokers or external orchestrators (`ADR-001`, `ADR-006`). For architectural decision classifications (`Deferred`, `Future Work`, `Out of Scope`), see [`docs/decisions/open_decisions.md`](./docs/decisions/open_decisions.md); for phase sequencing, milestones, and dependencies, see [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md).

---

## Project Capabilities Overview

> **Status & Roadmap References:** For the current operational status merged in `main`, PR history, and verification evidence, see [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md). For phases, milestones, and dependencies, see [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md).

| Capability / Area | Architectural & Functional Scope |
| :--- | :--- |
| **Foundation & PoC Isolation** | Bare-metal Python `3.13` + FastAPI core, `/health` & `/api/v1/health`, `tests/db_guard.py`, isolated PoC gate |
| **Database Foundation & Multi-Tenant Security** | Linear frozen Alembic chain (`Migrations 001–006` / `REV_006 = b2c3d4e5f606`), `24` application tables, `8` isolated PostgreSQL roles, `ENABLE + FORCE RLS`, composite foreign keys, and `F-08..F-14` guards |
| **Backend Core & Order Processing** | Pure Partner A/B adapters, unified webhook Intake API, durable PostgreSQL job queue (`processing_jobs`), standalone `WorkerRuntime` CLI (`PARSE_RAW` & `APPLY_EVENT`), Order Core, and restaurant read APIs |
| **Auth Hardening & Canonical Catalog** | `HttpOnly` refresh cookie + Double-Submit CSRF + atomic rotation, `GET /api/v1/auth/me` (`tenant_name`), `GET /api/v1/integrations/active`, canonical catalog normalization (`OAD-01`), `8` `/api/v1/catalog/*` routes (`v2.3.0` / `21` OpenAPI operations), and `APPLY_EVENT` catalog resolution (`Option 1A`) |
| **Testing, Reproducibility & CI** | `.gitattributes` (LF enforcement), unified fail-closed offline runner `scripts/run_offline_tests.py`, `scripts/check_api_inventory.py`, isolated live PostgreSQL runbooks (`ordura_test:15432`), `.github/workflows/offline_ci.yml`, `.github/workflows/frontend_ci.yml` (`npm ci` with default install-time dependency audit, `TypeScript` typecheck, `203` `Vitest` tests, and `Live Mode` production build), and `.github/PULL_REQUEST_TEMPLATE.md` |
| **Frontend, Analytics, Forecasting & Demo Deployment** | Arabic-First RTL SPA (`React + TypeScript + Vite` under `frontend/`), 180-day synthetic historical data & direct indexed Analytics/BI (`ADR-005`), demand forecasting (`SeasonalNaive(7)` / `StatsForecast` / `Scikit-learn`) & `Rules-First v1` recommendations, and Docker + HTTPS cloud demo deployment |

---

## API Contract (`v2.3.0` — OpenAPI `3.1.0`)

The single authoritative route inventory lives in [`docs/api/phase2_backend_api_contract.md`](./docs/api/phase2_backend_api_contract.md) and is verified offline against FastAPI's live route registry:

| Category | Count | Included in OpenAPI `paths` | Routes |
| :--- | :---: | :---: | :--- |
| **Operational Health Operations** | **`2`** | Yes | `GET /health`, `GET /api/v1/health` |
| **Functional Business APIs** | **`19`** | Yes | Auth & Sessions (`4`: `/api/v1/auth/{login,refresh,logout,me}`), Partner Intake (`2`: `/api/v1/ingest/{source_code}`, `/api/v1/ingest/events/{raw_event_id}`), Restaurant Read (`5`: `/api/v1/branches`, `/api/v1/integrations/active`, `/api/v1/orders`, `/api/v1/orders/{order_id}`, `/api/v1/orders/{order_id}/history`), Canonical Catalog (`8`: `/api/v1/catalog/items*`, `/api/v1/catalog/stores`, `/api/v1/catalog/mappings*`) |
| **Total OpenAPI Operations** | **`21`** | Yes | `2` Operational + `19` Functional |
| **FastAPI Documentation Utilities** | **`4`** | No (`include_in_schema=False`) | `GET /openapi.json`, `/docs`, `/docs/oauth2-redirect`, `/redoc` |

Verify zero API contract drift offline (zero database connections):

```powershell
python scripts/check_api_inventory.py
```

Expected output: `operational=2, functional=19, openapi_total=21, docs_utility=4`.

---

## Database Environments (Strict Separation)

ORDURA maintains **strict isolation** between the local development database and the isolated live-test database. **Never mix or unify their DSNs or ports:**

| Environment | Target Database & Port | Purpose | Guard & Setup Runbook |
| :--- | :--- | :--- | :--- |
| **Local Development** | `ordura_dev` on **`127.0.0.1:5432`** (`ENVIRONMENT=development`) | Running FastAPI (`uvicorn`), standalone worker CLI, and synthetic dev fixtures | [`scripts/dev_db_guard.py`](./scripts/dev_db_guard.py) · [`docs/development/ordura_dev_bootstrap_and_seed.md`](./docs/development/ordura_dev_bootstrap_and_seed.md) |
| **Isolated Live Testing** | `ordura_test` on **`127.0.0.1:15432`** (`ENVIRONMENT=testing`) | Isolated `REV_006` live PostgreSQL tests & template restore (`ordura_test_rev006_template`) | [`tests/db_guard.py`](./tests/db_guard.py) (`scope="functional"`) · [`docs/development/ordura_test_isolated_setup.md`](./docs/development/ordura_test_isolated_setup.md) · [`docs/development/phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md) |
| **Independent PoC Gate** | `ordura_poc_test` on **`127.0.0.1:15432`** (`ORDURA_POC_DATABASE_URL`) | Phase 0.5 PoC verification (`tests/poc/test_phase05_poc_gate.py`) | [`tests/db_guard.py`](./tests/db_guard.py) (`scope="poc"`) |

- **Current Schema Version:** `REV_006 = b2c3d4e5f606` (linear chain `001 → 006`; no `Migration 007`).
- **Role-Isolated URLs (`F-08` / `F-14`):** `APP_DATABASE_URL`, `ALEMBIC_DATABASE_URL`, `WORKER_QUEUE_DATABASE_URL`, `WORKER_PARSE_DATABASE_URL`, and `WORKER_APPLY_DATABASE_URL` (documented in [`.env.example`](./.env.example)). Each connects directly as its dedicated non-superuser, `NOBYPASSRLS` role with zero `DATABASE_URL` fallback and zero `SET ROLE` / `SET LOCAL ROLE`.

---

## Running the Application (Local Development)

1. **Install Python dependencies** inside a Python `3.13` virtual environment:
   ```powershell
   pip install -r requirements.txt
   ```
2. **Configure local development `.env`** (for `ordura_dev @ 127.0.0.1:5432` only; never commit `.env` and never put `ordura_test:15432` credentials in `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
3. **Bootstrap and seed `ordura_dev` to `REV_006`:** follow [`docs/development/ordura_dev_bootstrap_and_seed.md`](./docs/development/ordura_dev_bootstrap_and_seed.md).
4. **Start FastAPI HTTP server:**
   ```powershell
   uvicorn backend.app.main:app --reload
   ```
5. **Start standalone durable worker runtime (`ADR-006`):**
   ```powershell
   python -m backend.app.workers
   ```

---

## Verification & Testing

Test classification in [`tests/conftest.py`](./tests/conftest.py) enforces **Fail-Closed Default-Require** across **`307`** base test functions (`200` Offline + `98` Live + `9` PoC):

### 1. Offline Verification Suite (Authoritative Command — Zero PostgreSQL)

Run the **only approved command** for the full offline suite (`200` allowlisted base test functions expanding to `252` parametrized `pytest` cases):

```powershell
python scripts/run_offline_tests.py
```

- Strips all database DSN variables automatically, works without `.env` or PostgreSQL, rejects partial subsetting flags (`-k`, `-m`, positional paths), verifies `app_engine_initialized=False`, and validates all `SHA-256` frozen baselines and documentation guards.
- **Do not substitute generic `pytest` for `scripts/run_offline_tests.py`.**
- `.gitattributes` enforces `LF` line endings across OSes so raw `SHA-256` checks pass cleanly on Windows and Linux.

### 2. Canonical API Inventory Drift Check

```powershell
python scripts/check_api_inventory.py
```

### 3. GitHub Actions Offline & Frontend CI

Every pull request to `main` and push to `main` automatically runs:
- **Backend Offline CI** ([`.github/workflows/offline_ci.yml`](./.github/workflows/offline_ci.yml)): `python scripts/run_offline_tests.py` and `python scripts/check_api_inventory.py` on Python `3.13` with zero database services.
- **Frontend CI** ([`.github/workflows/frontend_ci.yml`](./.github/workflows/frontend_ci.yml)): `npm ci` (including npm's default install-time dependency audit report; no separate `npm audit` workflow step), `TypeScript` strict typecheck (`npm run typecheck`), the **`203`-test `Vitest` suite** (`26` test files), and the **`Live Mode` production build only** (`VITE_DATA_MODE=live`). Isolated `Mock` demo builds (`VITE_DATA_MODE=mock` + `VITE_ALLOW_DEMO_BUILD=true`) and standalone `npm audit` runs are local verification gates (see [`frontend/README.md`](./frontend/README.md)).

### 4. Live PostgreSQL & PoC Suites (Separate — Excluded from Offline CI)

- **Live Functional Tests (`98` base functions, including the `13`-test Phase 3 gate):** Require an isolated PostgreSQL `18.4` instance on `127.0.0.1:15432 / ordura_test` at `REV_006`. Follow [`docs/development/ordura_test_isolated_setup.md`](./docs/development/ordura_test_isolated_setup.md) and [`docs/development/phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md).
- **Independent PoC Suite (`9` base functions):** Runs exclusively against `ordura_poc_test` (`127.0.0.1:15432`) via `ORDURA_POC_DATABASE_URL`.

---

## Frontend Application (`frontend/`)

The [`frontend/`](./frontend/) directory contains the merged **Arabic-First RTL SPA** (`React 19 + TypeScript + Vite`), its **`203`-test `Vitest` suite** (`26` test files), and the static OpenAPI `3.1.0` (`v2.3.0`) schema snapshot:

- [`frontend/README.md`](./frontend/README.md) — Frontend architecture, commands, fail-closed `Mock`/`Live` build guards, and verification boundaries.
- [`frontend/frontend_status_report.md`](./frontend/frontend_status_report.md) — Detailed frontend status report, currently implemented design tokens, and verification gates.
- [`frontend/openapi/ordura_api_v2.3.0.json`](./frontend/openapi/ordura_api_v2.3.0.json) — Static OpenAPI `3.1.0` (`v2.3.0`) schema snapshot for TypeScript client generation.
- [`frontend/teammate_handoff_v1.1.md`](./frontend/teammate_handoff_v1.1.md) — Historical Frontend Foundation Handoff reference (`v1.1`).

> **Step 1 Verification Closure (`CLOSED WITH DOCUMENTED EXCEPTION`):** Live Backend Integration against `ordura_dev:5432` completed and passed for `Auth / CSRF / Refresh / Logout`, `RLS` via API, `Orders`, and `Catalog` through `Vite Proxy` without modifying database data. The sole documented exception on `ordura_dev:5432` is `alembic current` / direct inspection of `alembic_version.version_num` (not executed due to unavailable valid `ordura_migrator` credentials), while the isolated PostgreSQL environment on `15432` (`ordura_step1_verify`) independently passed `alembic current` and `alembic check` at `b2c3d4e5f606 (head)`, direct multi-tenant `RLS`, and isolated Chrome live UI verification. See [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md) and [`docs/planning/ordura_requirements_baseline_v1_1.md`](./docs/planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`).

---

## Repository Structure

```text
Ordura/
├── README.md                    # Repository entry point (this file)
├── AGENTS.md                    # Mandatory AI agent operating manual & guardrails
├── .github/                     # Pull request template, Offline CI, and Frontend CI
├── .env.example                 # Role-isolated environment variable template
├── .gitattributes               # Cross-OS LF line-ending & binary policy
├── alembic.ini                  # Alembic configuration & migration template
├── pytest.ini                   # Pytest async test discovery configuration
├── requirements.txt             # Python 3.13 dependencies
├── alembic/                     # Async Alembic env (F-08 guard) & frozen Migrations 001–006
├── backend/app/
│   ├── adapters/                # Pure partner payload adapters & fail-closed registry
│   ├── api/                     # FastAPI dependencies, router, and /api/v1 endpoints
│   ├── core/                    # Config, isolated DB pools, RLS helpers, security, exceptions
│   ├── models/                  # SQLAlchemy 2.0 models (24 application tables)
│   ├── schemas/                 # Pydantic v2 auth, catalog, common, ingestion, integration, order DTOs
│   ├── services/                # Intake, pipeline steps, catalog, order core, and read services
│   └── workers/                 # Standalone durable WorkerRuntime CLI & maintenance loops
├── docs/                        # Complete documentation catalog (see docs/README.md)
├── frontend/                    # Merged Arabic-First RTL SPA (React 19 / Vite), Vitest suite (203), and OpenAPI v2.3.0 snapshot
├── scripts/                     # Offline runner, API inventory check, DB bootstraps, seeders, mock senders
└── tests/                       # Fail-closed Offline (200), Live (98), and PoC (9) test suites
```

---

## Key Documentation Links

| Resource | Purpose |
| :--- | :--- |
| [`docs/README.md`](./docs/README.md) | Complete documentation catalog & frozen-asset inventory |
| [`AGENTS.md`](./AGENTS.md) | AI coding agent operating manual, scope policy, and guardrails |
| [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md) | Single Source of Truth (SSOT) for operational status merged in `main`, PR history, and verified evidence |
| [`docs/planning/ordura_requirements_baseline_v1_1.md`](./docs/planning/ordura_requirements_baseline_v1_1.md) | Active Product Requirements Baseline (`v1.1.1`): Step 1 closure record, Step 2 external partner simulator contracts, decision register, and execution boundaries |
| [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md) | End-to-end roadmap (`Phases 0–6`) and `Deferred` / `Future Work` / `Out of Scope` classifications |
| [`docs/project/PROJECT_BRIEF.md`](./docs/project/PROJECT_BRIEF.md) | Domain scope, personas, boundaries, and partner integration roles |
| [`docs/project/TEAM_WORKFLOW.md`](./docs/project/TEAM_WORKFLOW.md) | Team collaboration workflow, branching, PR review, and scope discipline |
| [`docs/api/phase2_backend_api_contract.md`](./docs/api/phase2_backend_api_contract.md) | Canonical Backend API Inventory & Contract (`v2.3.0`, `21` OpenAPI operations) |
| [`docs/development/ordura_dev_bootstrap_and_seed.md`](./docs/development/ordura_dev_bootstrap_and_seed.md) | Local development DB (`ordura_dev @ 127.0.0.1:5432`) bootstrap & seed runbook |
| [`docs/development/ordura_test_isolated_setup.md`](./docs/development/ordura_test_isolated_setup.md) | Isolated test PostgreSQL (`ordura_test @ 127.0.0.1:15432`) creation & clean restore guide |
| [`docs/development/phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md) | Phase 3 live PostgreSQL verification suite (`13` tests) runbook |
| [`docs/standards/naming_conventions.md`](./docs/standards/naming_conventions.md) | Official repository file & directory naming policy |
| [`docs/architecture/system_design.md`](./docs/architecture/system_design.md) | Early descriptive architecture overview (`v2.0`, metadata aligned) |
| [`docs/decisions/open_decisions.md`](./docs/decisions/open_decisions.md) | Resolved ADRs / `OAD-01..07` summary and open architectural items |

---

## Security & Production Readiness Notice

> **Status: NOT Production-Ready.** Do **not** deploy ORDURA to production with real customer or partner data until all required production security controls are designed, implemented, and audited:
> - **Production Webhook Authentication & Signing (`OD-07`):** Current intake uses dev-only `ORDURA-DEV-AUTH-v1`, which fails closed in `ENVIRONMENT="production"`. Enabling any production webhook integration requires ratifying and implementing the production authentication/signing protocol (see [`docs/decisions/open_decisions.md`](./docs/decisions/open_decisions.md)).
> - **Multi-Instance & Transport Controls (`OD-08`):** Distributed rate limiting, TLS termination, external secrets management, and production hardening must be in place before live deployment.
>
> For current merged operational and verification status on `main`, see [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md).
