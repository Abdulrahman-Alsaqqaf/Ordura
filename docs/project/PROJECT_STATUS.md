# وثيقة الحالة الفعلية لمشروع ORDURA (Project Status)
> **تقرير الحالة الهندسية والتشغيلية المحدثة**  
> **تاريخ التحديث الأخير:** 2026-12-11 | **بيئة الفحص:** Windows 11 / Local Bare-Metal / Python 3.13 / PostgreSQL 18.4 (Isolated `127.0.0.1:15432 / ordura_test`)

---

## 1. بطاقة الحالة العامة (Engineering Dashboard)

| المؤشر | القيمة الفعلية | الحالة (Status) |
| :--- | :--- | :---: |
| **المرحلة الحالية** | **Phase 2 – Backend Core & Order Processing** (الشرائح `Slice 1–4` مغلقة ومعتمدة؛ `Slice 5` مخططة فقط) | `In Progress (Slices 1–4 Closed)` |
| **المرحلة السابقة** | **Phase 1 – Database Foundation** (تأسيس قاعدة البيانات والأدوار والعزل وحراس `F-08..F-14`) | `Completed (Approved)` |
| **حالة معايير القبول (`AC-DB-01 .. AC-DB-12`)** | جميع المعايير الاثني عشر ومعايير `F-14` مستوفاة ومثبتة بأدلة مصدرية واختبارية | `Implemented (Verified)` |
| **حالة الاختبارات الآلية (`180` حالة / `12` وحدة)** | `77/77` Offline · `9/9` PoC مستقل · `49/49` F-14 · `172 passed, 3 expected skipped` توافق حي · `5/5` Slice 4 تاريخياً (`0 failed`) | `Implemented (Passing)` |
| **خادم الـ API ومسار اتصال التطبيق (`F-14`)** | `/health`, `/api/v1/health`, `/api/v1/auth/*` محروسة بـ `APP_DATABASE_URL` المباشر (`ordura_app`) بدون fallback وبدون `SET LOCAL ROLE` | `Implemented (Hardened)` |
| **قاعدة الاختبار المعزولة (`127.0.0.1:15432 / ordura_test`)** | PostgreSQL 18.4 أُعيدت إلى حالة `REV_004` (`9c0d1e2f3a04`) النظيفة (`20` جدولاً فارغاً) بعد آخر تحقق حي لـ Slice 4، والخادم المعزول متوقف (`ordura_dev:5432` لم تُلمس) | `Verified (Isolated)` |
| **الجداول المطبّقة على `ordura_test`** | **`20` جدولاً تطبيقياً** بعد `Migration 004` (`18` من Phase 1 + `order_content_revisions` + `order_content_revision_items`) إضافةً إلى `alembic_version`؛ الحالة النظيفة `REV_004` بلا صفوف (Phase 1 وحده كان `18` جدولاً تطبيقياً عند `003`) | `Implemented (Migrated)` |
| **سياسات العزل (`RLS`) والأدوار الـ 7** | `ENABLE + FORCE RLS` على جميع الجداول التطبيقية (`18` في Phase 1 ثم `20` بعد `Migration 004`)، وتجميد `partner_api_credentials` (`0` سياسات، `GRANT = NONE`)، وفصل 7 أدوار عبر `Bootstrap Path A` | `Implemented (Verified)` |
| **ترحيلات Alembic (Migrations)** | السلسلة الخطية `001 (314d8a6057e6) → 002 (7a8b9c0d1e02) → 003 (8b9c0d1e2f03) → 004 (9c0d1e2f3a04)` بحارس `ordura_migrator` (`F-08`/`F-09`) | `Implemented (Verified)` |
| **حالة Phase 2 (`Slice 1–4`)** | Slice 1: `0ca8f06` · Slice 2: `8106878` · Slice 3: `7346901` · Slice 4: `cfd6283` (انظر القسم `5-A`) | `Implemented (Verified & Committed Locally)` |
| **اختبارات Slice 4** | Offline `184/184` (مصفوفة الانحدار الكاملة) · Live `6/6` · `I2 Live Rollback Probe` ناجح في `TP`/`TF`/`Reaper` · الثوابت `I1/I2/I3/I5` دون مخالفات | `Implemented (Passing)` |
| **حالة نماذج المرحلة 1 (`SQLAlchemy 2.0`)** | بناء وتوحيد كافة النماذج الـ **`18`** في `backend/app/models/` (`8` أصلية + `10` جديدة لـ `Integration`, `Ingestion`, `Order Core`) | `Implemented (Tested)` |
| **الخطوة التالية المخططة** | **`Phase 2 – Slice 5`** (تخطيط ومراجعة مستقلة أولاً؛ لم يبدأ أي تنفيذ) | `Not Started` |

