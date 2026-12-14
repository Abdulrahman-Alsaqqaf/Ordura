# ORDURA — Order Data Integration & Analytics Platform

**ORDURA** is a multi-tenant **Order Data Integration & Analytics Platform** designed for restaurant brands operating across multiple external delivery partner platforms. Built as a **Modular Monolith** (`Python 3.13` + `FastAPI` + `PostgreSQL 18.4`), ORDURA ingests, validates, standardizes, and persists order lifecycle events in a unified, tenant-isolated operational data hub.

> **Architectural Boundary (`ADR-001`):** External delivery partner platforms remain the operational **Single Source of Truth** for dispatching, drivers, live GPS tracking, and courier logistics. ORDURA is strictly an **ingestion, standardization, and analytics repository** — it does not dispatch drivers, manage fleets, or mutate partner menus/prices.

---

## Problem Statement

Multi-delivery restaurants routinely suffer from operational and analytical blind spots:

- **Data Fragmentation ("Tablet Hell"):** Each delivery partner exposes its own portal, payload schema, status taxonomy, and tablet workflow.
- **No Unified Operational Visibility:** Restaurant and operations managers lack a single real-time view of orders and sales across all branches and delivery channels.
- **Imprecise Performance Benchmarking:** Comparing kitchen preparation time, courier wait time, and delivery duration across partners is unreliable without normalized lifecycle timestamps.
- **Untracked Anomalies & Retries:** Out-of-order webhooks, duplicate retries, and skipped intermediate statuses corrupt naive state machines and reporting metrics.

---

## ORDURA Solution & Core Capabilities

