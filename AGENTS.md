# AGENTS.md — ORDURA AI Agent Operating Manual
> **Unified Agent Directives, Scope Discipline & Engineering Guardrails**
> **Applies to:** Antigravity, Claude Code, OpenAI Codex, Cursor, and any autonomous AI coding assistant.
> **Version:** 2.2.0 | **Last Updated:** 2027-01-01 | **Official Classification:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**

---

## 1. Developer Interaction & Scope Governance Protocol (بروتوكول التواصل وحوكمة النطاق)

> [!IMPORTANT]
> **السياسة التشغيلية المعتمدة لعمل الوكلاء:**
> **مرونة في التحليل والاقتراح، وانضباط في التنفيذ، وموافقة معمارية قبل توسيع النطاق.**

1. **التواصل باللغة العربية:** يجب التواصل مع المطور باللغة العربية الواضحة مع استخدام المصطلحات التقنية الإنجليزية بدقة (مثل: `Webhooks`, `Composite Foreign Keys`, `Row-Level Security`, `Alembic Migrations`, `OpenAPI`).
2. **المرونة في التحليل والاقتراح:** يُسمح للوكلاء باستكشاف المستودع، وقراءة الشيفرة والوثائق، وتحليل المشكلات، واقتراح التحسينات أو الإصلاحات المعمارية بحرية في وضع القراءة والتحليل.
3. **الانضباط في التنفيذ (Bounded Execution):** يُحصر التنفيذ والتعديل حصراً ضمن نطاق المهمة المصرّح به صراحةً.
4. **موافقة معمارية قبل توسيع النطاق:** عند اكتشاف خلل أو حاجة لتغيير خارج نطاق المهمة المعتمدة، يجب عرضها بوضوح متضمّنةً:
   - **السبب الجذري (`Root Cause`)**
   - **الحل المقترح (`Proposed Solution`)**
   - **المخاطر والأثر (`Risks & Impact`)**
   - **خطة التحقق والاختبارات (`Validation Plan`)**
   ويُحظر تماماً تنفيذ أي تغيير خارج النطاق تلقائياً قبل الحصول على موافقة معمارية صريحة.
5. **منع افتراض الموافقة المسبقة:** يُحظر افتراض موافقة المطور خاصةً في التعديلات الهيكلية، أو تغييرات قاعدة البيانات والترحيلات (`Migrations`)، أو تعديل الأصول المجمدة، أو دمج `Pull Requests`.
6. **الشفافية والتوقف عند الغموض:** عند وجود تعارض تقني، أو مخاطر أمنية، أو تعارض مع أصل مجمد، أوقف التنفيذ وأبلغ المطور بالتفاصيل والبدائل دون محاولة التفاف.

---

## 2. Project Overview & Actual Architecture Baseline

**ORDURA** هي **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لتكامل بيانات الطلبات والتحليلات التشغيلية للمطاعم متعددة تطبيقات التوصيل.

### Core Architecture: Modular Monolith
- **Architectural Pattern:** **Modular Monolith** (`Python 3.13` + `FastAPI` + `SQLAlchemy 2.0 Async` + `Pydantic v2` + `PostgreSQL 18.4`).
- **Durable Queue (`ADR-006`):** لا يستخدم المشروع `FastAPI BackgroundTasks` لمعالجة الـ Webhooks؛ بل يعتمد على طابور مهام دائم في PostgreSQL (`processing_jobs` عبر `FOR UPDATE SKIP LOCKED` ومعاملات `T1/T1r` الذرية) ينفّذه العامل المستقل `WorkerRuntime` (`python -m backend.app.workers` / `backend/app/workers/runtime.py`) لمراحل `PARSE_RAW` و`APPLY_EVENT` مع حراسة `CAS` و`Heartbeat` وحلقات الصيانة (`Reaper`, `Releaser`, `Sweeper`).
- **Database Schema Baseline:** سلسلة خطية **`Migrations 001 → 017`** (آخرها `a3b45f661717`)، والستة الأولى منها (`001–006`، `REV_006 = b2c3d4e5f606`) مجمدة. **`50` جدولاً تطبيقياً** (منها `partner_api_credentials` المعزول بـ `GRANT = NONE` و`0` سياسات) و**`8` أدوار PostgreSQL** معزولة (`5` `LOGIN` + `3` `NOLOGIN` لبوابات `SECURITY DEFINER`) و`ENABLE + FORCE RLS`.
- **Canonical API Contract (`v2.4.0`):** `docs/api/phase2_backend_api_contract.md` و`frontend/openapi/ordura_api_v2.4.0.json` يضمان **`86` عملية OpenAPI `3.1.0`** (`2` مساري صحة تشغيلية + `84` مسار أعمال وظيفي) إضافةً إلى `4` مسارات توثيق FastAPI منفصلة، ويُتحقق منهما آلياً عبر `scripts/check_api_inventory.py` و`scripts/check_openapi_contract.py --check`.
- **Frontend Governance (`frontend/`):** يُعد مجلد `frontend/` مسار تطوير متوازٍ؛ ولا يجوز استنتاج حالة العمل أو تقدمه من غياب الشيفرة عن `main`. وعند الحاجة إلى معرفة حالة العمل الفعلية، يجب فحص فروع GitHub و`Pull Requests` ذات الصلة (مع الرجوع إلى `docs/project/PROJECT_STATUS.md` لمعرفة ما هو مدمج في `main` فقط).
- **Out-of-Scope / Unauthorized Additions Guardrail (قيد النطاق الثابت):** يُحظر على الوكلاء إضافة أو إدخال أي من المكونات التالية دون قرار معماري وتفويض مستقلين: `Kafka`, `RabbitMQ`, `Celery`, `Redis`, `Airflow`, `Spark`, `Kubernetes`, `Partner C`, `OD-05` (التقييمات), `P3-BP-4` (`Historical Backfill`, `OAD-04`), `/api/v1/catalog/unmapped-items` (`OAD-07 A1`), وتخزين مفاتيح الشركاء داخل قاعدة البيانات (الجزء غير المنفّذ من `OD-07`). لتصنيف القرارات المعمارية راجع `docs/decisions/open_decisions.md`، وللمراحل والمعالم راجع `docs/project/PROJECT_ROADMAP.md`.