---

## 2. مصفوفة تصنيف حالات النظام والقرارات

نعتمد تصنيفاً صريحاً خماسياً لتحديد وضع كل مكوّن أو قرار بدقة تامة:
* **`Implemented` (منفّذ):** كود مكتوب، موجود على القرص، ومجتاز للاختبارات الآلية.
* **`Approved` (معتمد):** قرار معماري أو تصميم أو بوابة مرحلة تم حسمها واعتمادها رسمياً.
* **`Proposed` (مقترح):** مقترح مدروس ومفصل قيد انتظار المراجعة والاعتماد.
* **`Pending` (معلّق):** مسألة تقنية مفتوحة للنقاش لم تُحسم بعد ومجدولة لمرحلة لاحقة.
* **`Not Started` (لم يبدأ):** مهمة أو ميزة مجدولة في خارطة الطريق ولكن لم يُكتب كودها بعد.

---

## 3. ما تم إنجازه فعلياً في المرحلة 0 (Phase 0 — Implemented)

1. **إعداد بيئة العمل المباشرة (Direct Local Environment):**
   - بيئة بايثون الافتراضية المحلية مع PostgreSQL `18.4` وتثبيت المتطلبات في `requirements.txt` (FastAPI, Uvicorn, SQLAlchemy 2.0, asyncpg, Alembic, Pydantic, httpx, pytest).
2. **نواة التطبيق البرمجية (Application Core):**
   - `backend/app/main.py`: مصنع التطبيق ودورة الحياة (`await engine.dispose()`).
   - `backend/app/core/config.py` و`backend/app/core/database.py` و`backend/app/api/v1/health.py`.
3. **التهيئة غير المتزامنة لـ Alembic وحزمة الاختبارات الأساسية:**
   - ضبط `alembic/env.py` و`tests/conftest.py` و`tests/test_health.py` وتأسيس `AGENTS.md` ووثائق `docs/project/` و`.gitignore`.
4. **بوابة المرحلة 0.5 (`Phase 0.5 PoC Gate`):**
   - إضافة حارس العزل `tests/db_guard.py` (المنفذ المعزول `15432` وحظر `5432` و`ordura_dev`) وحزمة PoC في `tests/poc/test_phase05_poc_gate.py`.

---

## 4. المخرجات الفعلية على القرص وقاعدة الاختبار المعزولة (`Phase 1 – Database Foundation`)

### أ. حالة قاعدة الاختبار المعزولة (`127.0.0.1:15432 / ordura_test`) وحدود الإثبات
- **المحرك والبيئة:** مثيل PostgreSQL `18.4` معزول على `127.0.0.1:15432` (تم التحقق منه ثم إيقافه بنجاح).
- **عدم المساس بقاعدة التطوير:** لم يُفتح أي اتصال بالمنفذ `5432` أو بقاعدة `ordura_dev`، ولم تُجرَ عليها أي ترحيلات أو تعديلات.
- **الإصدار والجداول:** `alembic_version = 8b9c0d1e2f03` (`Migration 003`)؛ **`18` جدولاً تطبيقياً** إضافةً إلى `alembic_version` (**`19` جدولاً** في `public`):
  - الجداول الـ `8` الأصلية (محدّثة لعقد `003`): `tenants`, `branches`, `users`, `user_branch_assignments`, `delivery_partners`, `partner_api_credentials`, `branch_partner_mappings`, `security_audit_logs`.
  - الجداول الـ `10` الجديدة: `integrations`, `source_status_mapping_versions`, `source_status_mapping_entries`, `source_configs`, `raw_events`, `processing_jobs`, `job_attempt_history`, `orders`, `order_items`, `order_status_history`.
