# ORDURA — Multi-Tenant Cloud-Based Order Data Integration & Analytics Platform

**ORDURA** is a **Multi-Tenant Cloud-Based Platform** (**منصة سحابية متعددة المستأجرين**) for order data integration and operational analytics designed for restaurant brands operating across multiple external delivery partner platforms. Built as a **Modular Monolith** (`Python 3.13` + `FastAPI` + `SQLAlchemy 2.0 Async` + `Pydantic v2` + `PostgreSQL 18.4`), ORDURA ingests, validates, standardizes, maps, and persists order lifecycle events in a unified, tenant-isolated operational data hub.

> **Architectural Boundary:** Delivery partners remain the source of truth for dispatching, drivers and GPS. Since `ADR-007` and `ADR-008`, ORDURA also owns the restaurant catalog, sends prices, availability and promotions to the partner apps, and runs the restaurant side of an order up to `HANDED_OVER`. It does not manage drivers and has no commercial subscription or billing tiers.

---

## Problem Statement

Multi-delivery restaurants routinely face operational and analytical blind spots:

- **Data Fragmentation ("Tablet Hell"):** Each delivery partner exposes its own portal, payload schema, status taxonomy, and store workflow.
- **No Unified Operational Visibility:** Restaurant and branch managers lack a single consolidated view of orders and items across all branches and delivery channels.
- **Imprecise Performance Benchmarking:** Comparing kitchen preparation time, courier wait time, and delivery duration across partners is unreliable without normalized lifecycle timestamps.
- **Untracked Anomalies & Retries:** Out-of-order webhooks, duplicate retries, and skipped intermediate statuses corrupt naive state machines and analytical metrics.

---

## System Architecture & Core Components

A **Modular Monolith** with database-level tenant isolation and durable asynchronous processing, without external message brokers (`ADR-006`):

```text
Delivery partner apps (Wassali, Luqma)
   │  signed webhooks (orders, statuses)        ▲  signed catalog, promotion and status updates
   ▼                                            │
┌────────────────────────────────────────────────────────────────────────┐
│                     ORDURA Modular Monolith (FastAPI)                  │
│  Intake API        ──► raw_events + processing_jobs                    │
│  WorkerRuntime     ──► PARSE_RAW (adapters) ──► APPLY_EVENT (orders)   │
│  Outbound worker   ──► outbox with retry ──► partner apps              │
│  Settlement automation ──► draft settlements at period end             │
│  Restaurant APIs   ──► orders, cashier, catalog, settlements, insights │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   ▼
        PostgreSQL (Migrations 001–017 · ENABLE + FORCE RLS · 8 roles)
```

1. **Data integration:** webhook intake (`POST /api/v1/ingest/{source_code}`), payload and clock guards, and isolated partner adapters behind a fail-closed registry.
2. **Durable pipeline:** a PostgreSQL job queue (`FOR UPDATE SKIP LOCKED`), leases and heartbeats, idempotent content hashing, and an append-only status history that never goes backwards (`ADR-004`).
3. **Database, tenancy and security:** `50` application tables, all `ENABLE + FORCE RLS`, `8` least-privilege PostgreSQL roles, composite tenant foreign keys, and no `SET ROLE` (`F-14`). Migrations `001–006` are frozen.
4. **Restaurant operations:** cashier board, catalog with per-partner prices and promotions, outbound sync, settlements, users and permissions. Application roles are `PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` and `CASHIER`.
5. **Analytics, forecasting and decisions:** direct indexed SQL (`ADR-005`), the `YemenCalendarRidge` daily order forecast measured against `SeasonalNaive(7)`, and rules-based alerts and promotion advice.

The 180-day sales history is a **simulation**, not real restaurant sales. See [`sanaa_operations_simulation.md`](./docs/development/sanaa_operations_simulation.md).

---

## Current Status & Evidence

- [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md): what is merged in `main`, and the known limits.
- [`docs/project/final_evidence.md`](./docs/project/final_evidence.md): what has been proven, the command that proves it, and what has not been proven.

---

## API Contract (`v2.4.0` — OpenAPI `3.1.0`)