---

## 3. Environment & Database Separation Rules

تجنّب تماماً افتراض مسارات محلية خاصة بجهاز مطور معيّن؛ استخدم دائماً مسارات نسبية من جذر المستودع (`<REPO_ROOT>`) وبيئة `Python 3.13` الافتراضية النشطة:

- **Runtime:** Python `3.13` + PostgreSQL `18.4` (تشغيل محلي مباشر `Bare-Metal` على Windows 11 دون Docker في التطوير والاختبار الحالي، مع تشغيل Offline CI على Linux في GitHub Actions).
- **Strict Database Separation (حظر الخلط بين قواعد البيانات):**
  - **قاعدة التطوير المحلية:** `ordura_dev` على **`127.0.0.1:5432`** (`ENVIRONMENT=development`) — محروسة بـ `scripts/dev_db_guard.py` ودليل `docs/development/ordura_dev_bootstrap_and_seed.md`.
  - **قاعدة الاختبار المعزولة:** `ordura_test` على **`127.0.0.1:15432`** (`ENVIRONMENT=testing`) — محروسة بـ `tests/db_guard.py` (`scope="functional"`) وأدلة `docs/development/ordura_test_isolated_setup.md` و`docs/development/phase3_live_postgresql_test_runbook.md`.
  - **قاعدة PoC المستقلة:** `ordura_poc_test` على **`127.0.0.1:15432`** (`ORDURA_POC_DATABASE_URL`, `scope="poc"`).
  - **ممنوع قطعاً** خلط أو توحيد DSNs بين `ordura_dev:5432` و`ordura_test:15432`، أو وضع بيانات `ordura_test:15432` في `.env`.
- **Line Endings:** يفرض `.gitattributes` نهايات الأسطر `LF` عبر جميع الأنظمة لضمان تطابق بصمات `SHA-256` للملفات المجمدة.

---

## 4. Mandatory Reading Order (بروتوكول الاستيعاب قبل التنفيذ)

قبل تعديل الشيفرة أو الوثائق، راجع حسب نطاق مهمتك:
1. `AGENTS.md` (هذا الملف).
2. `docs/project/PROJECT_STATUS.md` (المصدر الوحيد للحالة التشغيلية المدمجة على `main` — `Merged-Only SSOT`).
3. `docs/README.md` (فهرس الوثائق والتمييز بين النشط والمجمد).
4. `docs/project/PROJECT_BRIEF.md` و`docs/project/PROJECT_ROADMAP.md`.
5. المرجعيات المعمارية المجمدة عند الحاجة في `docs/architecture/` و`docs/decisions/` (`ADR-001` .. `ADR-008`) و`docs/decisions/open_decisions.md`.
6. `docs/api/phase2_backend_api_contract.md` (لأي عمل يمس الـ API أو الواجهة الأمامية).

---

## 5. Frozen Assets & SHA-256 Protection (قيد صارم)