- **العزل والتجميد والأدوار:**
  - `ENABLE + FORCE RLS` مفعّل على جميع الجداول التطبيقية الـ `18`.
  - تجميد جدول `partner_api_credentials` دون حذف (`B-1` / `AC-DB-10`): `ENABLE + FORCE RLS` مع **`0` سياسات** و**`GRANT = NONE`** لـ `PUBLIC` وجميع الأدوار الستة غير المالكة.
  - الأدوار الـ `7` المفصولة عبر `scripts/bootstrap_db_roles.py` (`Path A`): `ordura_migrator`, `ordura_definer_order_core`, `ordura_definer_releaser`, `ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply` (مع عضويتين فقط مصرح بهما في `pg_auth_members`: `ordura_definer_* -> ordura_migrator` بوضع `INHERIT FALSE, SET TRUE, ADMIN FALSE`).
- **الحالة التشغيلية لبيانات `ordura_test`:** أُبقيت قاعدة `ordura_test` كما هي بقرار المطور دون `Reset` أو `Bootstrap` أو حذف للصفوف الاختبارية الاصطناعية (`uuid4`) الناتجة عن جولات التوافق الأخيرة.

### ب. المكونات البرمجية والترحيلات والسكربتات المكتملة في Phase 1
- **النماذج (`backend/app/models/`):** تسجيل كامل للنماذج الـ `18` في `__init__.py`، شاملةً الملفات الجديدة `partner_integration.py` و`ingestion_models.py` و`order_models.py` وتحديثات `branch_partner_mapping.py` و`tenant.py` و`branch.py` و`delivery_partner.py` و`partner_api_credential.py` (`B-1`, `B-2`, `B-3`, `D17`, `passive_deletes=True`).
- **نواة الاتصال والأمان (`backend/app/core/`):**
  - `config.py`: روابط الأدوار المنفصلة الخمسة من متغيرات البيئة فقط، ومهلات العمال (`LK-6`/`LK-8`)، وإزالة fallback من `app_async_database_url` وإضافة `validate_app_database_url()` و`resolve_app_database_url()` (`F-14`).
  - `database.py`: القنوات الأربع المعزولة (`ordura_app` + مصانع وجلسات `ordura_worker_queue`/`parse`/`apply` + `heartbeat_autocommit_engine`)، مع `_FailClosedAppEngineProxy` و`_FailClosedAppSessionFactory` وفحص حي على مستمعَي Pool (`connect` و`checkout`) و`check_db_connection()` لـ `(session_user, current_user, rolsuper, rolbypassrls)` (`F-14`).
  - `rls.py`: إدارة سياق المعاملة (`is_local = true` و`ordura.active_attempt_token` لـ `LK-2`)، وفحص `session_user` و`current_user` معاً وإزالة `SET LOCAL ROLE` نهائياً من `switch_to_app_role()` (`F-14`).
- **سلسلة الترحيلات (`alembic/`):**
  - `alembic/env.py`: حارس `F-08` المغلق الفشل (`ALEMBIC_DATABASE_URL` بدور `ordura_migrator` فقط، `session_user == current_user == 'ordura_migrator'`, `transaction_per_migration=True`).
  - `001 (314d8a6057e6)` ← **`002 (7a8b9c0d1e02)`** (`002_mvp_expand_schema_and_security.py` مع `10` جداول و`11` مشغّلاً و`4` دوال `SECURITY DEFINER` ذرية و`T45` وحارس `F-09` و`F-11`) ← **`003 (8b9c0d1e2f03)`** (`003_bpm_backfill_validate_contract.py` مع Backfill حتمي `0/1/>1` و`Validate` و`Contract` وحارس `F-09` و`F-13`).
- **سكربتات التشغيل والفحص (`scripts/`):**
  - `scripts/bootstrap_db_roles.py` (`Path A` لتهيئة الأدوار الـ 7 والملكية مع تحقق ذاتي مغلق الفشل).
  - `scripts/inspect_bpm_backfill.py` (فحص `BEGIN TRANSACTION READ ONLY` لجاهزية ما قبل `003`).
- **حراس الأمان والاختبارات (`tests/`):**
  - حارس الاختبارات `tests/conftest.py` بنموذج **`Fail-Closed Default-Require`**، وقائمة السماح الصريحة على مستوى الدالة فقط (`EXPLICIT_OFFLINE_TESTS_BY_PATH` دون استثناء كامل لأي ملف أو سماح عام لـ `@pytest.mark.structural`)، وخيار (أ) لـ `tests/test_health.py`، وحارس PoC المستقل، ومتطلبات DSN الدقيقة لكل اختبار، و`Anti-Mislabeling Guard`.
  - مقارن لقطات `S1` (`tests/s1_catalog_compare.py` — `F-10`, `F-11`, `F-12`) وحزم الاختبارات الـ `12` كاملة.

