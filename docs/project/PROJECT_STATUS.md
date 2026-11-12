# وثيقة الحالة الفعلية لمشروع ORDURA (Project Status)
> **تقرير الحالة الهندسية والتشغيلية المحدثة**  
> **تاريخ التحديث الأخير:** 2026-11-12 | **بيئة الفحص:** Windows 11 / Local Bare-Metal / Python 3.13.1 / PostgreSQL 18.4

---

## 1. بطاقة الحالة العامة (Engineering Dashboard)

| المؤشر | القيمة الفعلية | الحالة (Status) |
| :--- | :--- | :---: |
| **المرحلة الحالية** | الانتقال من Phase 0 إلى Phase 1 | `In Progress (Handoff Ready)` |
| **حالة الاختبارات الآلية** | 4 اختبارات ناجحة من أصل 4 (100% Pass) | `Implemented (Passing)` |
| **خادم الـ API (FastAPI)** | مسارات `/health` و `/api/v1/health` جاهزة ومختبرة | `Implemented` |
| **قاعدة البيانات (PostgreSQL 18.4)** | متصلة بنجاح (`DB Connected: True, Details: connected`) | `Implemented (Active)` |
| **الجداول الموجودة في قاعدة البيانات** | **0 جداول** (المخطط `public` فارغ تماماً حتى الآن) | `Not Started` |
| **ترحيلات Alembic (Migrations)** | ملفات الترحيل: 0 (`alembic/versions/.gitkeep` فقط) | `Not Started` |
| **حالة نماذج المرحلة 1** | محددة معمارياً ومفاهيمياً، ولم تُكتب نماذج الكود بعد | `Planned / Not Started` |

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
- النتيجة: **`[]` — لا توجد أي جداول حالياً**.

### ب. شجرة الملفات غير المتتبعة المجهزة (Git Working Tree):
- إعدادات وبيئة: `.env`, `.env.example`, `.gitignore`, `alembic.ini`, `pytest.ini`, `requirements.txt`.
- كود التطبيق: حزمة `backend/app/` كاملة تشمل الموجهات والنواة.
- الاختبارات: حزمة `tests/` كاملة.
- الترحيلات: حزمة `alembic/` مع مجلد `versions/.gitkeep`.
- الوثائق المعتمدة: مجلد `docs/` وحزمة `docs/project/` ودليل `AGENTS.md`.

---

## 5. حالة المرحلة 1 (Phase 1 Status — Planned / Not Started)

- **الحالة:** `Planned / Not Started` (مخططة وجاهزة للتنفيذ ولم يُكتب كودها بعد).
- **المهام المستهدفة في المرحلة 1:**
  1. كتابة نماذج SQLAlchemy لكيانات: المطاعم (`tenants`)، الفروع (`branches`)، الشركاء (`delivery_partners`)، مفاتيح الاعتماد (`partner_api_credentials`)، وجدول الربط (`branch_partner_mappings`).
  2. إنشاء نماذج المستخدمين والصلاحيات (`users`, `user_branch_assignments`) مع تطبيق **Composite Foreign Keys** `(tenant_id, branch_id)`.
  3. توليد وتطبيق ترحيل Alembic الأول (`001_initial_phase1_schema.py`).
  4. تفعيل سياسات PostgreSQL RLS مع اشتراط وضع الحظر التلقائي (Fail-Closed).
  5. مسارات الـ API لتسجيل الدخول بـ JWT وإدارة الفروع ومطابقة الشركاء واختبارات الأمان والعزل.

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

* **الوضع الحالي:** تم حسم كافة قرارات المرحلة 1 المعمارية والأمنية بنجاح، وتثبيت خط الأساس في Git على فرع `main`، وإعداد وثيقة المواصفات الفيزيائية لقاعدة بيانات المرحلة الأولى (`phase1_schema_spec.md`).
* لم يتم إنشاء أي نماذج SQLAlchemy بعد، ولم يتم توليد أو تنفيذ أي migration.

---

## 8. الخطوة التالية المقترحة (Immediate Next Step)

1. **المراجعة والاعتماد النهائي لوثيقة التصميم الفيزيائي لقاعدة البيانات:**
   - مراجعة وثيقة [`docs/architecture/phase1_schema_spec.md`](file:///d:/Projects/Ordura/docs/architecture/phase1_schema_spec.md).
2. **بدء الشريحة الأولى من المرحلة 1 (Slice 1.1: Models & Migration 001):**
   - كتابة كود نماذج SQLAlchemy 2.0 للمرحلة الأولى في `backend/app/models/`.
   - توليد ومراجعة ملف ترحيل Alembic الأول وتطبيقه بعد الموافقة الصريحة.

