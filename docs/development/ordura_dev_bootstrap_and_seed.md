# ORDURA Local Development Database Bootstrap & Seed Runbook (`ordura_dev`)

> **Scope:** Authoritative developer runbook for bootstrapping and seeding the local bare-metal PostgreSQL 18.4 development database (`ordura_dev @ 127.0.0.1:5432`) from an empty state to **`REV_006` (`b2c3d4e5f606`)** with all 8 least-privilege roles and 100% synthetic developer accounts (`DEF-04`, `DEF-06`, `DEF-07`).
>
> **Strict Isolation:** This runbook targets **`ordura_dev` on port `5432` ONLY**. Never mix credentials, DSNs, or DPAPI secrets with the isolated test cluster (`ordura_test` on port `15432`, governed exclusively by `tests/db_guard.py`).

> **The schema is now at Migration `017` (`a3b45f661717`).** This runbook and `scripts/bootstrap_dev_database.py` stop at `006`, because they create the roles in the order those frozen migrations need. The script therefore ends with `Target database is not up to date`, which is expected. Run `alembic upgrade head` as `ordura_migrator` next, before seeding or starting the API.

---

## 1. Prerequisites

- Windows 11 Pro (bare-metal, no Docker) with PostgreSQL **18.4** listening locally on `127.0.0.1:5432`.
- Python **3.13.x** virtual environment activated with project dependencies installed (`alembic`, `asyncpg`, `sqlalchemy`, `pydantic[email]`, `argon2-cffi`, `fastapi`, `uvicorn`).
- A local PostgreSQL administrative role (typically `postgres`) for one-time role/database provisioning ONLY — **never** used by FastAPI, Alembic, or `WorkerRuntime`.
- Zero hardcoded passwords in tracked files or `.env` commits.

---

## 2. Verify Target Development Database (Read-Only Preflight)

Always start with a read-only inspection before executing any DDL:

```powershell
$env:ENVIRONMENT = "development"
$env:ORDURA_DEV_ADMIN_URL = "postgresql://postgres:<LOCAL_ADMIN_PASSWORD>@127.0.0.1:5432/ordura_dev"

.\venv\Scripts\python.exe scripts/bootstrap_dev_database.py --inspect-only
```

What `--inspect-only` checks safely (zero writes):
- Confirms `ENVIRONMENT=development`, loopback host (`127.0.0.1`), port `5432`, and target `ordura_dev`.
- Reports whether `ordura_dev` exists, its `public` tables, exact row counts, `alembic_version`, and existing ORDURA roles.
- **Stop rule:** If `ordura_dev` already contains non-empty application tables, `bootstrap_dev_database.py` fails closed and refuses destructive modification. Never drop or truncate an existing database without explicit manual backup.

---

## 3. Configure `ENVIRONMENT` and Role Passwords (In-Memory Session Only)

`DEF-01` enforces explicit `ENVIRONMENT` across Settings, Alembic, Bootstrap, and Seed:

```powershell
$env:ENVIRONMENT = "development"
$env:ORDURA_DEV_ADMIN_URL = "postgresql://postgres:<LOCAL_ADMIN_PASSWORD>@127.0.0.1:5432/ordura_dev"

# Supply strong local development passwords (>= 12 chars) in shell memory only:
$env:ORDURA_MIGRATOR_PASSWORD = "<DEV_MIGRATOR_PW>"
$env:ORDURA_APP_PASSWORD = "<DEV_APP_PW>"
$env:ORDURA_WORKER_QUEUE_PASSWORD = "<DEV_WORKER_QUEUE_PW>"
$env:ORDURA_WORKER_PARSE_PASSWORD = "<DEV_WORKER_PARSE_PW>"
$env:ORDURA_WORKER_APPLY_PASSWORD = "<DEV_WORKER_APPLY_PW>"
```

Validate all environment guards and preview the 5-stage plan with zero DB connections:

```powershell
.\venv\Scripts\python.exe scripts/bootstrap_dev_database.py --dry-run
```

---

## 4. Why Multi-Stage Bootstrap Is Required (`alembic/env.py` Circular Dependency)

`alembic/env.py` (`F-08`) enforces `session_user = current_user = ordura_migrator` (non-superuser, `NOCREATEROLE`), while frozen Migrations `001`, `002`, and `006` have strict sequential dependencies:
- **Migration `001`** (`314d8a6057e6`) checks for `ordura_app` and runs `GRANT ordura_app TO CURRENT_USER`.
- **Migration `002`** (`7a8b9c0d1e02`) enforces a fail-closed guard requiring exact 7 roles and ONLY `(ordura_definer_order_core, ordura_definer_releaser) -> ordura_migrator` (`INHERIT FALSE, SET TRUE, ADMIN FALSE`) with zero `ordura_app` membership on `ordura_migrator`.
- **Migration `006`** (`b2c3d4e5f606`) requires the 8th role `ordura_definer_auth` (`NOLOGIN`, `PASSWORD NULL`) with sole `SET`-only membership to `ordura_migrator`.