---

## 5. حالة المرحلة 1 (`Phase 1 – Database Foundation: Completed (Approved)`)

- **الحالة العامة:** **`Completed (Approved)`** — أُغلقت رسمياً جميع الشرائح (`Slice 1` إلى `Slice 5`) وجميع ملاحظات وحراس الأمان **`F-01 .. F-14`** (بما فيها تصحيحات `Slice 5` الثلاثة، وإصلاح `F-14` المانع، وتحصين حارس `tests/conftest.py`).
- **ملخص الشرائح المكتملة:**
  1. **`[Implemented]` Slices 1.1–1.4 & Slice 1 (Models & Core):** نماذج SQLAlchemy الـ `18`، ونواة الأمان (`Argon2id`, `PyJWT`, `HMAC-SHA256`), ومسارات `/api/v1/auth/*`، والاتصالات المعزولة بالأدوار.
  2. **`[Implemented]` Slice 2 (Bootstrap & Migration 002):** تهيئة الأدوار الـ 7 (`Path A`) وتنفيذ توسيع المخطط والسياسات والدوال والمشغلات و`T45` وتجميد `partner_api_credentials`.
  3. **`[Implemented]` Slice 3 (Pre-003 Gate & Guards `F-08..F-12`):** بوابة ما قبل `003` وسكربت الفحص `READ ONLY` وحراس `Alembic`/`downgrade`/`S1`.
  4. **`[Implemented]` Slice 4 (Migration 003 & Clean `S1` Verification):** ترحيل `branch_partner_mappings` إلى `integration_id`، والتحقق من سيناريوهات `Backfill` الخمسة و`F-13` ودورة `003 → 002 → 001 → 002 → 003` النظيفة.
  5. **`[Implemented]` Slice 5 (AC-DB-01..12 Verification & Test Corrections):** تغطية كاملة لمعايير `AC-DB-01 .. AC-DB-12` وفصل اختبار `RLS/GRANT` (`test_08`) عن اختبار المشغلات (`test_09`).
  6. **`[Implemented]` F-14 Remediation & Test Guard Hardening:** إغلاق ثغرة fallback في `APP_DATABASE_URL`، وفحص `session_user` و`current_user` و`rolsuper` و`rolbypassrls` على Pool و`rls.py`، وإزالة `SET LOCAL ROLE`، وتحويل `tests/conftest.py` إلى `Fail-Closed Default-Require` بقائمة سماح على مستوى الدالة الأساسية.

### نتائج الاختبارات الموثقة (`180` حالة اختبارية عبر `12` وحدة — `0 failed`)
- **الاختبارات الوحدوية (Offline — مع حذف جميع DSNs ودون PostgreSQL):** **`77 / 77 PASSED`** (`test_models_structure.py`: 10، `test_db_guard.py`: 24، `test_health.py::test_settings_configuration`: 1، `test_phase1_f14_app_db_guard.py` المجموعات `A/D/G`: 42).
- **اختبار PoC المستقل (Live على `127.0.0.1:15432 / ordura_poc_test` بدون `APP_DATABASE_URL`):** **`9 / 9 PASSED`**.
- **حزمة `F-14` الكاملة (`tests/test_phase1_f14_app_db_guard.py`):** **`49 / 49 PASSED`** (`42` وحدوية + `7` حية).
- **حزمة التوافق الحية المتأثرة (`11` وحدة اختبار على `127.0.0.1:15432 / ordura_test`):** **`172 passed, 3 expected skipped, 0 failed`** (`test_db_guard`: 24، `test_health`: 4، `test_models_structure`: 10، `test_tenant_isolation_rls`: 9، `PoC`: 9، `F-08..F-12 guards`: 39، `Slice 3 gate`: 4 passed + 3 expected skipped عند `003` وفق القرار `2-A`، `Slice 5 security/RLS`: 6، `Slice 5 pipeline/T2`: 5، `F-14`: 49، `security_and_auth`: 13).
- **حزمة `Slice 4` (`tests/test_phase1_slice4_migration_003.py` — `5` اختبارات):** **`5 / 5 PASSED` تاريخياً** في جولة التحقق النظيف لـ `S1` قبل `F-14`. **ملاحظة موثّقة:** لم يُعَد تشغيل اختبارات `Slice 4` في الجولة الأخيرة التزاماً بقرار عدم إعادة دورة الترحيلات (`Decision 4-A`)، وتظل نتائجها التاريخية مدعومة بالسجلات الخام وتطابق بصمات `SHA-256` غير الممسوسة لملفات `Migration 001/002/003` و`alembic/env.py` و`s1_catalog_compare.py` و`test_phase1_slice4_migration_003.py` (كما أُثبت سلوك بوابة التفعيل/التعطيل في `test_f14_g9`).