يُحظر تماماً تعديل أو إعادة تنسيق أو إعادة تسمية أو تحريك أي أصل مجمّد دون **موافقة معمارية مستقلة وصريحة**، كما يُحظر تماماً تعديل أي بصمة `SHA-256` ثابتة داخل الاختبارات لتجاوز فشل:

1. **ملفات التوثيق المجمدة المحمية ببصمات `SHA-256` (`13` ملفاً):**
   - `docs/decisions/ADR-001-platform-scope-and-core-stack.md` .. `ADR-006-durable-pg-queue-and-tenant-integration.md` (`6`)
   - `docs/planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md` و`docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md` (`2`)
   - `docs/architecture/ordura_ingestion_pipeline_v0.3.1.1.docx`, `ordura_canonical_order_model_v1.1.docx`, `ORDURA – Backend Architecture & Project Structure v0.1.md`, `ORDURA – Database Design & ERD v0.1.md` (`4`)
   - `docs/academic/ordura_graduation_project_report_v6.docx` (`1` — أرشيف ثنائي مجمّد)
2. **الأصول البرمجية والترحيلات المحمية ببصمات `SHA-256` (`8` ملفات):**
   - `alembic/env.py`
   - `tests/db_guard.py`
   - الترحيلات الستة المجمدة في `alembic/versions/` (`001` إلى `006`).

عند رصد تناقض بين وثيقة نشطة وأصل مجمّد، صحّح الوثيقة النشطة فقط إذا كان ذلك مدعوماً بالقرارات المعتمدة، وإلا فسجّل التناقض في التقرير دون لمس الأصل المجمّد.

---

## 6. Invariant Architecture & Security Guardrails

### A. System Boundaries (`ADR-001`)
- أنظمة شركات التوصيل الخارجية هي **Single Source of Truth** للعمليات الميدانية والسائقين و`GPS`.
- توسّع نطاق ORDURA بالقرارين `ADR-007` (كتالوج مركزي وأسعار وعروض ومزامنة صادرة) و`ADR-008` (عمليات الكاشير ودورة الطلب حتى `HANDED_OVER`). لا تُغيَّر حالة الطلب أو بيانات الشركاء إلا عبر مساراتهما. ويظل ممنوعاً إدارة السائقين أو إضافة متطلبات اشتراكات/فوترة تجارية.

### B. Multi-Tenancy, RBAC & Composite Foreign Keys
- الأدوار الرسمية الأربعة للتطبيق: `PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `CASHIER`.
- جميع الروابط المقيّدة بالمستأجر (مثل `user_branch_assignments`، و`branch_partner_mappings`، و`partner_menu_item_mappings`، و`order_items`) تفرض **Composite Foreign Keys** تشمل `tenant_id` لمنع أي ربط عابر للمستأجرين على مستوى المخطط.

### C. PostgreSQL Row-Level Security (`FORCE RLS`) & Role Isolation (`F-08` / `F-14` / `T45`)
- جميع الجداول التطبيقية تعمل تحت **`ENABLE + FORCE RLS`** بنموذج **Fail-Closed** (`SET LOCAL ordura.current_tenant_id` داخل المعاملة).
- **قيد `F-14` غير قابل للتخفيف:** يتصل كل مسار مباشرةً بدوره المخصص (`ordura_app`, `ordura_migrator`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`) دون أي fallback إلى `DATABASE_URL` ودون أي `SET ROLE` أو `SET LOCAL ROLE`.
- يُحظر تماماً تجاوز حراس قاعدة البيانات (`tests/db_guard.py`, `scripts/dev_db_guard.py`) أو تخفيف فحوصات `F-14` أو `T45`.

### D. Idempotency, Timestamps & State Resolution (`ADR-004` / `ADR-006`)
- حفظ الطوابع الزمنية المستقلة (`event_timestamp` و`received_at` بتوقيت UTC) في سجل تاريخي غير قابل للتعديل (`order_status_history`) دون ارتداد الحالات النهائية (`DELIVERED`, `CANCELLED`).
- استخدام `content_hash v1` و`order_content_revisions` (بلا `raw_payload` أو `source_extras` أو PII) مع عزل `SAVEPOINT Option B`.
- `ORDURA-DEV-AUTH-v1` مخصصة لبيئة التطوير فقط وتفشل مغلقةً في `production`؛ والإنتاج لا يقبل إلا توقيع `ORDURA-WEBHOOK-v1` (`OD-07` — راجع `docs/development/render_supabase_deployment.md`).

---

## 7. Database & Alembic Migration Guardrails