`scripts/bootstrap_dev_database.py` resolves this cleanly across **Stages A–E** without weakening `verify_alembic_migrator_role()` or modifying any frozen migration.

---

## 5. Stage A — Pre-Migration Bootstrap (`ordura_dev` & `ordura_migrator`)

Executed automatically by `scripts/bootstrap_dev_database.py`:
1. Creates database `ordura_dev` on `127.0.0.1:5432` ONLY if absent.
2. Creates/hardens `ordura_migrator` and `ordura_app` (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION`).
3. Transfers `SCHEMA public` ownership to `ordura_migrator` and immediately revokes `CREATE ON DATABASE ordura_dev`.
4. Grants temporary `ADMIN TRUE` (`INHERIT FALSE, SET FALSE`) on `ordura_app` to `ordura_migrator` strictly for frozen Migration `001` line 203.

---

## 6. Stage B — Run Migration `001` (`314d8a6057e6`)

Executed strictly as `ordura_migrator` via `ALEMBIC_DATABASE_URL` under `ENVIRONMENT=development`:
- Passes `verify_alembic_migrator_role()` (`session_user = current_user = ordura_migrator`).
- Creates the 8 Phase 1 tables and `alembic_version` owned by `ordura_migrator`.

---

## 7. Stage C — Provision Remaining MVP Roles (7 Roles Ready for Migration `002`)

Executed via the local admin connection:
1. Immediately revokes temporary `ordura_app` membership from `ordura_migrator` (and `postgres`).
2. Creates/hardens `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply` (`LOGIN`) and `ordura_definer_order_core`, `ordura_definer_releaser` (`NOLOGIN`, `PASSWORD NULL`).
3. Grants ONLY `ordura_definer_order_core` and `ordura_definer_releaser` to `ordura_migrator` (`WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`).
4. Locks `SCHEMA public` to `USAGE` only for non-owners and revokes `alembic_version` from `PUBLIC` and all non-migrator roles.

---

## 8. Stage D & E — Run Migrations `002–005`, Sync `ordura_definer_auth`, and Run Migration `006`

1. **Stage D:** Runs `alembic upgrade a1b2c3d4e505` (`002 -> 005`) strictly as `ordura_migrator`.
2. **Stage E1:** Local admin creates/hardens the 8th role `ordura_definer_auth` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD NULL`), grants `USAGE ON SCHEMA public` (NO `CREATE`), and grants its sole membership:
   `GRANT ordura_definer_auth TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`.
3. **Stage E2:** Runs `alembic upgrade b2c3d4e5f606` (`006`) strictly as `ordura_migrator`.

Run all stages end-to-end with one command:

```powershell
.\venv\Scripts\python.exe scripts/bootstrap_dev_database.py
```

---

## 9. Verify `REV_006` (`b2c3d4e5f606`), `alembic check`, and the 8 Roles

`bootstrap_dev_database.py` verifies these automatically at the end of Stage E, and you can re-verify manually at any time as `ordura_migrator`:

```powershell
$env:ENVIRONMENT = "development"
$env:ALEMBIC_DATABASE_URL = "postgresql+asyncpg://ordura_migrator:<DEV_MIGRATOR_PW>@127.0.0.1:5432/ordura_dev"

.\venv\Scripts\alembic.exe current   # Expected: b2c3d4e5f606 (head)
.\venv\Scripts\alembic.exe check     # Expected: No new upgrade operations detected.
```