---

## 5-A. حالة المرحلة 2 (`Phase 2 – Backend Core & Order Processing: In Progress`)

- **المرجع:** خطة `docs/planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md` (`v1.7.0-draft`، مُثبتة بـ `0446829`) وقرارات `UD-P2-01..07` و`S4-D1..S4-D4` المعتمدة.
- **الفرع:** `feat/mvp-vertical-slice` — جميع الـ Commits **محلية فقط، ولم يُنفّذ أي `git push`**.

| الشريحة | النطاق | Commit | الحالة |
| :--- | :--- | :--- | :---: |
| **Slice 1** | عقود النواة والمخططات (`exceptions`/`common`/`ingestion`)، حراس العمال، و`Migration 004` (`order_content_revisions` و`order_content_revision_items` وبوابة `T2` للاستبدال) | `0ca8f06` | `Closed (Approved)` |
| تحديث وثائقي لخطة Phase 2 | إضافة خطة Phase 2 `v1.7.0-draft` (تحديث وثائقي، **ليس Commit تنفيذ منفصلاً للشريحة**) | `0446829` | `Documentation` |
| **Slice 2** | محوّلات الشريكين A وB النقية وسجل المحوّلات المغلق عند الفشل | `8106878` | `Closed (Approved)` |
| **Slice 3** | واجهة الاستقبال `Intake API`، المرسلات الوهمية، وبذر البيانات الاصطناعية | `7346901` | `Closed (Approved)` |
| **Slice 4** | دورة حياة العامل الدائم ومعالجة `PARSE_RAW` (`lifecycle`/`parse_raw_processor`/`maintenance`/`dispatcher`/`runtime`) | `cfd62839df68504baa69d1e1a7f4a6f0730f4ba9` | `Closed (Approved)` |

### نتائج تحقق Slice 4

- **Offline:** `184/184` اختباراً فريداً مجتازاً (مصفوفة الانحدار الكاملة)، مع `F-14 G6` و`python -O`.
- **Live (PostgreSQL 18.4 المعزول على `127.0.0.1:15432 / ordura_test`):** `6/6` اختبارات حية (Stage 4-B Run 3).
- **`I2 Live Rollback Probe`:** ناجح في المسارات الثلاثة (`TP` و`TF` و`Reaper`).
- **الثوابت `I1/I2/I3/I5`:** دون مخالفات.
- **البيئة:** أُعيدت `ordura_test` إلى حالة `REV_004` النظيفة (`20` جدولاً فارغاً)، وأُوقف PostgreSQL المعزول، ولم يُلمس `5432` أو `ordura_dev`.
- **Stage 5:** Commit محلي معتمد دون `Push`.

> **حدود الإثبات:** `Slice 5` (`T2` / `APPLY_EVENT`) **مخططة كخطوة تالية فقط ولم يبدأ تنفيذها**. لا يُنفّذ مسار معالجة `APPLY_EVENT` بعد، ودورة العامل في Slice 4 تقتصر على `PARSE_RAW` (`S4-D2`).

---

## 6. مصفوفة القرارات المعتمدة والمعلقة (Decisions Matrix)

