# ORDURA — Multi-Tenant Cloud-Based Order Data Integration & Analytics Platform

**ORDURA** is a **Multi-Tenant Cloud-Based Platform** (**منصة سحابية متعددة المستأجرين**) for order data integration and operational analytics designed for restaurant brands operating across multiple external delivery partner platforms. Built as a **Modular Monolith** (`Python 3.13` + `FastAPI` + `SQLAlchemy 2.0 Async` + `Pydantic v2` + `PostgreSQL 18.4`), ORDURA ingests, validates, standardizes, maps, and persists order lifecycle events in a unified, tenant-isolated operational data hub.

> **Architectural Boundary (`ADR-001`):** External delivery partner platforms remain the operational **Single Source of Truth** for dispatching, drivers, live GPS tracking, and courier logistics. ORDURA is strictly an **ingestion, standardization, catalog mapping, and analytics repository** — it does not dispatch drivers, manage fleets, allow manual `STAFF` order-status mutations, mutate partner menus/prices, or include commercial subscription/billing tiers.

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
4. **Component 4 — Restaurant Dashboard, Catalog APIs & Analytics (`ADR-005`):** Authenticated restaurant read APIs (`/branches`, `/integrations/active`, `/orders*`) and canonical catalog CRUD/mapping APIs (`/catalog/items*`, `/catalog/stores`, `/catalog/mappings*`) are implemented on the backend (`v2.3.0`); the Arabic RTL SPA (`Phase 3 Frontend`) and 180-day Analytics/BI (`Phase 4`) are upcoming phases.
5. **Component 5 — Demand Forecasting & Recommendations (`Phase 5 — Planned`):** `SeasonalNaive(7)` baseline, `StatsForecast` / `Scikit-learn` (when empirically justified), and explainable `Rules-First v1` promotional recommendations.

**Explicitly Deferred / Future Infrastructure:** Kafka, RabbitMQ, Celery, Redis, Apache Airflow, Apache Spark, Kubernetes, partner polling (`ADR-002`), `P3-BP-4` (`Historical Backfill`, `OAD-04`), `GET /api/v1/catalog/unmapped-items` (`OAD-07 A1`), `OD-05` (customer ratings), `Partner C`, `PLATFORM_SUPER_ADMIN` portal, `TM`, `Purger`, and production webhook signing (`OD-07`).

---

## Merged Capabilities Overview

> **Status Single Source of Truth (SSOT):** For the current merged operational status on `main`, PR history, and verification evidence, see [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md). For phase scope, milestones, and dependencies, see [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md).

