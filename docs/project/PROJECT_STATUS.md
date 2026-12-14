# وثيقة الحالة الفعلية لمشروع ORDURA (Project Status)
> **تقرير الحالة الهندسية والتشغيلية المحدثة**  
> **تاريخ التحديث الأخير:** 2026-11-28 | **بيئة الفحص:** Windows 11 / Local Bare-Metal / Python 3.13.1 / PostgreSQL 18.4

---

## 1. بطاقة الحالة العامة (Engineering Dashboard)

| المؤشر | القيمة الفعلية | الحالة (Status) |
| :--- | :--- | :---: |
| **المرحلة الحالية** | المرحلة 1: الهوية والمستأجرين والأمان (Phase 1) | `In Progress (Slice 1.1 - 1.4 Complete)` |
| **حالة الاختبارات الآلية** | 33 اختباراً ناجحاً من أصل 33 (100% Pass) | `Implemented (Passing)` |
| **خادم الـ API (FastAPI)** | مسارات `/health`, `/api/v1/health`, ومسارات المصادقة `/api/v1/auth/*` جاهزة ومختبرة | `Implemented` |
| **قاعدة البيانات (PostgreSQL 18.4)** | متصلة ومرحّلة بنجاح (`DB Connected: True, Details: connected`) | `Implemented (Active)` |
| **الجداول الموجودة في قاعدة البيانات** | **9 جداول** (الجداول الـ 8 للمرحلة الأولى + `alembic_version`) مع تفعيل RLS | `Implemented (Migrated)` |
| **ترحيلات Alembic (Migrations)** | تم تطبيق واختبار دورة الترحيل والتراجع لملف `001_initial_phase1_schema.py` بنجاح | `Implemented (Verified)` |
| **حالة نماذج المرحلة 1** | تم بناء واختبار كافة النماذج الثمانية في `backend/app/models/` | `Implemented (Tested)` |
| **معمارية الـ Backend (`v0.1.2`) و`ADR-006`** | اعتماد المرجع الرسمي للوحدات وطابور PostgreSQL الدائم وكيان `Integration` المؤسسي | `Approved (Ready for ERD)` |

---

## 2. مصفوفة تصنيف حالات النظام والقرارات

نعتمد تصنيفاً صريحاً خماسياً لتحديد وضع كل مكوّن أو قرار بدقة تامة:
* **`Implemented` (منفّذ):** كود مكتوب، موجود على القرص، ومجتاز للاختبارات الآلية.
* **`Approved` (معتمد):** قرار معماري أو تصميم تم حسمه وتوثيقه رسمياً في سجلات ADR.
* **`Proposed` (مقترح):** مقترح مدروس ومفصل قيد انتظار المراجعة والاعتماد.
* **`Pending` (معلّق):** مسألة تقنية مفتوحة للنقاش لم تُحسم بعد ومجدولة لمرحلة لاحقة.
* **`Not Started` (لم يبدأ):** مهمة أو ميزة مجدولة في خارطة الطريق ولكن لم يُكتب كودها بعد.

---

## 3. ما تم إنجازه فعلياً في المرحلة 0 (Phase 0 — Implemented)