### Implemented (Phase 1 & Phase 2 Core)
- **Strict Multi-Tenant Isolation:** Database-enforced `PostgreSQL ENABLE + FORCE RLS` with fail-closed transaction context (`SET LOCAL ordura.current_tenant_id`), composite `(tenant_id, ...)` foreign keys, and 7 least-privilege PostgreSQL roles (`ordura_migrator`, `ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`, and two `NOLOGIN` `SECURITY DEFINER` gateway roles).
- **Unified Webhook Intake & Pure Partner Adapters:** Single webhook ingestion route (`POST /api/v1/ingest/{source_code}`) with payload size/depth/skew guards, process-local rate limiting, atomic raw event persistence (`T1`/`T1r`), and isolated pure adapters (`mock_partner_a`, `mock_partner_b`) translating partner payloads into strict canonical DTOs.
- **Durable PostgreSQL Job Queue & Worker Lifecycle:** Transactional `FOR UPDATE SKIP LOCKED` job queue (`PARSE_RAW` -> `APPLY_EVENT`) with lease fencing (`CAS`), autocommit heartbeats, fixed backoff retries, and maintenance routines (`Reaper`, `Releaser`, `Sweeper`) — without external brokers (`ADR-006`).
- **Idempotent Order Core (`T2 / APPLY_EVENT`):** Canonical `content_hash v1` deduplication, freshness decision tree with fail-closed `NEEDS_REVIEW` handling, `SAVEPOINT` rollback isolation (`UD-P2-06 Option B`), append-only `order_status_history` with no status regressions (`ADR-004`), and sanitized `order_content_revisions` (zero raw payloads, zero `source_extras`, zero customer PII).
- **Scoped Restaurant Dashboard Read APIs:** JWT + RBAC (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`) read endpoints for authorized branches, paginated/filtered orders, canonical order details with exact `NUMERIC(14, 3)` monetary strings, and chronological status history (OpenAPI `3.1` parity).

### Planned (Upcoming Phases)
- **Analytics & BI Queries (Phase 3/4):** Direct indexed PostgreSQL analytical queries for stage durations, cancellation attribution, and partner benchmarking (`ADR-005`).
- **Machine Learning Pilot (Phase 4):** Demand forecasting and promotional recommendation models using `Pandas` and `Scikit-learn`.
- **Unified Restaurant Dashboard (Phase 4):** `React` + `TypeScript` Single-Page Application (SPA).
- **Production Hardening (Phase 5):** Production webhook signing protocol (`OD-07`), production configuration & auth hardening (`MR-03`), and distributed operational controls.

---

## System Architecture

ORDURA follows a **Mini Enterprise Architecture** (`Modular Monolith`) that delivers strict data integrity and concurrency safety without premature microservices or distributed broker overhead:

```text
Delivery Partners (Webhooks — Push Model, ADR-002)
        │
        ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                    ORDURA Modular Monolith (FastAPI)                    │
│                                                                         │
│  [1] Intake API (`ordura_app`)     ──► T1/T1r: raw_events + PARSE_RAW   │
│                                                                         │
│  [2] Durable Worker Runtime (`backend/app/workers/`)                    │
│      ├── Queue & Maintenance (`ordura_worker_queue`) — SKIP LOCKED/CAS  │
│      ├── PARSE_RAW + Adapters (`ordura_worker_parse`) — Pure DTOs       │
│      └── APPLY_EVENT / T2 (`ordura_worker_apply`) ──► Order Core        │
│                                                                         │
│  [3] Restaurant Read APIs (`ordura_app`, JWT + RBAC + FORCE RLS)        │
│      └── /api/v1/auth/* · /api/v1/branches · /api/v1/orders*            │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
          PostgreSQL 18.4 (20 App Tables · 65 RLS Policies · 7 Roles)
```

**Explicitly Deferred Infrastructure (MVP):** Kafka, RabbitMQ, Celery, Redis, Apache Airflow, Apache Spark, Kubernetes, partner polling (`ADR-002`), customer ratings (`B-2`), menu item harmonization (`B-3` / `OD-01`), and pre-aggregated analytics rollups (`ADR-005`).

---

## Technology Stack

| Layer | Implemented Now | Planned (Upcoming Phases) |
| :--- | :--- | :--- |
| **Language & Runtime** | Python `3.13.1` (local bare-metal, no Docker) | — |
| **API Framework** | FastAPI `>=0.115.0`, Uvicorn `>=0.32.0`, Pydantic v2 `>=2.10.0`, `pydantic-settings` | — |
| **Database & ORM** | PostgreSQL `18.4`, SQLAlchemy `>=2.0.36` (Async), `asyncpg`, Alembic `>=1.14.0` | — |
| **Security & Auth** | `argon2-cffi` (Argon2id), `PyJWT` (`HS256`), PostgreSQL `FORCE RLS` | Production HMAC + AES-256-GCM (`OD-07`) |
| **Testing** | `pytest >=8.3.0`, `pytest-asyncio`, `httpx` (`ASGITransport`) | — |
| **Frontend & ML** | *Not yet implemented* | React + TypeScript (Node.js `24.18.0`), Pandas, Scikit-learn |

---

## Repository Structure

```text
Ordura-main/
├── README.md                    # Repository entry point (this file)
├── AGENTS.md                    # Mandatory AI coding agent guardrails
├── .env.example                 # Role-isolated environment variable template
├── alembic.ini                  # Alembic configuration & migration file_template
├── pytest.ini                   # Pytest async test discovery configuration
├── requirements.txt             # Python dependencies
├── alembic/                     # Async Alembic env (F-08 guard) & Migrations 001–004
├── backend/app/
│   ├── adapters/                # Pure partner payload adapters & fail-closed registry
│   ├── api/                     # FastAPI dependencies, router, and /api/v1 endpoints
│   ├── core/                    # Config, isolated DB pools, RLS helpers, security, exceptions
│   ├── models/                  # SQLAlchemy 2.0 multi-tenant, ingestion, and order models
│   ├── schemas/                 # Pydantic v2 auth, common, ingestion, and order contracts
│   ├── services/                # Intake, pipeline steps, order core, and read query services
│   └── workers/                 # Durable worker lifecycle, PARSE_RAW, APPLY_EVENT, maintenance
├── docs/                        # Full documentation suite (see docs/README.md)
│   ├── README.md                # Complete documentation catalog
│   ├── standards/               # Official repository standards (naming_conventions.md)
│   ├── api/                     # Phase 2 OpenAPI 3.1 contract
│   ├── architecture/            # System design, schema spec, ERD, frozen DOCX baselines
│   ├── decisions/               # Approved ADRs (ADR-001..006) & open_decisions.md
│   ├── planning/                # Approved Phase 2 execution plan
│   ├── project/                 # Project brief, status, roadmap, team workflow
│   └── academic/                # Graduation project report
├── scripts/                     # Isolated DB bootstrap, backfill inspection, mock senders, seeder
└── tests/                       # Fail-closed Offline & Live PostgreSQL verification suites
```

---

## Current Project Status

| Phase / Track | Status | Summary |
| :--- | :---: | :--- |
| **Phase 0 — Foundation & PoC Gate** | **Completed** | Bare-metal local environment, FastAPI core, `/health`, `tests/db_guard.py`, PoC gate |
| **Phase 1 — Database Foundation** | **Completed (Approved)** | 7 isolated DB roles, `ENABLE + FORCE RLS`, Migrations `001–003`, `AC-DB-01..12`, `F-08..F-14` guards |
| **Phase 2 — Backend Core & Order Processing (`Slices 1–6`)** | **Completed (Approved)** | Migration `004`, Partner A/B adapters, Intake API, Durable Worker (`PARSE_RAW` & `APPLY_EVENT`), Order Core (`content_hash v1`, revisions), 4 Dashboard Read APIs, OpenAPI `3.1` contract. Verified with `208/208` Offline and `70/70` `REV_004` Live tests on isolated PostgreSQL `18.4`; merged locally into `main` |
| **Phase 3–5 — Analytics, ML Pilot, React SPA & Hardening** | **Not Started (Planned)** | Deferred pending explicit authorization; see [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md) and [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md) |

---

## Prerequisites & Environment Setup

### Prerequisites
- **Python `3.13.1`** (local virtual environment at `.\venv`)
- **PostgreSQL `18.4`** running locally (bare-metal; Docker is not used)
- **Git `2.47+`**

### Local Setup (PowerShell on Windows)

1. **Install Python dependencies** into your virtual environment:
   ```powershell
   .\venv\Scripts\pip install -r requirements.txt
   ```
2. **Create a local `.env` file** from the template and replace all `REPLACE_WITH_*` placeholders:
   ```powershell
   Copy-Item .env.example .env
   ```
3. **Bootstrap the 7 least-privilege PostgreSQL roles** (isolated test instance on `127.0.0.1:15432 / ordura_test` only — guarded by `tests/db_guard.py`; requires `ORDURA_BOOTSTRAP_ADMIN_URL` and the 5 `ORDURA_*_PASSWORD` environment variables):
   ```powershell
   .\venv\python.exe scripts/bootstrap_db_roles.py
   ```
4. **Apply Alembic migrations** strictly as `ordura_migrator` (`alembic/env.py` enforces `F-08` fail-closed and reads `ALEMBIC_DATABASE_URL` directly from process environment variables — it does not fall back to `alembic.ini`):
   ```powershell
   $env:ALEMBIC_DATABASE_URL = "postgresql+asyncpg://ordura_migrator:<PASSWORD>@127.0.0.1:15432/ordura_test"
   .\venv\Scripts\alembic upgrade head
   ```
5. **(Optional) Seed synthetic Phase 2 fixtures** into the isolated `ordura_test` database (`ENVIRONMENT=testing`, `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`, and `APP_DATABASE_URL` set):
   ```powershell
   .\venv\python.exe scripts/seed_phase2_mvp_fixtures.py
   ```

> **Safety Guardrail:** `scripts/bootstrap_db_roles.py`, `scripts/seed_phase2_mvp_fixtures.py`, and live tests are protected by `tests/db_guard.py` and refuse to connect to port `5432` or `ordura_dev`.

---

## Configuration

All active runtime variables are documented in [`.env.example`](./.env.example). Key configuration groups:

1. **Application Settings:** `PROJECT_NAME`, `ENVIRONMENT` (fail-closed whitelist: `development`, `testing`, `production`), `DEBUG`, `API_V1_PREFIX`.
2. **Five Role-Isolated PostgreSQL URLs (`F-08` / `F-14`):** `APP_DATABASE_URL`, `ALEMBIC_DATABASE_URL`, `WORKER_QUEUE_DATABASE_URL`, `WORKER_PARSE_DATABASE_URL`, and `WORKER_APPLY_DATABASE_URL`. Each path connects directly as its own non-superuser, `NOBYPASSRLS` account with **zero** legacy `DATABASE_URL` fallback and zero `SET ROLE` / `SET LOCAL ROLE`.
3. **Dev-Only Mock Partner Auth (`UD-P2-02`):** `ALLOW_DEV_MOCK_PARTNER_AUTH` and `DEV_MOCK_PARTNER_CREDENTIALS_JSON` (strictly forbidden when `ENVIRONMENT="production"`).
4. **Worker Lease & Timeout Invariants (`LK-6` / `LK-8`):** `WORKER_LEASE_SECONDS`, `WORKER_HEARTBEAT_INTERVAL_SECONDS`, `WORKER_REAPER_INTERVAL_SECONDS`, `WORKER_RELEASER_INTERVAL_SECONDS`, `WORKER_SWEEPER_INTERVAL_SECONDS`, `WORKER_T2_DEADLINE_SECONDS`, and PostgreSQL statement/lock/idle timeouts.
5. **Process-Local Intake Controls (`Pipeline A9`):** `INTAKE_RATE_LIMIT_*`, `INTAKE_MAX_PAYLOAD_BYTES`, `INTAKE_MAX_JSON_DEPTH`, and `INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS`.
6. **Auth & External Pepper (`ADR-003`):** `SECRET_KEY`, `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS`, `PARTNER_KEY_PEPPER_V1`, `CURRENT_PEPPER_VERSION`.

Never commit `.env` or real secrets to Git.

---

## Running the Application

### FastAPI HTTP Server
With `APP_DATABASE_URL` and required settings configured in `.env`:

```powershell
.\venv\Scripts\uvicorn backend.app.main:app --reload
```

- **Health checks:** `GET /health` and `GET /api/v1/health`
- **Interactive OpenAPI docs:** `http://127.0.0.1:8000/docs` (Swagger UI) and `http://127.0.0.1:8000/redoc`
- **Full API Contract (11 mounted routes):** See [`docs/api/phase2_backend_api_contract.md`](./docs/api/phase2_backend_api_contract.md)

### Standalone Durable Worker Runtime
Background job execution is decoupled from FastAPI `BackgroundTasks` (`ADR-006`). The standalone worker lifecycle (`PARSE_RAW`, `APPLY_EVENT`, `Reaper`, `Releaser`, `Sweeper`) is exposed programmatically via `backend/app/workers/runtime.py` (`build_worker_runtime`, `run_worker_once`, `run_worker_forever`).

---

## Running Tests

Test discovery and async mode are configured in [`pytest.ini`](./pytest.ini). The test harness in `tests/conftest.py` enforces **Fail-Closed Default-Require**:

- **Offline / structural tests** run without PostgreSQL or database DSNs (explicitly allowlisted per test function in `tests/conftest.py`):
  ```powershell
  .\venv\Scripts\pytest tests/test_models_structure.py tests/test_db_guard.py tests/test_phase2_slice2_adapters.py
  ```
- **Live PostgreSQL integration & exit-gate tests** require an isolated PostgreSQL `18.4` instance on `127.0.0.1:15432` (`ordura_test`, migrated to `REV_004`) with the exact per-role DSNs (`APP_DATABASE_URL`, `ALEMBIC_DATABASE_URL`, `WORKER_*_DATABASE_URL`). Tests fail closed if required DSNs are missing or point to port `5432` / `ordura_dev`.

---

## Documentation Navigation

Use the links below as entry points; see [`docs/README.md`](./docs/README.md) for the complete catalog:

| Resource | Purpose |
| :--- | :--- |
| [`docs/README.md`](./docs/README.md) | Complete documentation catalog and folder map |
| [`AGENTS.md`](./AGENTS.md) | Mandatory AI coding agent operating manual and guardrails |
| [`docs/standards/naming_conventions.md`](./docs/standards/naming_conventions.md) | Official repository file & directory naming policy |
| [`docs/project/PROJECT_STATUS.md`](./docs/project/PROJECT_STATUS.md) | Verified current status, closed slices, and next steps |
| [`docs/project/PROJECT_BRIEF.md`](./docs/project/PROJECT_BRIEF.md) | Domain scope, personas, boundaries, and partner roles |
| [`docs/project/PROJECT_ROADMAP.md`](./docs/project/PROJECT_ROADMAP.md) | End-to-end delivery roadmap (Phases 0–5) |
| [`docs/project/TEAM_WORKFLOW.md`](./docs/project/TEAM_WORKFLOW.md) | Branching, PR review checklist, and team collaboration rules |
| [`docs/api/phase2_backend_api_contract.md`](./docs/api/phase2_backend_api_contract.md) | Phase 2 REST API contract (11 endpoints, OpenAPI `3.1`) |
| [`docs/architecture/system_design.md`](./docs/architecture/system_design.md) | High-level system architecture (`v2.0`) |
| [`docs/decisions/open_decisions.md`](./docs/decisions/open_decisions.md) | Resolved ADRs summary and open architectural items |

---

## Security & Production Readiness Notes

> **Status: NOT Production-Ready.** ORDURA is currently a verified local MVP backend (`Phase 1` & `Phase 2` complete). Do **not** deploy to production until the remaining production hardening items are implemented and audited.

Key remaining pre-production requirements documented in project reviews and status tracking:

1. **`MR-03` — Production Fail-Closed Configuration & Auth Hardening:**
   - Extend `validate_production_fail_closed()` in `backend/app/core/config.py` to reject insecure default/placeholder values for `JWT_SECRET_KEY`, `SECRET_KEY`, and `PARTNER_KEY_PEPPER_V1`, as well as `DEBUG=True`, when `ENVIRONMENT="production"`.
   - Restrict CORS configuration in `backend/app/main.py` (which currently allows `allow_origins=["*"]` with `allow_credentials=True` under `DEBUG=True`).
   - Add dedicated rate limiting and strict UUID validation error handling on `/api/v1/auth/login` and `/api/v1/auth/refresh` in `backend/app/api/v1/auth.py`.
2. **`OD-07` — Production Webhook Signature Protocol (Deferred from Phase 2):**
   - Implement the final production partner webhook signing contract (`HMAC` signature verification, `AES-256-GCM` secret encryption at rest, and `integration_credentials` storage). Phase 2 covers dev-only mock authentication (`ORDURA-DEV-AUTH-v1`), which is already blocked in `ENVIRONMENT="production"` (`UD-P2-02 Option A`).
3. **Operational Deployment Controls:**
   - Replace single-process `ProcessLocalRateLimiter` with distributed rate limiting for multi-process deployments, configure TLS termination, externalize secrets management, and apply database migrations to production/staging environments via controlled `ordura_migrator` workflows.