Expected final 8 roles:
- **5 `LOGIN` roles (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION`):** `ordura_migrator`, `ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`.
- **3 `NOLOGIN` Definer roles (`PASSWORD NULL`, zero `CREATE ON public`, sole `SET`-only membership to `ordura_migrator`):** `ordura_definer_order_core`, `ordura_definer_releaser`, `ordura_definer_auth`.

---

## 10. Seed 100% Synthetic Developer Users (`DEF-06`)

Remove admin credentials from the shell and connect strictly as `ordura_app`:

```powershell
Remove-Item Env:ORDURA_DEV_ADMIN_URL -ErrorAction SilentlyContinue
$env:ENVIRONMENT = "development"
$env:APP_DATABASE_URL = "postgresql+asyncpg://ordura_app:<DEV_APP_PW>@127.0.0.1:5432/ordura_dev"
$env:ORDURA_DEV_SEED_PASSWORD = "<SYNTHETIC_DEV_USER_PASSWORD_MIN_12_CHARS>"

# Dry-run validation (T53 + EmailStr + LoginRequest + dev URL guard):
.\venv\Scripts\python.exe scripts/seed_dev_database.py --dry-run

# Live idempotent seed:
.\venv\Scripts\python.exe scripts/seed_dev_database.py
```

Seeded synthetic developer accounts (domain `@ordura.example`, accepted by `EmailStr`, `LoginRequest`, and `T53`):
- `dev.superadmin@ordura.example` (`PLATFORM_SUPER_ADMIN`, `tenant_id = NULL`)
- `dev.admin@ordura.example` (`RESTAURANT_ADMIN`, Tenant Alpha)
- `dev.supervisor@ordura.example` (`BRANCH_SUPERVISOR`, Tenant Alpha — `ALP-RYD-01`)
- `dev.beta.admin@ordura.example` (`RESTAURANT_ADMIN`, Tenant Beta)

---

## 11. Verify Actual `POST /api/v1/auth/login` (Slice 2 Cookie/CSRF Contract)

Start FastAPI locally with `APP_DATABASE_URL` (`ordura_app`) and `ENVIRONMENT=development`:

```powershell
.\venv\Scripts\uvicorn.exe backend.app.main:app --host 127.0.0.1 --port 8000
```

Verify real login against `/api/v1/auth/login` (checking `200`, `access_token` in JSON, ZERO `refresh_token`/`csrf_token` in JSON, `ordura_refresh_token` `HttpOnly` at `Path=/api/v1/auth`, and `ordura_csrf_token` at `Path=/` with `HttpOnly=False`):

```powershell
Invoke-WebRequest -Method Post -Uri "http://127.0.0.1:8000/api/v1/auth/login" `
  -Headers @{ "Origin" = "http://localhost:5173"; "Content-Type" = "application/json" } `
  -Body '{"email":"dev.admin@ordura.example","password":"<SYNTHETIC_DEV_USER_PASSWORD_MIN_12_CHARS>"}'
```

---

## 12. Safe Re-Execution (Idempotency)

- **Re-running `scripts/seed_dev_database.py`:** Safe and idempotent (`ON CONFLICT` / email lookup upserts without creating duplicate users, tenants, branches, or partner configs).
- **Re-running `scripts/bootstrap_dev_database.py`:** On an empty `REV_006` database it safely verifies all 8 roles, memberships, `alembic current`, and `alembic check`. Once seed or application data exists, it fails closed to protect existing rows.

---

## 13. Detecting & Recovering Partial Bootstrap States Safely (No Blind Drop/Reset)

1. Run `python scripts/bootstrap_dev_database.py --inspect-only` to see the exact `alembic_version`, table list, row counts, and existing roles.
2. If `ordura_dev` stopped mid-way with **0 rows** in domain tables (e.g., at `REV_001` or `REV_005`), simply re-run `python scripts/bootstrap_dev_database.py`; it resumes from the current `alembic_version` and completes the remaining stages cleanly.
3. If `ordura_dev` has non-empty domain data and an outdated schema revision (e.g. `REV_005`), do **not** drop the database: run only the missing role sync (if upgrading to `REV_006`) and `alembic upgrade b2c3d4e5f606` as `ordura_migrator` after taking a backup with `pg_dump`.

---

## 14. Run the Standalone Worker CLI (`DEF-04`)

Once `ordura_dev` is at `REV_006`, run `WorkerRuntime` independently of FastAPI using the 3 dedicated worker DSNs:

```powershell
$env:ENVIRONMENT = "development"
$env:WORKER_QUEUE_DATABASE_URL = "postgresql+asyncpg://ordura_worker_queue:<DEV_WORKER_QUEUE_PW>@127.0.0.1:5432/ordura_dev"
$env:WORKER_PARSE_DATABASE_URL = "postgresql+asyncpg://ordura_worker_parse:<DEV_WORKER_PARSE_PW>@127.0.0.1:5432/ordura_dev"
$env:WORKER_APPLY_DATABASE_URL = "postgresql+asyncpg://ordura_worker_apply:<DEV_WORKER_APPLY_PW>@127.0.0.1:5432/ordura_dev"

# Help / smoke verification:
.\venv\Scripts\python.exe -m backend.app.workers --help

# Run continuous standalone worker (graceful shutdown on Ctrl+C / SIGINT / SIGTERM):
.\venv\Scripts\python.exe -m backend.app.workers --worker-id dev-worker-1
```