1. **إعداد بيئة العمل المباشرة (Direct Local Environment):**
   - بيئة بايثون الافتراضية نشطة على مسار `D:\Projects\Ordura\venv` بإصدار Python `3.13.1`.
   - تثبيت كافة المتطلبات الأساسية في [`requirements.txt`](file:///d:/Projects/Ordura/requirements.txt): FastAPI 0.115+, Uvicorn 0.32+, SQLAlchemy 2.0.36+, asyncpg 0.30+, Alembic 1.14+, Pydantic 2.10+, httpx 0.28+, pytest 8.3+.
2. **نواة التطبيق البرمجية (Application Core):**
   - [`backend/app/main.py`](file:///d:/Projects/Ordura/backend/app/main.py): مصنع التطبيق مع دورة حياة غير متزامنة تقطع اتصالات المحرك بنظافة عند الإغلاق (`await engine.dispose()`).
   - [`backend/app/core/config.py`](file:///d:/Projects/Ordura/backend/app/core/config.py): قراءة آمنة لمتغيرات البيئة وبناء رابط `asyncpg` مشفر تلقائياً.
   - [`backend/app/core/database.py`](file:///d:/Projects/Ordura/backend/app/core/database.py): المحرك غير المتزامن ومولد الجلسات ودالة فحص الاتصال الخفيف `check_db_connection()`.
   - [`backend/app/api/v1/health.py`](file:///d:/Projects/Ordura/backend/app/api/v1/health.py): مسار فحص الجاهزية الشامل للتطبيق وقاعدة البيانات.
3. **التهيئة غير المتزامنة لـ Alembic:**
   - ضبط [`alembic/env.py`](file:///d:/Projects/Ordura/alembic/env.py) ليعمل بالبرمجة غير المتزامنة (`run_async_migrations`) ويرتبط تلقائياً بـ `Base.metadata`.
4. **جناح الاختبارات وفحص الصحة الآلي:**
   - تهيئة [`tests/conftest.py`](file:///d:/Projects/Ordura/tests/conftest.py) بعميل `httpx.AsyncClient` وناقل ASGI.
   - نجاح كافة اختبارات [`tests/test_health.py`](file:///d:/Projects/Ordura/tests/test_health.py) بمعدل 4/4:
     - فحص مسار الصحة الجذري `/health`.
     - فحص مسار الصحة ذي الإصدار `/api/v1/health`.
     - فحص صحة تكوينات النظام والإعدادات الافتراضية.
     - فحص دالة الاستعلام الخفيف من قاعدة البيانات `SELECT 1`.
5. **تأسيس وثائق المشروع وتسليم الوكلاء:**
   - إنشاء دليل وكلاء الذكاء الاصطناعي [`AGENTS.md`](file:///d:/Projects/Ordura/AGENTS.md) في جذر المستودع.
   - إنشاء حزمة وثائق تسليم المشروع والتعاون في `docs/project/`.
   - تحديث استبعادات [`.gitignore`](file:///d:/Projects/Ordura/.gitignore) لحماية الملفات المؤقتة والتجريبية.

---

## 4. الملفات والجداول الموجودة فعلياً على القرص وقاعدة البيانات

### أ. فحص قاعدة البيانات (`ordura_dev`):
- المحرك: PostgreSQL `18.4` محلياً.
- الاستعلام: `SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'`.
- النتيجة: **9 جداول مرحلة بنجاح** (`alembic_version`, `branch_partner_mappings`, `branches`, `delivery_partners`, `partner_api_credentials`, `security_audit_logs`, `tenants`, `user_branch_assignments`, `users`).
- RLS: مفعل ومفروض إجبارياً على الجداول الستة المعزولة مع 7 سياسات نشطة.
- الدور غير المميز: `ordura_app` (`NOSUPERUSER NOBYPASSRLS`) تم إنشاؤه وتكوينه ومنحه الصلاحيات.

### ب. شجرة الملفات غير المتتبعة المجهزة (Git Working Tree):
- إعدادات وبيئة: `.env`, `.env.example`, `.gitignore`, `alembic.ini`, `pytest.ini`, `requirements.txt`.
- كود التطبيق: حزمة `backend/app/` كاملة تشمل الموجهات والنواة ونماذج SQLAlchemy 2.0.
- الاختبارات: حزمة `tests/` كاملة تشمل اختبارات الصحة وفحص هيكل النماذج.
- الترحيلات: ملف الترحيل الأول المنفذ والمختبر [`alembic/versions/2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py`](file:///d:/Projects/Ordura/alembic/versions/2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py).
- الوثائق المعتمدة: مجلد `docs/` وحزمة `docs/project/` ودليل `AGENTS.md` ومواصفة المخطط الفيزيائي `docs/architecture/phase1_schema_spec.md`.

---

## 5. حالة المرحلة 1 (Phase 1 Status — In Progress)

- **الحالة العامة:** `In Progress` (تم إنجاز الشرائح 1.1، 1.2، 1.3 و 1.4 بالكامل بنجاح).
- **المهام والشرائح التنفيذية:**
  1. **[Implemented] الشريحة 1.1 (Slice 1.1 — Domain Models):** كتابة وتوحيد كافة نماذج SQLAlchemy 2.0 الثمانية في `backend/app/models/` وتغطيتها باختبارات فحص هيكلية في `tests/test_models_structure.py` بنجاح 100%.
  2. **[Implemented] الشريحة 1.2 (Slice 1.2 — Migration 001):** توليد ملف ترحيل Alembic الأول ومراجعته وتنفيذ دورة الترحيل الكاملة (`upgrade head` -> `downgrade base` -> `upgrade head`) واختبارها بنجاح.
  3. **[Implemented] الشريحة 1.3 (Slice 1.3 — Tenant Context Helper & RLS Integration Tests):** بناء وحدة إدارة سياق المستأجر `backend/app/core/rls.py` وتغطيتها بـ 8 اختبارات تكاملية على قاعدة البيانات الحقيقية في `tests/test_tenant_isolation_rls.py` بنجاح 100%.
  4. **[Implemented] الشريحة 1.4 (Slice 1.4 — Security Core, Auth Endpoints & RBAC):** تشفير `Argon2id`، رموز `PyJWT`، تشفير مفاتيح الشركاء بـ `HMAC-SHA256` مع Pepper خارجي، مسارات المصادقة `/api/v1/auth/*`، وحل معضلة الدخول برمجياً، واختبارات الأمان والـ RBAC بنجاح 100% في `tests/test_security_and_auth.py`.
  5. **[Next] الشريحة 1.5 (Slice 1.5 — Tenant, Branch & User Management Endpoints):** مسارات إدارة الفروع والمستأجرين والمستخدمين، وإسناد المشرفين، ومطابقة الشركاء (`branch_partner_mappings`).

---

## 6. مصفوفة القرارات المعتمدة والمعلقة (Decisions Matrix)

### أ. القرارات المعمارية المعتمدة (Approved Decisions):
1. **[`ADR-001`](file:///d:/Projects/Ordura/docs/decisions/ADR-001-platform-scope-and-core-stack.md):** منصة تكامل بيانات وتحليلات للمطاعم وليست إدارة أساطيل؛ اعتماد Modular Monolith مع Python/FastAPI و PostgreSQL، وتطبيق نمط لقطة الأصناف (`Item Snapshot`). `[Approved]`
2. **[`ADR-002`](file:///d:/Projects/Ordura/docs/decisions/ADR-002-webhook-ingestion-and-polling-deferral.md):** استقبال البيانات عبر Webhooks فقط في MVP، مع عزل المحولات بنمط Adapter Pattern. `[Approved]`
3. **[`ADR-003`](file:///d:/Projects/Ordura/docs/decisions/ADR-003-partner-api-key-and-branch-mapping.md):** مفتاح مخصص لكل شركة، والتحقق الصارم من الفروع عبر `branch_partner_mappings` مع شرط `is_active = True`، وصلاحيات الحد الأدنى. `[Approved]`
4. **[`ADR-004`](file:///d:/Projects/Ordura/docs/decisions/ADR-004-out-of-order-events-and-state-resolution.md):** سجل تدقيق تراكمي للأحداث، وفصل الطوابع الزمنية المستقلة، وقيد فريد لـ `external_event_id`، ومنع ارتداد الحالة الحالية، وإعادة `NULL` للمدد غير المتاحة. `[Approved]`
5. **[`ADR-005`](file:///d:/Projects/Ordura/docs/decisions/ADR-005-direct-indexed-analytics-queries.md):** استعلامات تحليلية مباشرة مفهرسة في MVP، وتأجيل جداول التجميع المسبق إلى حين ثبوت الحاجة بقياسات واقعية. `[Approved]`
6. **القرارات التكميلية المعتمدة في بنية المرحلة 1:**
   - **Composite Foreign Keys:** إلزامية حماية علاقات المستخدمين والفروع بمفتاح مركب لمنع إسناد مستخدم لفرع مطعم آخر. `[Approved]`
   - **MVP Branch Mapping Constraint:** فرع واحد نشط فقط لكل مطعم ولكل شركة توصيل في النسخة الأولى. `[Approved]`
   - **Store ID Reusability Ban:** حظر إعادة استخدام `external_store_id` لنفس الشركة نهائياً حتى بعد تعطيل الربط. `[Approved]`
   - **Partner Key Pepper:** تجزئة مفاتيح الشركاء بـ `HMAC-SHA256` مع Pepper خارجي وحقل `pepper_version`. `[Approved]`
   - **Fail-Closed RLS:** حظر الوصول تماماً عند غياب Tenant Context، ومنع حساب التطبيق من امتلاك `BYPASSRLS`. `[Approved]`
   - **Global Email Uniqueness:** فرض فرادة البريد الإلكتروني على مستوى المنصة بالكامل عبر فهرس غير حساس لحالة الأحرف `UNIQUE(LOWER(email))`. `[Approved]`
   - **Security Audit Logs:** إنشاء جدول مبسط وتراكمي غير قابل للتعديل أو الحذف (`Append-Only`) باسم `security_audit_logs` في PostgreSQL لتسجيل الأحداث الأمنية والإدارية الحساسة. `[Approved]`

7. **اعتماد مرجعية معمارية الـ Backend والمرحلة الثانية (`2026-11-28`):**
   - **Backend Architecture & Project Structure (`v0.1.2`):** اعتماد المرجع الرسمي للوحدات (`IAM`, `Ingestion`, `Order Core`, `Analytics`, `ML`), وتخطيط المستودع، وبروتوكول المعاملات (`T1/T1r/T2`)، وترتيب `SET LOCAL -> AU-5`، وضمان `T45`. `[Approved]`
   - **ADR-006 (Durable PG Queue & Tenant-Scoped Integration):** اعتماد طابور المهام الدائم في PostgreSQL (`FOR UPDATE SKIP LOCKED`) وعملية العامل المستقلة بدلاً من `FastAPI BackgroundTasks`، وتحديث `ADR-003` لكيان `Integration` المرتبط بالمؤسسة (`tenant_id + source_id`) مع فصل الملكية المنطقية عن `SourceStatusMapping / SourceConfig`. `[Approved]`

### ب. القرارات المعلقة المفتوحة للنقاش (Pending Decisions):
وفقاً لسجل [`docs/decisions/open_decisions.md`](file:///d:/Projects/Ordura/docs/decisions/open_decisions.md)، تقتصر المسائل المعلقة حالياً على مرحلتي الاستيعاب والتحليلات اللاحقتين:

1. **بروتوكول توقيع الـ Webhook الموحد (Webhook Signature Protocol):**
   - *الخيارات:* توقيع مرن لكل شركة في إعدادات محولها، أم مواصفات توقيع قياسية خاصة بـ ORDURA.
   - *الحالة:* `Pending` (مجدول للحسم في المرحلة 2 — بوابة الاستيعاب).
2. **صيغ تصدير التقارير في لوحة المطعم (Reporting Export Formats):**
   - *الخيارات:* تحديد صيغ التصدير المدعومة (CSV / Excel / PDF).
   - *الحالة:* `Pending` (مجدول للحسم في المرحلة 4 — وحدة التحليلات).

---

## 7. آخر نقطة توقف (Last Stopping Point)

* **الوضع الحالي:** تم الانتهاء بنجاح من **الشرائح 1.1، 1.2، 1.3 و 1.4 (Slice 1.1 to Slice 1.4)**:
  - بناء وتثبيت نماذج المرحلة الأولى وملف ترحيل Alembic الأول مع سياسات RLS.
  - تطبيق واختبار مساعد سياق المستأجر `backend/app/core/rls.py`.
  - بناء وحدة الأمان `backend/app/core/security.py` وفق مواصفات `Argon2id` و `PyJWT` وتشفير `HMAC-SHA256` مع Pepper خارجي لمفاتيح الشركاء.
  - بناء مسارات المصادقة `/api/v1/auth/login`, `/api/v1/auth/refresh`, `/api/v1/auth/me` مع تسجيل أحداث التدقيق في `security_audit_logs`.
  - اجتياز جناح الاختبارات الآلية الشامل بنسبة 100% (33 اختباراً ناجحاً من أصل 33).
  - بقاء قاعدة البيانات خالية تماماً من البيانات الاختبارية (0 صفوف).
* **التحديث المعماري الرسمي (`2026-11-28`):**
  - اعتماد وثيقة [`ORDURA – Backend Architecture & Project Structure v0.1.md`](../architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md) (`v0.1.2`) رسمياً (`Approved`).
  - توثيق واعتماد [`ADR-006`](../decisions/ADR-006-durable-pg-queue-and-tenant-integration.md) وفهرسة الوثائق المعمارية المعتمدة في [`docs/README.md`](../README.md).

---

## 8. الخطوة التالية المقترحة (Immediate Next Step)

* **المسار المعماري التالي (Phase 2 Design Gate):**
  - بدء تصميم **ERD** التفصيلي للمرحلة الثانية (كيان `Integration`، `SourceStatusMapping / SourceConfig`، جداول الاستقبال والطابور الدائم، أدوار العامل الثلاثة، وواجهة `Order Core` الضيقة وفق `T45`) ثم عقود **API Contracts** استناداً إلى `ORDURA_Ingestion_Pipeline_v0.3.1.1.docx` و`Backend Architecture v0.1.2`.
* **المسار البرمجي التالي للمرحلة 1 (Slice 1.5: Tenant, Branch & User Management Endpoints):**
  - بناء مسارات إدارة الفروع والمستأجرين والمستخدمين:
    - مسارات إدارة الفروع `/api/v1/branches` للمطعم (إنشاء، عرض، تحديث معزولة بـ RLS).
    - مسارات إدارة مستخدمي المطعم ومشرفي الفروع `/api/v1/users`.
    - مسار إسناد المشرفين للفروع `/api/v1/branches/{branch_id}/assignments` (محمي بالقيود المركبة).
    - مسارات إدارة مطابقة الشركاء والفروع `/api/v1/branches/{branch_id}/partner-mappings` (محمية بضوابط الفرع النشط الواحد وحظر تكرار معرف المتجر، مع مراعاة خطة الترحيل المتدرج لاحقاً إلى نموذج `Integration` في المرحلة 2).
  - كتابة اختبارات تكاملية شاملة لتغطية المسارات عبر `httpx.AsyncClient`.

