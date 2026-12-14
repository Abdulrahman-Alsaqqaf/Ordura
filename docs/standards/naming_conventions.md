# ORDURA — Repository Naming Convention Standard

> **Document Role:** Single Source of Truth for File and Directory Naming in ORDURA\
> **Status:** Active Standard\
> **Applies To:** All project contributors and autonomous AI coding agents (`AGENTS.md`, `docs/project/TEAM_WORKFLOW.md`)

---

## 1. General Principles

All **new** files and directories added to the ORDURA repository MUST follow these core rules unless covered by an explicit exception in Section 4:

1. **Lowercase by default:** Use lowercase ASCII letters (`a–z`), digits (`0–9`), and underscores (`_`).
2. **`snake_case` everywhere new:** Separate words with a single underscore (`_`) in both file names and directory names.
3. **Clear, concise, and meaningful:** Names must describe the module, document, or artifact accurately without cryptic abbreviations or redundant prefixes.
4. **No spaces or unsafe punctuation:** Avoid spaces, parentheses, en-dashes/em-dashes, ampersands, Unicode punctuation, or OS-sensitive characters in new paths.
5. **Explicit versioning when needed:** Use clean, structured version tokens (see Section 5) only when a document or contract carries a formal version number.
6. **Forbidden ad-hoc suffixes:** Never commit or create files with suffixes such as `(1)`, `(2)`, `copy`, `final`, `final_final`, `new_version`, `updated`, `v2_fixed`, or temporary date stamps outside tool-generated migration templates.

---

## 2. Naming Rules by File Type

| File Type | Required Pattern | Valid Examples | Disallowed Examples |
| :--- | :--- | :--- | :--- |
| **Python modules** | `<module_name>.py` (`snake_case`) | `order_query_service.py`, `intake_service.py`, `apply_event_processor.py` | `OrderService.py`, `intake-service.py` |
| **Python packages** | `<package_name>/` (`snake_case`) with `__init__.py` | `backend/app/adapters/`, `backend/app/workers/` | `backend/app/WorkerPool/` |
| **Tests** | `test_<scope_or_feature>.py` (matches `pytest.ini`) | `test_order_queries.py`, `test_phase2_slice6_orders_api_and_e2e_gate.py` | `OrderTests.py`, `orders_spec.py` |
| **Markdown documents** | `<topic_or_spec>.md` (`snake_case`) | `naming_conventions.md`, `phase2_backend_api_contract.md`, `phase1_schema_spec.md` | `Naming Conventions.md`, `API-Contract (1).md` |
| **Word documents (`.docx`)** | `<project>_<document_name>_v<ver>.docx` (`snake_case`) | `ordura_canonical_order_model_v1.1.docx`, `ordura_ingestion_pipeline_v0.3.1.1.docx`, `ordura_graduation_project_report_v6.docx` | `ORDURA-V6.docx`, `Canonical Model (1).docx` |
| **Configuration files** | `<tool_name>.<ext>` (`snake_case` or tool standard) | `alembic.ini`, `pytest.ini`, `requirements.txt`, `logging_config.yaml` | `MyConfig Final.ini` |
| **Scripts** | `<verb>_<target>.py` (`snake_case`) | `bootstrap_db_roles.py`, `seed_phase2_mvp_fixtures.py`, `inspect_bpm_backfill.py` | `RunSeed.py`, `seed-script.py` |
| **Data & fixtures** | `<domain>_<purpose>.<ext>` (`snake_case`) | `synthetic_orders_fixture.json`, `partner_a_sample_payload.json` | `Test Data (1).json`, `samplePayload.json` |
| **API & schema files** | Routers: `backend/app/api/v1/<resource>.py`<br>Schemas: `backend/app/schemas/<domain>.py`<br>Contracts: `docs/api/<scope>_contract.md` | `orders.py`, `branches.py`, `ingest.py`, `order.py`, `ingestion.py`, `phase2_backend_api_contract.md` | `OrdersAPI.py`, `order-schema.py` |

---

## 3. Directory Naming

- All **new** directories MUST use `lowercase_snake_case`.
- Prefer plural nouns for collections (`adapters/`, `models/`, `schemas/`, `services/`, `workers/`, `scripts/`, `tests/`, `standards/`, `decisions/`) and concise singular nouns for logical domains (`academic/`, `architecture/`, `archive/`, `api/`, `core/`, `planning/`, `project/`, `scratch/`).
- Avoid nested redundancy (for example, prefer `docs/standards/naming_conventions.md` over `docs/standards/ordura_standards_naming_conventions.md`).

---

## 4. Required Exceptions

Do **not** force `snake_case` onto files or directories governed by platform, framework, Git, or repository-standard conventions. The following exceptions are explicitly permitted and must be preserved:

| Exception | Scope / Convention | Reason |
| :--- | :--- | :--- |
| `README.md` | Repository root and directory indexes (`docs/README.md`) | Standard GitHub / Git repository index convention |
| `AGENTS.md` | Repository root | Universal AI coding agent operating manual convention |
| `.gitignore`, `.gitkeep` | Repository root and empty tracked folders | Git control dotfiles |
| `.env.example` | Repository root | Standard environment configuration template convention |
| `Dockerfile`, `Makefile` | Root or tooling directories (if introduced later) | Standard Docker and GNU Make filenames |
| `__init__.py` | Python packages (`backend/`, `tests/`) | Mandatory Python package marker |
| `SKILL.md` | Inside each skill directory under `.agents/skills/*/` | Mandatory agent skill manifest filename |
| `.agents/skills/<kebab-case>/` | Agent skill subdirectories (e.g., `api-and-interface-design/`) | Platform skill slug convention matching `SKILL.md` metadata |
| `ADR-###-kebab-case.md` | `docs/decisions/` (e.g., `ADR-006-durable-pg-queue-and-tenant-integration.md`) | Established Architecture Decision Record numbering convention |
| Alembic migration files & templates | `alembic/versions/YYYY_MM_DD_HHMM-<rev>_<slug>.py` and `alembic/script.py.mako` | Governed by `file_template` in [`alembic.ini`](../../alembic.ini) and Alembic Mako conventions |

