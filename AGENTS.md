# AGENTS.md — ORDURA AI Agent Operating Manual
> **Unified Agent Directives & Engineering Guardrails**  
> **Applies to:** Antigravity, Claude Code, OpenAI Codex, Cursor, and any autonomous AI coding assistant.  
> **Version:** 1.0.0 | **Last Updated:** 2026-12-14 | **Target Environment:** Windows 11 / Local Bare-Metal

---

## 1. Developer Interaction Protocol (بروتوكول التواصل الإلزامي)

> [!IMPORTANT]
> **Mandatory Communication Language & Approval Policy:**
> 1. **التواصل باللغة العربية:** يجب على وكيل الذكاء الاصطناعي (AI Agent) التحدث والتواصل مع المطور باللغة العربية الواضحة، مع استخدام المصطلحات التقنية الإنجليزية بدقة (مثل: `Webhooks`, `Composite Foreign Keys`, `Row-Level Security`, `Alembic Migrations`).
> 2. **الشرح قبل التنفيذ:** يجب شرح كل خطوة أو تعديل مقترح بوضوح للمطور **قبل** الشروع في تنفيذه، وتوضيح الملفات المتأثرة.
> 3. **منع افتراض الموافقة المسبقة:** يُحظر تماماً افتراض موافقة المطور دون إذن صريح وواضح، خاصة في التعديلات الهيكلية، أو عمليات الترحيل (Migrations)، أو تغييرات قاعدة البيانات.
> 4. **الشفافية في الإبلاغ:** في حال وجود أي غموض، أو تعارض تقني، أو مخاطر أمنية، يجب إيقاف العمل فوراً وإبلاغ المطور بالتفاصيل والبدائل المتاحة.

---

## 2. Project Overview & Architecture Identity

**ORDURA** is an **Order Data Integration & Analytics Platform** designed for multi-delivery restaurant brands. It serves as a unified operational data hub that ingests, cleanses, standardizes, and analyzes lifecycle events and ratings from multiple external delivery partner platforms.

### Core Philosophy: Mini Enterprise Architecture
- **Architectural Pattern:** **Modular Monolith** (Python 3.13.1 + FastAPI).
- **Design Principle:** Professional, scalable, and lean enterprise-grade architecture **without** premature microservices complexity.
- **Explicitly Deferred Infrastructure:** Kafka, RabbitMQ, Celery, Redis, Apache Airflow, Spark, and Kubernetes are deferred for MVP/v1.0. Per `ADR-006`, background webhook processing does **not** use `FastAPI BackgroundTasks`; instead, it relies on a **PostgreSQL Durable Job Queue** (`processing_jobs` with `FOR UPDATE SKIP LOCKED` and atomic `T1/T1r` raw event + job persistence) executed by a standalone `WorkerRuntime` (`backend/app/workers/runtime.py`) handling `PARSE_RAW` and `APPLY_EVENT` stages, lease/heartbeat `CAS` fencing, and `Reaper`/`Releaser`/`Sweeper` maintenance loops across role-isolated database connections.
- **Frontend:** React + TypeScript (Single-Page Application dashboard for restaurant and platform admins).
- **Data & ML Processing:** Python, SQL, Pandas, and Scikit-learn (for demand forecasting and promotional recommendation pilot models).

### The Five Functional Components:
1. **Component 1 — Data Integration & Standardization:** Webhook ingestion gateway, partner signature verification, payload deduplication, and isolated partner adapters converting raw payloads to canonical DTOs.
2. **Component 2 — Data Engineering & Pipeline:** Idempotent event processing, independent timestamp preservation, out-of-order state resolution, and event logging.
3. **Component 3 — Database Management & Data Modeling:** Relational schema modeling, multi-tenant isolation, PostgreSQL Row-Level Security (RLS), and Alembic version control.
4. **Component 4 — Analytics & Business Intelligence:** On-the-fly indexed SQL queries, stage-duration calculations, cancellation attribution, and restaurant performance metrics.
5. **Component 5 — Machine Learning & Promotional Recommendations:** Lightweight, runnable Scikit-learn models for baseline demand forecasting and data-driven promotional suggestions.

---

## 3. Verified Local Development Environment