The route inventory lives in [`docs/api/phase2_backend_api_contract.md`](./docs/api/phase2_backend_api_contract.md), and the full schema in [`frontend/openapi/ordura_api_v2.4.0.json`](./frontend/openapi/ordura_api_v2.4.0.json). CI fails when either differs from the running code:

```powershell
python scripts/check_api_inventory.py
python scripts/check_openapi_contract.py --check
```

Expected inventory output: `operational=2, functional=84, openapi_total=86, docs_utility=4`.

---

## Database Environments (Strict Separation)

ORDURA maintains **strict isolation** between the local development database and the isolated live-test database. **Never mix or unify their DSNs or ports:**

| Environment | Target Database & Port | Purpose | Guard & Setup Runbook |
| :--- | :--- | :--- | :--- |
| **Local Development** | `ordura_dev` on **`127.0.0.1:5432`** (`ENVIRONMENT=development`) | Running FastAPI (`uvicorn`), standalone worker CLI, and synthetic dev fixtures | [`scripts/dev_db_guard.py`](./scripts/dev_db_guard.py) · [`docs/development/ordura_dev_bootstrap_and_seed.md`](./docs/development/ordura_dev_bootstrap_and_seed.md) |
| **Isolated Live Testing** | `ordura_test` on **`127.0.0.1:15432`** (`ENVIRONMENT=testing`) | Isolated live PostgreSQL tests & template restore (`ordura_test_rev006_template`) | [`tests/db_guard.py`](./tests/db_guard.py) (`scope="functional"`) · [`docs/development/ordura_test_isolated_setup.md`](./docs/development/ordura_test_isolated_setup.md) · [`docs/development/phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md) |
| **Independent PoC Gate** | `ordura_poc_test` on **`127.0.0.1:15432`** (`ORDURA_POC_DATABASE_URL`) | Phase 0.5 PoC verification (`tests/poc/test_phase05_poc_gate.py`) | [`tests/db_guard.py`](./tests/db_guard.py) (`scope="poc"`) |

- **Current schema version:** `a3b45f661717` (linear chain `001 → 017`).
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
3. **Bootstrap `ordura_dev`, then migrate to the latest version:** follow [`docs/development/ordura_dev_bootstrap_and_seed.md`](./docs/development/ordura_dev_bootstrap_and_seed.md), then run:
   ```powershell
   alembic upgrade head
   ```
4. **Start FastAPI HTTP server:**
   ```powershell
   uvicorn backend.app.main:app --reload
   ```
5. **Start standalone durable worker runtime (`ADR-006`):**
   ```powershell
   python -m backend.app.workers
   ```
6. **Start the outbound sync worker** (sends catalog and status updates to the partner apps):
   ```powershell
   python -m backend.app.workers.outbound_sync_worker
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

### 3. GitHub Actions

Every pull request to `main` and every push to `main` runs:
- **[`offline_ci.yml`](./.github/workflows/offline_ci.yml):** the offline suite, the API inventory and OpenAPI checks, the feature and documentation tests, the load and abuse limits, and tenant isolation on a real PostgreSQL 17.
- **[`frontend_ci.yml`](./.github/workflows/frontend_ci.yml):** typecheck, the `Vitest` suite, and the `Live Mode` production build.

Current counts are in [`final_evidence.md`](./docs/project/final_evidence.md).

### 4. Checks on a local PostgreSQL

`scripts/verify_*_live_pg.py` check order operations, settlements, permissions, catalog sync and tenant isolation on a local database. They are never run against the live database. The older live suite (`98` base functions) and the PoC suite (`9`) were written for migrations `001–006`; see [`phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md).

---

## Frontend & Partner Apps

- [`frontend/`](./frontend/README.md): the Arabic-first RTL single-page application (`React 19 + TypeScript + Vite`) for restaurant managers, branch supervisors, cashiers and the platform administrator.
- [Ordura-Partners](https://github.com/Abdulrahman-Alsaqqaf/Ordura-Partners): the two demo delivery apps, Wassali (`partner_a`) and Luqma (`partner_b`). Both repositories hold the same exchange contracts.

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
├── alembic/                     # Async Alembic env (F-08 guard) & Migrations 001–017 (001–006 frozen)
├── backend/app/
│   ├── adapters/                # Pure partner payload adapters & fail-closed registry
│   ├── api/                     # FastAPI dependencies, router, and /api/v1 endpoints
│   ├── core/                    # Config, isolated DB pools, RLS helpers, security, exceptions
│   ├── models/                  # SQLAlchemy 2.0 models
│   ├── schemas/                 # Pydantic v2 request and response models
│   ├── services/                # Intake, orders, cashier, catalog, sync, settlements, insights, forecasting
│   └── workers/                 # Durable worker, maintenance loops, outbound sync worker
├── docs/                        # Complete documentation catalog (see docs/README.md)
├── frontend/                    # Arabic-first RTL SPA (React 19 / Vite) and OpenAPI v2.4.0 snapshot
├── scripts/                     # Offline runner, contract checks, DB bootstraps, seeders, local live checks
└── tests/                       # Offline, feature, live and PoC test suites
```

---

## Key Documentation Links

| Resource | Purpose |
| :--- | :--- |
| [`docs/README.md`](./docs/README.md) | Complete documentation catalog & frozen-asset inventory |
| [`AGENTS.md`](./AGENTS.md) | AI coding agent operating manual, scope policy, and guardrails |
| [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md) | Single Source of Truth (SSOT) for operational status merged in `main`, PR history, and verified evidence |
| [`docs/project/final_evidence.md`](./docs/project/final_evidence.md) | Final evidence: results, commands, and what is not proven |
| [`docs/development/render_supabase_deployment.md`](./docs/development/render_supabase_deployment.md) | Production deployment on Render, Vercel and Supabase |
| [`docs/planning/ordura_requirements_baseline_v1_1.md`](./docs/planning/ordura_requirements_baseline_v1_1.md) | Active Product Requirements Baseline (`v1.1.1`): Step 1 closure record, Step 2 external partner simulator contracts, decision register, and execution boundaries |
| [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md) | End-to-end roadmap (`Phases 0–6`) and `Deferred` / `Future Work` / `Out of Scope` classifications |
| [`docs/project/PROJECT_BRIEF.md`](./docs/project/PROJECT_BRIEF.md) | Domain scope, personas, boundaries, and partner integration roles |
| [`docs/project/TEAM_WORKFLOW.md`](./docs/project/TEAM_WORKFLOW.md) | Team collaboration workflow, branching, PR review, and scope discipline |
| [`docs/api/phase2_backend_api_contract.md`](./docs/api/phase2_backend_api_contract.md) | Canonical Backend API Inventory & Contract (`v2.4.0`, `86` OpenAPI operations) |
| [`docs/development/ordura_dev_bootstrap_and_seed.md`](./docs/development/ordura_dev_bootstrap_and_seed.md) | Local development DB (`ordura_dev @ 127.0.0.1:5432`) bootstrap & seed runbook |
| [`docs/development/ordura_test_isolated_setup.md`](./docs/development/ordura_test_isolated_setup.md) | Isolated test PostgreSQL (`ordura_test @ 127.0.0.1:15432`) creation & clean restore guide |
| [`docs/development/phase3_live_postgresql_test_runbook.md`](./docs/development/phase3_live_postgresql_test_runbook.md) | Phase 3 live PostgreSQL verification suite (`13` tests) runbook |
| [`docs/standards/naming_conventions.md`](./docs/standards/naming_conventions.md) | Official repository file & directory naming policy |
| [`docs/architecture/system_design.md`](./docs/architecture/system_design.md) | Early descriptive architecture overview (`v2.0`, metadata aligned) |
| [`docs/decisions/open_decisions.md`](./docs/decisions/open_decisions.md) | Resolved ADRs / `OAD-01..07` summary and open architectural items |

---

## Security & Production Readiness Notice

ORDURA is deployed as a **graduation project demonstration** with simulated sales and demo partner apps. Before using it with real customers or delivery companies:

- **Partner webhooks:** production intake accepts only `ORDURA-WEBHOOK-v1` signatures (`OD-07`), with a separate key for each restaurant and partner. Keys are kept in the server settings; encrypted key storage in the database is not built. The development protocol `ORDURA-DEV-AUTH-v1` is refused in production.
- **Scaling:** login and intake limits are counted inside one server process, so running several instances needs a shared counter (`OD-08`).
- **Hosting:** the free hosting plan sleeps without visitors, which delays scheduled work. Restoring a backup has not been rehearsed.