| Phase / Track | Merged Status on `main` | Key Scope |
| :--- | :---: | :--- |
| **Phase 0 & 0.5 — Foundation & PoC Gate** | **Completed** | Bare-metal Python 3.13 + FastAPI core, `/health`, `tests/db_guard.py`, PoC gate |
| **Phase 1 — Database Foundation** | **Completed (Approved)** | `Migrations 001–003`, isolated DB roles, `ENABLE + FORCE RLS`, `AC-DB-01..12`, `F-08..F-14` guards |
| **Phase 2 — Backend Core & Order Processing (`Slices 1–6`)** | **Completed (Merged — PR #1)** | `Migration 004`, Partner A/B adapters, Intake API, Durable Worker (`PARSE_RAW` & `APPLY_EVENT`), Order Core, Restaurant Read APIs |
| **Pre-Phase 3 Gate (`Slices 1–4`)** | **Closed & Merged (PR #3)** | `Migrations 005–006` (`REV_006 = b2c3d4e5f606`), `8` roles, hardened Auth (`HttpOnly` refresh + Double-Submit CSRF + rotation), Worker CLI (`python -m backend.app.workers`), `GET /api/v1/auth/me` (`tenant_name`), `GET /api/v1/integrations/active`, `scripts/check_api_inventory.py` |
| **Phase 3 Backend Prep (`P3-BP-1..3` + Live Suite)** | **Closed, Verified & Merged (PR #6–#9)** | Canonical catalog normalization (`OAD-01`), `8` `/api/v1/catalog/*` routes (`v2.3.0` / `21` OpenAPI operations), `APPLY_EVENT` catalog resolution (`Option 1A`), `13`-test live PostgreSQL suite (gate `B0-Template → B2` passed prior to PR #8), live test runbook |
| **Frontend Handoff (`v1.1`)** | **Documentation Handoff Only in `main` (PR #10)** | `frontend/README.md`, `frontend/teammate_handoff_v1.1.md`, `frontend/openapi/ordura_api_v2.3.0.json`. React/Vite SPA implementation (`Slice F0`) is **not yet merged into `main`**; `Frontend Live Mode = Not Verified` |
| **Offline Reproducibility, Isolated DB Guide & Offline CI** | **Merged (PR #11, PR #12)** | `.gitattributes` (LF enforcement), unified offline runner `scripts/run_offline_tests.py` (`200` base functions), `docs/development/ordura_test_isolated_setup.md`, `.github/workflows/offline_ci.yml`, `.github/PULL_REQUEST_TEMPLATE.md` |
| **Phase 3 Frontend & Phases 4–6** | **Not yet merged into `main`** | Arabic RTL SPA (`Phase 3 Frontend`), 180-day Synthetic Data & Analytics/BI (`Phase 4`), Forecasting & `Rules-First v1` (`Phase 5`), Cloud Demo Deployment (`Phase 6`) |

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

### 3. GitHub Actions Offline CI

Every pull request to `main` and push to `main` automatically runs both `python scripts/run_offline_tests.py` and `python scripts/check_api_inventory.py` on Python `3.13` with zero database services via [`.github/workflows/offline_ci.yml`](./.github/workflows/offline_ci.yml).

### 4. Live PostgreSQL & PoC Suites (Separate — Excluded from Offline CI)

- **Live Functional Tests (`98` base functions, including the `13`-test Phase 3 gate):** Require an isolated PostgreSQL `18.4` instance on `127.0.0.1:15432 / ordura_test` at `REV_006`. Follow [`docs/development/ordura_test_isolated_setup.md`](./docs/development/ordura_test_isolated_setup.md) and [`docs/development/phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md).
- **Independent PoC Suite (`9` base functions):** Runs exclusively against `ordura_poc_test` (`127.0.0.1:15432`) via `ORDURA_POC_DATABASE_URL`.

---

## Frontend Handoff Package (`frontend/` — PR #10)

The [`frontend/`](./frontend/) directory in `main` currently contains **Documentation Handoff `v1.1` only** — React/Vite SPA implementation (`Slice F0`) is **not yet merged into `main`** (absence from `main` does not imply zero parallel work on unmerged or local branches).

- [`frontend/README.md`](./frontend/README.md) — Frontend quick-start guide, branch rules, and boundaries.
- [`frontend/teammate_handoff_v1.1.md`](./frontend/teammate_handoff_v1.1.md) — Reconciled Frontend Foundation Handoff (`v1.1`).
- [`frontend/openapi/ordura_api_v2.3.0.json`](./frontend/openapi/ordura_api_v2.3.0.json) — Static OpenAPI `3.1.0` (`v2.3.0`) schema snapshot for TypeScript client generation.

> **Verification Boundary:** Initial frontend development is documented around **`Mock Mode`** (`VITE_DATA_MODE=mock`). **`Frontend Live Mode` (`VITE_DATA_MODE=live`) is explicitly `Not Verified`** until a dedicated, authorized live integration test between the SPA and FastAPI backend is executed.

---

## Repository Structure

```text
Ordura/
├── README.md                    # Repository entry point (this file)
├── AGENTS.md                    # Mandatory AI agent operating manual & guardrails
├── .github/                     # Pull request template & Offline GitHub Actions CI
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
├── frontend/                    # Frontend Documentation Handoff v1.1 & OpenAPI v2.3.0 snapshot
├── scripts/                     # Offline runner, API inventory check, DB bootstraps, seeders, mock senders
└── tests/                       # Fail-closed Offline (200), Live (98), and PoC (9) test suites
```

---

## Key Documentation Links

| Resource | Purpose |
| :--- | :--- |
| [`docs/README.md`](./docs/README.md) | Complete documentation catalog & frozen-asset inventory |
| [`AGENTS.md`](./AGENTS.md) | AI coding agent operating manual, scope policy, and guardrails |
| [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md) | Authoritative current baseline, verified evidence, and next steps |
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

> **Status: NOT Production-Ready.** While Backend Phases `1`, `2`, `Pre-Phase 3 Gate`, and `Phase 3 Backend Prep` are merged into `main`, the Frontend SPA (`Phase 3 Frontend`) is not yet merged into `main` and commercial production hardening controls remain `Future Work`. Do **not** deploy to production with real customer or partner data until remaining controls are designed, implemented, and audited:
> - **`OD-07` — Production Webhook Signature Protocol (`Future Work`):** Current intake uses dev-only `ORDURA-DEV-AUTH-v1` (which fails closed in `ENVIRONMENT="production"`).
> - **Multi-Instance Controls (`Future Work`):** Distributed rate limiting, TLS termination, external secrets management, and `OD-08` production hardening.