---

## 5. Version Naming

When a file name includes a version identifier:

- Prefix the version with `_v` (lowercase `v`), e.g. `_v1.1`, `_v0.3.1.1`, `_v1.0.0`, `_v6`.
- **Preserve dots inside version numbers exactly as written:**
  - Correct: `ordura_canonical_order_model_v1.1.docx`, `ordura_ingestion_pipeline_v0.3.1.1.docx`, `api_contract_v1.0.0.md`
  - Incorrect: `ordura_canonical_order_model_v1_1.docx`, `ordura_ingestion_pipeline_v0_3_1_1.docx`
- Never replace version dots with underscores or hyphens.

---

## 6. Existing File Protection

1. **Forward-looking scope:** This standard applies by default to all **new** files and directories.
2. **No mass renames:** Never perform broad or unrequested renames across the repository.
3. **Frozen & approved baseline protection:** Do not rename frozen architecture specifications, approved ADRs, Alembic migrations `001–004`, the Phase 2 execution plan, or established reference filenames (for example: `docs/architecture/ORDURA – Backend Architecture & Project Structure v0.1.md`, `docs/architecture/ORDURA – Database Design & ERD v0.1.md`, `docs/architecture/ORDURA_MVP_Scope_v0.1.1-draft.md`, `docs/planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md`, and `docs/project/PROJECT_*.md`).
4. **Preserve idiomatic filenames:** Do not alter tool-mandated or platform-expected filenames listed in Section 4.
5. **High bar for renaming existing files:** Any rename of an existing tracked file requires verifying all links, references, Python imports, tests, and Git history impact, plus **explicit separate authorization** from the developer.
6. **Non-compliance alone is not grounds for deletion or rename:** An existing file having a legacy or non-conforming name is **never** sufficient justification to delete or rename it automatically.

---

## 7. Required Pre-Creation Check

Before creating **any** new file or directory, every contributor and AI agent MUST verify all five items:

1. **Collision check:** Confirm no file or directory with the same name already exists in the target location.
2. **Domain & placement check:** Confirm the file belongs in the exact target domain and directory (`backend/app/...`, `docs/architecture/`, `docs/standards/`, `tests/`, `scripts/`, etc.).
3. **Naming compliance check:** Confirm the name follows `lowercase_snake_case` (and version rules in Section 5) or an explicitly permitted exception in Section 4.
4. **Duplication check:** Confirm no existing file already performs the same function or documents the same baseline.
5. **Index & reference check:** Confirm whether [`docs/README.md`](../README.md), package `__init__.py` exports, or related cross-references need to be updated.

---

## 8. Rename and Deprecation Process

When renaming, replacing, or deprecating an existing file (only after explicit authorization), execute all six steps:

1. **Repository-wide reference search:** Search all Markdown files, scripts, tests, configs, and source modules for every reference to the old filename or path.
2. **Update mutable links and paths:** Update stale references cleanly in mutable documentation and indexes (preserving frozen baselines unchanged unless explicitly exempted).
3. **Verify code and imports:** Inspect Python imports, `pytest` collection paths, Alembic references, and CI/script paths as applicable.
4. **Eliminate unintended duplicates:** Confirm no redundant intermediate or legacy copies remain at the repository root or destination folders.
5. **Preserve audit evidence:** Capture `git status`, `git diff`, and `SHA-256` verification records before and after the change (and archive superseded designs under `docs/architecture/archive/` rather than erasing architectural history).
6. **Explicit authorization for frozen files:** Never rename, relocate, modify, or remove any frozen or approved baseline file without separate, explicit written approval.

---

## 9. Frontend Naming Rules (Upcoming Phases)

When the planned React + TypeScript Single-Page Application (`frontend/`) is introduced in upcoming phases, all **new** Frontend files and components MUST follow these conventions without conflicting with React or build-tool standards:

1. **JavaScript, TypeScript & React source files:** All new `.js`, `.jsx`, `.ts`, and `.tsx` filenames MUST use `lowercase_snake_case` (e.g., `order_list_table.tsx`, `use_order_filters.ts`, `api_client.ts`, `format_currency.ts`).
2. **React component identifiers in code:** Component names inside source code — including exported components — MUST use `PascalCase` per standard React conventions (e.g., `export function OrderListTable()` inside `order_list_table.tsx`).
3. **Styles, CSS Modules & static assets:** New stylesheet files, CSS Modules, and static assets/resources MUST use `lowercase_snake_case` while preserving tool-required extensions and conventions (e.g., `order_card.module.css`, `dashboard_layout.css`, `ordura_logo.svg`).
4. **Frontend test files (framework-agnostic until adopted):** This policy does not mandate an unapproved Frontend testing framework or runner. Once a Frontend testing tool is formally adopted, test file naming conventions (such as `*.test.ts(x)` or `*.spec.ts(x)` paired with `lowercase_snake_case` stems) MUST be documented here to align with the chosen tool.
5. **New files only:** These rules apply strictly to **new** Frontend files and components and do not require renaming existing files.