1. **NO Manual DDL:** يُحظر تنفيذ `CREATE TABLE` أو `ALTER TABLE` أو `DROP TABLE` يدوياً في PostgreSQL.
2. **NO Unauthorized Migrations or Destructive DB Ops:** يُحظر تشغيل `alembic upgrade`, `alembic downgrade`, `alembic revision`, أو أي عمليات قاعدة بيانات مدمرة دون موافقة صريحة؛ و**يُحظر تنفيذها تماماً لمجرد التحقق من مهمة توثيقية**.
3. **Linear Migration Chain — NO Unauthorized `alembic merge heads`:** تحافظ ORDURA على سلسلة ترحيلات خطية (`001 → 017`). يُحظر تنفيذ `alembic merge heads` دون مبرر معماري واضح وموافقة صريحة.
4. **Model-First & Reversible:** أي ترحيل مستقبلي مصرّح به يبدأ من نماذج `backend/app/models/`، ويُطبّق بدور `ordura_migrator` حصراً (`ALEMBIC_DATABASE_URL`)، ويجب أن يتضمن `downgrade()` قابلة للتراجع ومغلقة الفشل.

---

## 8. Verification & Testing Rules

1. **Offline Tests (الأمر الوحيد المعتمد):**
   ```powershell
   python scripts/run_offline_tests.py
   ```
   - يشغّل بالضبط الدوال الأساسية الـ **`200`** المسجلة في `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH` دون PostgreSQL ودون `.env`/DSNs.
   - لا تستخدم `pytest` العام أو الجزئي (`-k`, `-m`) كبديل عن المشغّل المعتمد.
2. **API Inventory Drift Check:**
   ```powershell
   python scripts/check_api_inventory.py
   ```
   - يتحقق دون قاعدة بيانات من تطابق المسارات المسجّلة في FastAPI مع `docs/api/phase2_backend_api_contract.md` (`operational=2, functional=84, openapi_total=86, docs_utility=4`).
3. **Live & PoC Tests:**
   - اختبارات `Live` (`98` دالة أساسية على `ordura_test @ 127.0.0.1:15432`) واختبارات `PoC` (`9` دوال أساسية على `ordura_poc_test @ 127.0.0.1:15432`) **لا تُشغَّل** دون تجهيزاتها وحراساتها وتفويضها المستقل.
4. **Diff Hygiene:** نفّذ `git diff --check` قبل الالتزام وتأكد من خلو ملفات Markdown من أي تصنيف تجاري محظور.

---

## 9. Version Control & Git Collaboration Protocol

1. **سياسة الفرع `main` (`Main Branch Policy`):** يُحظر الالتزام أو الدفع المباشر (`Direct Push`) إلى `main` كسياسة عمل إلزامية للفريق والوكلاء، وليست حماية تقنية مفعّلة حالياً في GitHub (`main.protected = false` ولا توجد Rulesets مفعّلة). كما يُحظر استخدام `git reset --hard` أو حذف الفروع أو `Force Push`.
2. **Branch Naming Standard:**
   - الميزات: `feat/<component>-<short-description>`
   - الإصلاحات: `fix/<topic-or-issue>`
   - التوثيق: `docs/<topic>`
   - الاختبارات: `test/<topic>`
   - إعادة الهيكلة: `refactor/<target>`
3. **Commit Messages & PRs:** استخدم Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`) وافتح Pull Request نحو `main` مستخدماً `.github/PULL_REQUEST_TEMPLATE.md` دون دمج ذاتي قبل المراجعة والاعتماد.
4. **Secrets Hygiene:** لا تلتزم بـ `.env` أو كلمات مرور أو مفاتيح خاصة أو مخرجات مؤقتة.

---

## 10. File & Directory Naming Policy

يلتزم جميع الوكلاء بسياسة التسمية في [`docs/standards/naming_conventions.md`](./docs/standards/naming_conventions.md):
1. اعتماد `lowercase_snake_case` لكل ملف أو مجلد جديد مع احترام الاستثناءات الموثّقة (`README.md`, `AGENTS.md`, `ADR-###-...`, قوالب Alembic، وملفات `.github/` القياسية).
2. منع الأسماء العشوائية أو اللواحق مثل `(1)` أو `final_final`.
3. عدم إعادة تسمية أو حذف الملفات القائمة أو المجمدة دون تفويض صريح ومستقل وتحديث كافة المراجع المتأثرة.

---

## 11. Documentation SSOT, Merged-Only Status & Parallel Work Boundaries

تُعد القواعد التالية المرجع الإلزامي الحاكم لجميع وكلاء الذكاء الاصطناعي والمساهمين في ما يخص التوثيق والحالة والعمل المتوازي وحدود التفويض:

### A. Single Source of Truth
- `docs/project/PROJECT_STATUS.md` هو المصدر الوحيد للحالة التشغيلية المدمجة في `main`.
- لا تسجل بقية الوثائق النشطة الحالة التشغيلية الراهنة بصورة مكررة، بل تكتفي بإحالة موجزة ومباشرة إلى `docs/project/PROJECT_STATUS.md` عند الحاجة.
- `docs/project/PROJECT_ROADMAP.md` مخصص لحالة المراحل ونطاقها والمعالم والتبعيات فقط، وليس لتتبع `SHAs` المتغيرة أو تقدم الفروع.
- تحتفظ كل وثيقة نشطة بوظيفتها الأصلية (تعريف النطاق، التصميم المعماري، القرارات المفتوحة، الفهارس، ميثاق الفريق).

### B. No Floating SHAs
- ممنوع استخدام `main @ <SHA>` (أو `origin/main (<SHA>)`) في رؤوس الوثائق النشطة أو سطور الحالة الراهنة بوصفه أحدث خط أساس.
- `Git` و`GitHub` هما المرجع الفعلي والمباشر لسجل `Commit SHAs` الحالية.
- يُسمح بالمراجع التاريخية الثابتة داخل سجلات الأحداث وسجلات الـ `PRs` وجداول `Revision History` والوثائق المجمدة وسياقاتها التاريخية الصحيحة.
- لا تحوّل أي مرجع تاريخي ثابت إلى ادعاء عن الحالة الراهنة.

### C. Merged-Only Status
- `docs/project/PROJECT_STATUS.md` يوثّق ما تم دمجه في `main` فقط (`Merged-Only`).
- يُمنع إدراج التقدم المحلي أو تقدم الفروع غير المدمجة أو حالة `Draft PR` أو `PR` مفتوح باعتبارها إنجازات مدمجة في `main`.
- غياب الشيفرة عن `main` لا يثبت أن المسار لم يبدأ (`Not Started`)؛ عند وصف مسار غير ظاهر في `main` استخدم عبارة دقيقة مثل **`Not yet merged into main`** (غير مدمج في `main` بعد).
- لا تستنتج حالة التطوير المحلي أو الفروع غير المدمجة من ملفات Markdown المنشورة في `main`.

### D. Parallel Work Boundary
- قد تكون مسارات مثل `frontend/` قيد تطوير متوازٍ خارج `main` (على فروع غير مدمجة أو محلياً).
- عند الحاجة إلى معرفة العمل المنشور الجاري، يجب تنفيذ `git fetch origin --prune` أولاً وفحص `git branch -r` و`Pull Requests` المفتوحة ذات الصلة.
- لا تُفسّر عدم وجود فرع بعيد أو `PR` مفتوح على أنه دليل على عدم وجود عمل محلي غير مدفوع.
- إذا ظهر احتمال تداخل بين المهمة الحالية ومسار مملوك لمطور آخر أو `PR` مفتوح، أوقف التعديل وحسم التعارض قبل المتابعة.
- يُمنع على أي Agent بدء أو تعديل مسار آخر أو شريحة لاحقة ما لم يتضمن البرومبت الحالي تفويضاً صريحاً ومستقلاً بذلك.
- لا يُستنتج التفويض أبداً من وجود مهمة في `PROJECT_ROADMAP.md` أو من جاهزية مستند أو من اكتمال مرحلة أو من دمج `PR` سابق.

### E. Post-Merge Documentation
- أي وثيقة يتم تعديلها ضمن `PR` يجب أن تصف الحالة التي ستكون صحيحة **بعد** دمج ذلك الـ `PR`.
- يُمنع وضع عبارة داخل `PR` مثل: «الخطوة التالية مراجعة واعتماد ودمج هذا الـ PR».
- لا تسجّل `Merge Commit SHA` لعملية دمج لم تحدث بعد، ولا تخمّن أو تكتب رقم الـ `PR` الحالي داخل الوثائق المعدّلة قبل إنشائه فعلياً على GitHub.
- لا تفترض أن الـ `PR` سيُدمج قبل حدوث الدمج فعلياً.

### F. Frozen & Historical Assets
- تظل جميع الأصول المجمدة والمحمية ببصمات `SHA-256` (`13` ملف توثيق + `8` ملفات برمجية وترحيلات) خارج نطاق التعديل دون موافقة معمارية مستقلة وصريحة.
- لا تُعدَّل الوثائق التاريخية أو حزم التسليم المؤرخة (مثل حزمة `frontend/` `v1.1`) لمجرد تقدم `main`.
- عند اكتشاف تناقض بين أصل مجمد أو تاريخي ووثيقة نشطة، سجّل التناقض في التقرير دون المساس بالأصل المجمد أو التاريخي.