Any AI agent must respect the exact host environment specifications:
- **Operating System:** Windows 11 Pro (x86_64)
- **Project Root Directory:** `D:\Projects\Ordura`
- **Python Version:** `3.13.1` (Active virtual environment at `D:\Projects\Ordura\venv`)
- **Database Engine:** PostgreSQL `18.4` (Listening on `localhost:5432`, Database: `ordura_dev`)
- **Node.js Version:** `24.18.0`
- **Git Version:** `2.47.1` (Default branch in docs: `main`)
- **Containerization:** **None** (Direct bare-metal local execution; Docker is NOT used).

---

## 4. Mandatory Reading Order (Orientation Protocol)

Before inspecting, writing, or modifying any code, the AI agent **MUST** review the following files in strict sequence:
1. `AGENTS.md` (This file — Universal guardrails).
2. `docs/project/PROJECT_STATUS.md` (Current factual state, completed tasks, and next immediate step).
3. `docs/project/PROJECT_BRIEF.md` (Domain scope, boundaries, personas, and partner integration roles).
4. `docs/architecture/system_design.md` (Detailed system architecture v2.0).
5. Approved Architectural Decision Records in `docs/decisions/`:
   - `ADR-001`: Platform Scope & Modular Monolith Stack.
   - `ADR-002`: Webhook Ingestion & Polling Deferral.
   - `ADR-003`: Dedicated Partner API Keys & Branch Mapping.
   - `ADR-004`: Out-of-Order Events, Deduplication & State Resolution.
   - `ADR-005`: Direct Indexed Analytics Queries.
   - `ADR-006`: Durable PostgreSQL Job Queue & Tenant-Scoped `Integration` Entity.
6. `docs/decisions/open_decisions.md` (Catalog of pending design decisions).

---

## 5. Invariant Architecture & Security Guardrails

The AI agent must enforce the following non-negotiable architectural and security principles across all tasks:

### A. System Boundaries & Read-Only Ingestion (ADR-001)
- **External Partner Delivery Apps are the Single Source of Truth** for operational order state, dispatching, drivers, and GPS tracking.
- ORDURA is strictly an **ingestion and analytics repository**. ORDURA does NOT dispatch drivers, assign orders, control partner logistics, or mutate partner menus/prices.

### B. Multi-Tenancy Hierarchy & Composite Foreign Keys
- A restaurant organization is a `Tenant` (`tenants`).
- A restaurant has multiple geographical branches (`branches`).
- Roles:
  - `Platform Super Admin`: Global cross-tenant governance and partner ingestion monitoring.
  - `Restaurant Admin`: Access to all branches belonging exclusively to their `tenant_id`.
  - `Branch Supervisor`: Authorized to oversee one or multiple assigned branches **strictly within the same restaurant (`tenant_id`)**.
- **Composite Foreign Key Requirement:** All associations linking users to branches (`user_branch_assignments` or similar) **MUST** enforce composite foreign keys referencing `(tenant_id, branch_id)`. Linking a user to a branch belonging to another tenant is structurally forbidden by schema constraints.

### C. Partner Integration & Store Mapping Rules (ADR-003)
- `DeliveryPartner` (`delivery_partners`) is an independent platform-level entity.
- **MVP Rule:** Exactly **one active branch mapping per restaurant per delivery partner** at any given time.
- **Store ID Reusability Ban:** An `external_store_id` previously registered for a specific delivery partner **CAN NEVER be reused or reassigned**, even if the original mapping is deactivated (`is_active = false`). This preserves absolute audit trail integrity.
- **Partner API Key Security:**
  - Partner integration secrets MUST NEVER be stored in plain text.
  - Secret credentials are authenticated via `HMAC-SHA256` hashing with a cryptographic **Pepper stored outside the database** (in environment variables).
  - Credentials table must include a `pepper_version` integer to facilitate seamless zero-downtime key and pepper rotation.
  - Partner keys grant **Least Privilege write-only permissions** to ingest webhooks for active mapped branches. Partners have zero read access to tenant dashboards or other delivery partners.

### D. PostgreSQL Row-Level Security (RLS) Fail-Closed Standard
- Tenant data isolation is enforced at the database layer via PostgreSQL RLS policies.
- Every tenant-scoped query must execute within an active transaction where `tenant_id` is injected via `SET LOCAL ordura.current_tenant_id = '...'` or `set_config('ordura.current_tenant_id', '...', true)`.
- **Fail-Closed Guarantee:** If the tenant context is absent or empty, RLS policies must default to denying all access (returning 0 rows / raising an error).
- The application database user must be a dedicated, non-superuser role without `BYPASSRLS` privileges.

