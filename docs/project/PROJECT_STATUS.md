# وثيقة الحالة الفعلية لمشروع ORDURA (Project Status)
> **تقرير الحالة الهندسية والتشغيلية المحدثة**  
> **تاريخ التحديث الأخير:** 2026-11-12 | **بيئة الفحص:** Windows 11 / Local Bare-Metal / Python 3.13.1 / PostgreSQL 18.4

---

## 1. بطاقة الحالة العامة (Engineering Dashboard)

| المؤشر | القيمة الفعلية | الحالة (Status) |
| :--- | :--- | :---: |
| **المرحلة الحالية** | المرحلة 1: الهوية والمستأجرين والأمان (Phase 1) | `In Progress (Slice 1.1 & 1.2 Complete)` |
| **حالة الاختبارات الآلية** | 13 اختباراً ناجحاً من أصل 13 (100% Pass) | `Implemented (Passing)` |
| **خادم الـ API (FastAPI)** | مسارات `/health` و `/api/v1/health` جاهزة ومختبرة | `Implemented` |
| **قاعدة البيانات (PostgreSQL 18.4)** | متصلة ومرحّلة بنجاح (`DB Connected: True, Details: connected`) | `Implemented (Active)` |
| **الجداول الموجودة في قاعدة البيانات** | **9 جداول** (الجداول الـ 8 للمرحلة الأولى + `alembic_version`) مع تفعيل RLS | `Implemented (Migrated)` |
| **ترحيلات Alembic (Migrations)** | تم تطبيق واختبار دورة الترحيل والتراجع لملف `001_initial_phase1_schema.py` بنجاح | `Implemented (Verified)` |
| **حالة نماذج المرحلة 1** | تم بناء واختبار كافة النماذج الثمانية في `backend/app/models/` | `Implemented (Tested)` |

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

- **الحالة العامة:** `In Progress` (تم إنجاز الشريحتين 1.1 و 1.2 بالكامل بنجاح).
- **المهام والشرائح التنفيذية:**
  1. **[Implemented] الشريحة 1.1 (Slice 1.1 — Domain Models):** كتابة وتوحيد كافة نماذج SQLAlchemy 2.0 الثمانية في `backend/app/models/` وتغطيتها باختبارات فحص هيكلية في `tests/test_models_structure.py` بنجاح 100%.
  2. **[Implemented] الشريحة 1.2 (Slice 1.2 — Migration 001):** توليد ملف ترحيل Alembic الأول ومراجعته وتنفيذ دورة الترحيل الكاملة (`upgrade head` -> `downgrade base` -> `upgrade head`) واختبارها بنجاح.
  3. **[Next] الشريحة 1.3 (Slice 1.3 — RLS Verification Tests & Tenant Context):** كتابة اختبارات تكاملية لسياسات PostgreSQL RLS والتأكد من وضع Fail-Closed عبر دور `ordura_app`، وبناء الـ Dependency / Middleware لحقن `ordura.current_tenant_id`.
  4. **[Not Started] الشريحة 1.4 (Slice 1.4 — Auth & API Endpoints):** مسارات المصادقة بـ JWT وإدارة الفروع واختبارات الأمان الآلية للعزل.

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

* **الوضع الحالي:** تم الانتهاء بنجاح من **الشريحة 1.1 والشريحة 1.2 (Slice 1.1 & Slice 1.2)**:
  - بناء كافة نماذج SQLAlchemy 2.0 الثمانية داخل `backend/app/models/` مطابقة لجميع القيود المركبة والشروط الأمنية.
  - كتابة واجتياز اختبارات الهيكل البرمجية بنسبة 100% في `tests/test_models_structure.py` (إجمالي الاختبارات: 13/13).
  - إنشاء وتعديل ملف الترحيل الأول `alembic/versions/2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py` بدقة، وتنفيذ دورة الترحيل الكاملة بنجاح (`upgrade head` -> `downgrade base` -> `upgrade head`).
  - التحقق البرمجي التام من حالة قاعدة البيانات `ordura_dev` (9 جداول، 6 جداول مفعلة عليها سياسات RLS ومفروضة إجبارياً، الدور `ordura_app` غير المميز نشط، ومحفز منع تعديل سجل التدقيق نشط).

---

## 8. الخطوة التالية المقترحة (Immediate Next Step)

* **الانتقال إلى الشريحة 1.3 (Slice 1.3: RLS Verification Tests & Tenant Context Middleware):**
  - كتابة اختبارات تكاملية آلية لـ PostgreSQL RLS باستخدام اتصال دور `ordura_app` للتحقق من:
    1. وضع Fail-Closed: إرجاع 0 صفوف عند غياب `ordura.current_tenant_id`.
    2. عزل المستأجرين: مستأجر A لا يستطيع قراءة أو تعديل بيانات مستأجر B.
    3. استثناء مسار الدخول: فحص صلاحية الوصول لجدول `users` عند حقن `ordura.auth_email`.
    4. استثناء مطابقة متاجـر الـ Webhook: فحص صلاحية الوصول لجدول `branch_partner_mappings` عند حقن `ordura.current_partner_id`.
    5. منع تعديل أو حذف سجلات التدقيق الأمني (`Append-Only` Trigger).
  - بناء Session Dependency في `backend/app/core/database.py` لحقن متغيرات الجلسة في المعاملات تلقائياً.