### أ. القرارات المعمارية المعتمدة (Approved Decisions)
1. **`ADR-001` .. `ADR-005`:** نطاق المنصة (`Modular Monolith`), `Webhooks` أولاً، مفاتيح الشركاء ومطابقة الفروع، سجل الأحداث التراكمي وفصل الطوابع الزمنية، والاستعلامات التحليلية المفهرسة المباشرة. `[Approved]`
2. **`ADR-006` و`Backend Architecture & Project Structure v0.1.2`:** طابور PostgreSQL الدائم (`FOR UPDATE SKIP LOCKED`)، كيان `Integration` المؤسسي، بروتوكول المعاملات (`T1/T1r/T2`)، عزل الأدوار التشغيلي الرباعي، وضمان `T45`. `[Approved]`
3. **قرارات تأسيس قاعدة البيانات (`Phase 1`):** `B-1` (تجميد `partner_api_credentials`)، `B-2` (خلو `orders` من التقييمات)، `B-3` (`menu_item_id` اختياري بلا FK)، `D17` (بلا FK على `processing_jobs.order_id` و`order_status_history.{raw_event_id, job_id}`), المفاتيح الأجنبية المركّبة، `Composite PK/FK`, `Fail-Closed RLS`, السجلات التراكمية غير القابلة للتعديل، وحراس `F-01 .. F-14`. `[Approved & Implemented]`
4. **قرارات المرحلة 2:** `UD-P2-01 .. UD-P2-07` الواردة في خطة Phase 2 (`v1.7.0-draft`) وقرارات Slice 4 (`S4-D1 .. S4-D4`: اشتقاق حالة `raw_events`، حصر المطالبة بـ `PARSE_RAW`، `IN-2`، وجدول الـ `Backoff` الثابت). `[Approved & Implemented (Slices 1–4)]`

### ب. القرارات المفتوحة والعناصر المؤجلة للمراحل القادمة (Pending / Deferred)
1. **`OD-01` (`menu_items` / `B-3`):** الأسعار والعملة والتوفر على مستوى الفروع (`Branch-Level Pricing & Availability`) ورموز `SKU`. `[Pending]`
2. **`OD-02` (`branch_partner_mappings`):** علاقة تعدد المتاجر الخارجية للفرع الواحد داخل نفس الـ `Integration` (`1:N` مقابل `1:1`). `[Pending]`
3. **`OD-03` (`branch_partner_mappings` & `ADR-003`):** نطاق حظر إعادة استخدام `external_store_id` عند تعدد التكاملات لنفس المصدر (`integration_id` مقابل `source_id` عالمياً). `[Pending]`
4. **بروتوكول توقيع الـ Webhook الموحد (Webhook Signature Protocol):** مجدول للحسم في المرحلة 2 — بوابة الاستيعاب (وفق `docs/decisions/open_decisions.md`). `[Pending]`
5. **صيغ تصدير التقارير في لوحة المطعم (Reporting Export Formats):** مجدول للحسم في المرحلة 4 — وحدة التحليلات. `[Pending]`
6. **ترحيل قاعدة التطوير المحلية (`ordura_dev:5432`) وتطبيق `Path B`:** مؤجلان وخارج نطاق إثبات المرحلة 1 المعزولة (`127.0.0.1:15432 / ordura_test`). `[Deferred]`

---

## 7. آخر نقطة توقف (Last Stopping Point)

- **الوضع الحالي (`2026-12-11`):** اكتمال واعتماد إغلاق **`Phase 2 — Slice 4`** (دورة حياة العامل الدائم ومعالجة `PARSE_RAW`) بـ Commit محلي `cfd62839df68504baa69d1e1a7f4a6f0730f4ba9` على الفرع `feat/mvp-vertical-slice`، بعد اعتماد `Stage 4-A v2` (Offline) و`Stage 4-B Run 3` (Live) و`Stage 5` (Git). وقبلها أُغلقت `Slice 1` (`0ca8f06`) و`Slice 2` (`8106878`) و`Slice 3` (`7346901`). وكان الإغلاق السابق لـ `Phase 1 – Database Foundation` في `2026-12-07` بـ Commitين (تغييرات Phase 1 ثم تحديث `PROJECT_STATUS.md`).
- **حدود الإثبات:** يغطي هذا الإغلاق مسار الاستقبال والمحوّلات ودورة حياة العامل ومعالجة `PARSE_RAW` وتحققاتها الحية على مثيل الاختبار المعزول (`127.0.0.1:15432 / ordura_test`). لا يشمل معالجة `APPLY_EVENT` / `T2` (`Slice 5`) أو مسارات `IAM CRUD` المتبقية. لم يُنفّذ `git push` لأي من الـ Commits المذكورة.

---

## 8. الخطوة التالية المعتمدة (Immediate Next Step)

- **`Phase 2 – Slice 5` (`Not Started`):** الخطوة التالية المخططة فقط (`T2` / معالجة `APPLY_EVENT`). تبدأ بمرحلة **قراءة وتخطيط ومراجعة مستقلة** بعد مراجعة هذا الإغلاق وتفويض صريح من المطور، ولا تبدأ أي تنفيذ برمجي قبل ذلك.