### E. Idempotency, Timestamping & State Resolution (ADR-004)
- **Order Deduplication:** Enforced by unique constraint `UNIQUE(delivery_partner_id, external_order_id)`.
- **Event Deduplication:** When provided by the partner, `external_event_id` is authoritative via `UNIQUE(delivery_partner_id, external_event_id) WHERE external_event_id IS NOT NULL`.
- **Missing External Event ID:** Use payload hashing within a sliding window (2-5 minutes) as a heuristic mitigation helper against network retries. Never merge distinct events.
- **Independent Timestamps:** All events in `order_status_events` must store both `event_timestamp` (source time in UTC) and `received_at` (server arrival in UTC).
- **Terminal States & No Regressions:** Once an order reaches `DELIVERED` or `CANCELLED`, `current_status` can NEVER transition back to an earlier state. Out-of-order events must be logged in `order_status_events` with `is_anomaly = true` without corrupting `orders.current_status`.
- **Missing Intermediate States:** If intermediate lifecycle events are skipped by the partner, analytics queries must return `NULL` for missing durations rather than fabricating estimates.

---

## 6. Database & Alembic Migration Guardrails

1. **NO Manual DDL:** Never execute raw `CREATE TABLE`, `ALTER TABLE`, or `DROP TABLE` statements directly in PostgreSQL.
2. **NO Unauthorized Migrations:** Never run `alembic upgrade head`, `alembic revision`, or apply schema modifications without explicit developer approval.
3. **Model-First Workflow:** Every schema change must be authored as a SQLAlchemy 2.0 model in `backend/app/models/`, reviewed, and then autogenerated via Alembic.
4. **Reversible Migrations:** Every migration script must implement a clean, tested `downgrade()` function matching the `upgrade()` logic.

---

## 7. Code Quality, Testing & TDD Workflow

1. **Test-Driven Slices:** Build features in thin, verifiable vertical slices. Write or update tests in `tests/` before declaring work finished.
2. **Async HTTP Testing:** Use `httpx.AsyncClient` with `ASGITransport(app=app)` as established in `tests/conftest.py`.
3. **Execution Command:** Execute tests using the project virtual environment:
   ```powershell
   .\venv\Scripts\pytest
   ```
4. **Preserve Documentation & Comments:** Maintain existing docstrings, inline comments, and type hints. Do not perform sweeping refactors on working code.

---

## 8. Version Control & Git Collaboration Protocol

1. **Branch Protection:** The target repository branch is `main`. Direct commits or pushes to `main` are strictly forbidden.
2. **Branch Naming Standard:**
   - Features: `feat/<component>-<short-description>`
   - Bug fixes: `fix/<issue-number>-<short-description>`
   - Documentation: `docs/<topic>`
   - Refactoring: `refactor/<target>`
3. **Commit Messages:** Use Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
4. **Secrets Hygiene:** Never commit `.env`, credentials, private keys, or dump files. Inspect `git status` thoroughly.

---

## 9. Handoff & Documentation Integrity Duties

At the conclusion of any task, the AI agent must:
1. Update `docs/project/PROJECT_STATUS.md` to reflect actual completed items, current blocking points, and next steps.
2. If an architectural decision was finalized, document it via a new ADR in `docs/decisions/` and update `docs/decisions/open_decisions.md` and `docs/README.md`.
3. Inform the developer clearly of what was created, tested, and any remaining open items.

---

## 10. File & Directory Naming Policy

All AI coding agents **MUST** enforce the repository naming policy defined in [`docs/standards/naming_conventions.md`](./docs/standards/naming_conventions.md):

1. **Read before creating or renaming:** Consult `docs/standards/naming_conventions.md` before creating or renaming any file or directory.
2. **Follow the standard and its exceptions:** Apply `lowercase_snake_case` to new files and directories while strictly respecting all documented tool, ADR, Alembic, and frozen-baseline exceptions.
3. **No ad-hoc or arbitrary names:** Never create files with arbitrary names or suffixes such as `(1)`, `final_final`, or `new_version`.
4. **Protect existing files:** Never automatically rename or delete existing files because of legacy naming; existing and frozen files require explicit separate authorization.
5. **Maintain reference integrity on authorized renames:** When explicitly authorized to rename a file, search the repository and update all affected mutable links, paths, and imports.
6. **Stop on ambiguity:** If naming, placement, or exception applicability is unclear, pause immediately and request developer review before proceeding.

