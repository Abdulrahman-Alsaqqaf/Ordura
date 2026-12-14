# ORDURA – Backend Architecture & Project Structure v0.1
>
> **وثيقة التصميم الداخلي للواجهة الخلفية، حدود الوحدات، نظام المهام الدائمة، وبروتوكول معاملات قاعدة البيانات وعزل RLS**  
> **الإصدار:** `0.1.2` *(نسخة معتمدة رسمياً — Approved، بعد إغلاق الملاحظات المعمارية `F-01` إلى `F-06` والمراجعة التصحيحية النهائية لضبط ترتيب `AU-5` و`RLS`، وضمان `T45`، وفروع `T1/T1r`)*  
> **التاريخ:** 2026-11-28 | **البيئة المستهدفة:** Windows 11 Bare-Metal / Python 3.13.1 / FastAPI / SQLAlchemy 2.0 Async / PostgreSQL 18.4  
> **المرجعيات الحاكمة (مرتبة حسب الأولوية المعمارية):**  
>
> 1. **`ORDURA – Ingestion Pipeline v0.3.1.1`** (المرجع المعماري المعتمد نهائياً لاستقبال البيانات، نظام المهام في PostgreSQL، والـ Replay، والاحتفاظ)  
> 2. [`ADR-001`](../decisions/ADR-001-platform-scope-and-core-stack.md) .. [`ADR-006`](../decisions/ADR-006-durable-pg-queue-and-tenant-integration.md) | [`system_design.md`](./system_design.md) | [`phase1_schema_spec.md`](./phase1_schema_spec.md)  
> 3. [`AGENTS.md`](../../AGENTS.md) | [`PROJECT_STATUS.md`](../project/PROJECT_STATUS.md) | [`TEAM_WORKFLOW.md`](../project/TEAM_WORKFLOW.md)

---

## فهرس الوثيقة

1. [الغرض من الوثيقة وترتيب المرجعيات والحالة الفعلية على القرص](#1-الغرض-من-الوثيقة-وترتيب-المرجعيات-والحالة-الفعلية-على-القرص)
2. [هيكل المشروع المحدّث ومكونات المعالجة الخلفية (Project Structure)](#2-هيكل-المشروع-المحدث-ومكونات-المعالجة-الخلفية-project-structure)
3. [المحور الأول: حدود الوحدات، المكونات التنفيذية، ومصفوفة ملكية البيانات](#3-المحور-الأول-حدود-الوحدات-المكونات-التنفيذية-ومصفوفة-ملكية-البيانات)
4. [المحور الثاني: طريقة التواصل الداخلي واتجاه الاعتماديات وتسلسلات العمل](#4-المحور-الثاني-طريقة-التواصل-الداخلي-واتجاه-الاعتماديات-وتسلسلات-العمل)
5. [المحور الثالث: حدود المعاملات، إدارة الجلسات، وبروتوكول PostgreSQL RLS](#5-المحور-الثالث-حدود-المعاملات-إدارة-الجلسات-وبروتوكول-postgresql-rls)
6. [القيود والقرارات الإلزامية واجبة النقل إلى ERD والترحيل القادم](#6-القيود-والقرارات-الإلزامية-واجبة-النقل-إلى-erd-والترحيل-القادم)
7. [أنماط الكود القياسية مقابل الأخطاء المحظورة (Do's & Don'ts)](#7-أنماط-الكود-القياسية-مقابل-الأخطاء-المحظورة-dos--donts)
8. [قائمة الفحص الإلزامية لمراجعة الكود (Architecture Enforcement Checklist)](#8-قائمة-الفحص-الإلزامية-لمراجعة-الكود-architecture-enforcement-checklist)
9. [المسائل الفيزيائية المؤجلة للبتّ فيها في ERD وعقود APIs (Open Decisions)](#9-المسائل-الفيزيائية-المؤجلة-للبت-فيها-في-erd-وعقود-apis-open-decisions)

---

## 1. الغرض من الوثيقة وترتيب المرجعيات والحالة الفعلية على القرص

### أ. المشكلة التي تحسمها الوثيقة

تعتمد منصة **ORDURA** معمارية **Modular Monolith** (`ADR-001`) باستخدام `Python 3.13.1` و `FastAPI` و `PostgreSQL 18.4` دون وسطاء رسائل خارجية (`Kafka` / `RabbitMQ` / `Redis` / `Celery`). ووفق المرجع المعماري المعتمد **`ORDURA – Ingestion Pipeline v0.3.1.1`**، لا تتم معالجة أحداث الشركاء بصورة متزامنة داخل طلب الـ HTTP، بل تعتمد المنصة **معالجة خلفية دائمة مدفوعة بجدول مهام في PostgreSQL (`SKIP LOCKED`)** كمسار طبيعي وحيد لكل حدث وارد.

تضع هذه الوثيقة القواعد الهندسية الملزمة لتنظيم الكود داخل `backend/app/` وحسم **ثلاثة محاور جوهرية** تمنع تداخل الوحدات أثناء عمل أعضاء الفريق الخمسة بالتوازي:

1. **حدود كل وحدة (`Module Boundaries & Data Ownership`):** التمييز بين وحدات الأعمال والمكونات التنفيذية داخلها، وتثبيت مالك كتابة وحيد (`Single Write Owner`) لكل كيان أو جدول في قاعدة البيانات، مع الفصل القاطع بين ملكية `IAM & Partner Mapping` لهوية `Integration` واعتماداتها وبين ملكية `Ingestion` لإعدادات `SourceStatusMapping` و`SourceConfig` (مؤشر الإصدار النشط).
2. **طريقة التواصل بين الوحدات (`Inter-Module Communication`):** اتجاه الاعتماديات غير الدائري (`DAG`)، العقود المحايدة (`CanonicalEvent` ثم `ResolvedEvent` ثم `ApplyResult`)، والفصل القاطع بين استقبال الـ HTTP وبين العمال الخلفيين (`Workers`).
3. **حدود المعاملات ومشاركة الجلسات وعزل `RLS` (`DB Transactions, Sessions & RLS`):** تفكيك دورة المعالجة إلى معاملات قصيرة ذرية مستقلة (`T1`/`T1r`, `TC`, `HB`, `TP`/`ADAPTER_DRIFT`/`TPr`, `T2`, `TF`, `TR`, `TM`)، وحوكمة `Lease` و `Heartbeat` و `Fencing (CAS)` وترتيب الأقفال `L1 → L2 → L3 → L4`، ومحدد المعدل ذي المستويين (`429`)، والتسريع الاختياري غير الملزم لإطلاق المنتظرين بعد `COMMIT`، وسياقات `SET LOCAL`، والفصل بين مصانع الجلسات وأدوار قاعدة البيانات (`ordura_app`, `Worker Queue`, `PARSE_RAW`, `APPLY_EVENT`) وأدوار التطبيق.

### ب. الحالة الفعلية المفحوصة على القرص (`Implemented` vs `Planned`)

التزاماً بالدقة الهندسية، تميّز هذه الوثيقة بصرامة بين ما هو مطبق وموجود فعلياً في المستودع وبين ما هو مخطط للتنفيذ:

* **`[Implemented]` (منفّذ ومختبر فعلياً حتى الشريحة `1.4` — 33 اختباراً ناجحاً):**
  * نواة التطبيق والإعدادات والأمان: `backend/app/main.py`، `core/config.py`، `core/database.py`، `core/rls.py`، `core/security.py`.
  * نماذج المرحلة الأولى الثمانية في `backend/app/models/` وترحيل `001_initial_phase1_schema.py` شاملاً الدور `ordura_app` (`NOSUPERUSER NOBYPASSRLS`) وسياسات `RLS` الست الحالية.
  * مسارات الصحة والمصادقة الأولية: `api/deps.py`، `api/router.py`، `api/v1/health.py`، `api/v1/auth.py`، ومخططات `schemas/auth.py`.
* **`[Planned]` (مخطط له ولم يُكتب كوده أو ترحيله بعد):**
  * حزم `backend/app/services/` و `backend/app/adapters/` و `backend/app/workers/` و `backend/app/ml/` بالكامل.
  * كافة الكيانات والنماذج المخططة للمرحلة القادمة: كيان `Integration` المؤسسي (ملكية `IAM & Partner Mapping`)، وكيانات خط الاستقبال والمهام (`Raw Event`, `Processing Job`, `Job Attempt History`, `SourceStatusMapping` & `SourceConfig`, `Ingestion Audit Log` — ملكية `Ingestion`)، وكيانات الطلبات الموحدة (`Order`, `OrderItem`, `OrderStatusHistory`, `Order Content Revision` — ملكية `Order Core`).
  * كافة اختبارات الإثبات المرقمة في وثيقة خط الاستقبال (`T01` إلى `T53`) وفحوص الثوابت (`I1` إلى `I10`)؛ إذ تُعد متطلبات إثبات واجبة التنفيذ مستقبلاً وليست منفذة حالياً.

---

## 2. هيكل المشروع المحدّث ومكونات المعالجة الخلفية (Project Structure)

### أ. مبررات الهيكل المعتمد وإضافة حزمة `workers/`

1. **إضافة حزمة `backend/app/workers/` كمستوى تشغيلي مستقل:**
   * في معمارية `Ingestion Pipeline v0.3.1.1`، يعمل `Worker` كعملية مستقلة (`Standalone Worker Process`) خارج دورة حياة طلبات الـ HTTP، ويحتاج إلى إعدادات جلسة ومهلات خاصة بـ PostgreSQL (`READ COMMITTED`, `statement_timeout = 15s`, `lock_timeout = 5s`, `idle_in_transaction_session_timeout = 30s`) وفحص قيود الإقلاع (`LK-8`) واتصال مستقل للـ `Heartbeat`.
   * تعتمد حزمة `workers/` مصانع جلسات معزولة الصلاحيات بحسب المسار (`queue_session_factory` + `heartbeat_autocommit_engine`، و `parse_raw_session_factory`، و `t2_session_factory`) بدلاً من مشاركة الدور `ordura_app` أو منح وصول عابر للمؤسسات إلى `Raw Payload` أو الأعمدة التجارية في `Order` (`T45`).
   * فصل `workers/` عن `api/` يمنع بنيوياً استدعاء معالجات المهام من داخل مسارات الاستقبال، ويؤكد أن **`FastAPI BackgroundTasks` ليست بديلاً إطلاقاً عن نظام المهام الدائم المخزن في PostgreSQL**.
2. **الحفاظ على بساطة الهيكلة الحالية دون طبقات زائدة:**
   * الإبقاء على `backend/app/models/` كسجل نماذج SQLAlchemy موحد لمتطلبات `Alembic` والمفاتيح الأجنبية المركبة، مع فرض ملكية الكتابة منطقياً.
   * الإبقاء على `adapters/` و `ml/` كحزمتين نقيتين معزولتين لا تتصلان بقاعدة البيانات أو الشبكة.
   * تجميع خدمات المجال في `services/` بأسماء صريحة تعكس مسؤوليتها الفعلية دون تداخل مجلدات فارغة.

### ب. شجرة ملفات `backend/app/` بعد المواءمة

```text
backend/
└── app/
    ├── main.py                              # [Implemented] مصنع تطبيق FastAPI لخدمة مسارات HTTP فقط
    │
    ├── core/                                # [Shared Kernel] البنية التحتية المشتركة والأمان العابر للوحدات
    │   ├── config.py                        # [Implemented] إعدادات البيئة (يُضاف لها لاحقاً مهلات Lease/Worker وحدود المعدل)
    │   ├── database.py                      # [Implemented/Planned] محرك PostgreSQL ومصانع الجلسات المعزولة (HTTP, Queue/HB, PARSE_RAW, T2)
    │   ├── rls.py                           # [Implemented] دوال ضبط سياق PostgreSQL RLS المحصور بالمعاملة
    │   ├── security.py                      # [Implemented] Argon2id، PyJWT، وتوقيعات HMAC-SHA256
    │   └── exceptions.py                    # [Planned] الاستثناءات النطاقية القياسية المستقلة عن طبقة HTTP
    │
    ├── models/                              # [Physical Schema Layer] نماذج SQLAlchemy 2.0 المربوطة بـ Alembic
    │   ├── __init__.py                      # [Implemented] تصدير Base والنماذج المعتمدة
    │   ├── tenant.py                        # [Implemented] جدول المطاعم (tenants)
    │   ├── branch.py                        # [Implemented] جدول الفروع الجغرافية (branches)
    │   ├── user.py                          # [Implemented] جدول المستخدمين (users)
    │   ├── user_branch_assignment.py        # [Implemented] جدول إسناد الفروع بمفاتيح مركبة
    │   ├── delivery_partner.py              # [Implemented] جدول مصادر/شركات التوصيل (delivery_partners)
    │   ├── partner_api_credential.py        # [Implemented - Phase 1] بيانات اعتماد التكامل الحالية (تُواءم مع Integration في ERD)
    │   ├── branch_partner_mapping.py        # [Implemented] مطابقة external_store_id بالفروع الداخلية
    │   ├── security_audit_log.py            # [Implemented] سجل التدقيق الأمني العام للمصادقة والمفاتيح
    │   ├── partner_integration.py           # [Planned - ERD] كيان Integration المؤسسي: ربط tenant_id بالمصدر واعتماداته وحالته (ملكية IAM)
    │   ├── ingestion_models.py              # [Planned - ERD] كيانات الاستقبال والمهام (Raw Event, Processing Job,
    │   │                                    #   Job Attempt History, SourceStatusMapping & SourceConfig, Ingestion Audit Log)
    │   └── order_models.py                  # [Planned - ERD] كيانات الطلبات (Order, OrderItem,
    │                                        #   OrderStatusHistory, Order Content Revision)
    │   # ملاحظة: تُثبّت أسماء الجداول والملفات الفيزيائية بـ snake_case في وثيقة ERD مع الالتزام الصارم بقاعدة Single Write Owner وفصل Integration عن SourceConfig.
    │
    ├── schemas/                             # [Data Contracts & DTOs] عقود البيانات والتحقق (Pydantic v2)
    │   ├── auth.py                          # [Implemented] عقود تسجيل الدخول والتوكن والملف الشخصي
    │   ├── common.py                        # [Planned] الترقيم القياسي وغلاف الاستجابات والأخطاء
    │   ├── tenant_branch.py                 # [Planned] عقود إدارة المؤسسات والفروع والمستخدمين
    │   ├── partner_mapping.py               # [Planned] عقود مصادر التوصيل وكيان Integration ومفاتيح التكامل وربط المتاجر بالفروع
    │   ├── ingestion.py                     # [Planned] عقود إيصال الاستقبال (raw_event_id)، وإصدارات Status Mapping،
    │   │                                    #   وعقود CanonicalEvent و ResolvedEvent و ApplyResult والمراجعة
    │   ├── order.py                         # [Planned] عقود قراءة الطلبات وسجل حالاتها للمطعم
    │   ├── analytics.py                     # [Planned] عقود مؤشرات الأداء والتأخير والإلغاء
    │   └── ml.py                            # [Planned] عقود التنبؤ بالطلب والتوصيات الترويجية
    │
    ├── adapters/                            # [Pure Source Adapters] محولات نقية حتمية بلا قاعدة بيانات ولا ساعة
    │   ├── base.py                          # [Planned] واجهة parse(raw_bytes, integration_context) النقية
    │   ├── registry.py                      # [Planned] سجل اختيار المحول وإصداره (adapter_version)
    │   ├── partner_a.py                     # [Planned] محول المصدر التجريبي الأول
    │   ├── partner_b.py                     # [Planned] محول المصدر التجريبي الثاني
    │   └── partner_c.py                     # [Planned] محول المصدر التجريبي الثالث
    │
    ├── services/                            # [Domain & Application Services] منطق الأعمال مقسماً حسب الملكية
    │   ├── iam_tenant_service.py            # [Planned] إدارة المؤسسات والفروع والمستخدمين والصلاحيات
    │   ├── partner_mapping_service.py       # [Planned] إدارة المصادر، وهوية Integration وربطها بالمؤسسة والمصدر واعتمادها وحالتها، وربط المتاجر بالفروع (بلا كتابة في SourceStatusMapping)
    │   ├── intake_service.py                # [Planned] Source Authenticator + محدد المعدل (A9) + فحص JSON النحوي + معاملتا T1 و T1r
    │   ├── ingestion_pipeline_steps.py      # [Planned] Contract Validator + Branch Resolver + Status Mapper
    │   ├── ingestion_ops_service.py         # [Planned] نشر إصدارات SourceStatusMapping وتحديث مؤشر SourceConfig + إجراءا replay و resolve_review
    │   │                                    #   (ضمن معاملة TM) + عرض Raw Payload المحمي بالصلاحيات
    │   ├── order_management_service.py      # [Planned] Order Core & State Engine (قواعد v1.1/v1.2 + واجهة وجود الطلب)
    │   ├── order_query_service.py           # [Planned] استعلامات عرض الطلبات للوحة المطعم ومشرف الفرع
    │   ├── analytics_service.py             # [Planned] الاستعلامات التحليلية المباشرة المفهرسة (ADR-005)
    │   └── ml_service.py                    # [Planned] تجهيز السلاسل الزمنية واستدعاء نماذج التنبؤ
    │
    ├── workers/                             # [Durable Background Execution] مشغّل المهام الخلفية والصيانة
    │   ├── runtime.py                       # [Planned] Worker Runtime: فحص قيود الإقلاع (LK-8) وحلقة التشغيل
    │   ├── lifecycle.py                     # [Planned] Job Lifecycle: الاستلام (TC)، الـ Heartbeat، الـ CAS/Fencing،
    │   │                                    #   ومسار الفشل والتباعد (TF)، ودالة تسوية الحدث الخام derive (L4)
    │   ├── dispatcher.py                    # [Planned] Job Dispatcher: توجيه المهمة حسب نوعها ومراقبة المهلات
    │   ├── parse_raw_processor.py           # [Planned] PARSE_RAW Processor: تشغيل Adapter وتثبيت TP أو إحالة ADAPTER_DRIFT (NEEDS_REVIEW) أو رفض TPr
    │   ├── apply_event_processor.py         # [Planned] APPLY_EVENT Processor: تنسيق خطوات T2 الكاملة والـ CAS + التسريع الاختياري غير الملزم للإطلاق بعد COMMIT لنتيجة CREATED
    │   └── maintenance.py                   # [Planned] Reaper و Releaser و Sweeper و Purger (معاملات TR)
    │
    ├── ml/                                  # [Pure ML Engine] خوارزميات Pandas / Scikit-learn المعزولة
    │   ├── features.py                      # [Planned] بناء مصفوفات الخصائص الزمنية
    │   ├── forecasting.py                   # [Planned] نموذج التنبؤ بحجم الطلب
    │   └── promo_recommender.py             # [Planned] محرك التوصيات الترويجية لفترات الركود
    │
    └── api/                                 # [HTTP Surface Layer] مسارات الواجهة البرمجية فقط
        ├── deps.py                          # [Implemented] حقن جلسة HTTP، توثيق JWT، تفعيل RLS، وفحص الصلاحيات
        ├── router.py                        # [Implemented] الموجه المركزي لنسخة /api/v1
        └── v1/
            ├── health.py                    # [Implemented] فحص جاهزية الخادم وقاعدة البيانات
            ├── auth.py                      # [Implemented] مسارات /login و /refresh و /me
            ├── tenants.py                   # [Planned] مسارات إدارة المؤسسات (Platform Admin)
            ├── branches.py                  # [Planned] مسارات الفروع وإسناد المشرفين وربط المتاجر
            ├── users.py                     # [Planned] مسارات المستخدمين ومنح الصلاحيات
            ├── partners.py                  # [Planned] مسارات إدارة مصادر التوصيل وتكاملات Integration ومفاتيح اعتمادها
            ├── ingest.py                    # [Planned] Intake API: واجهتا استقبال الطلبات والحالات (T1 / T1r فقط)
            ├── ingestion_ops.py             # [Planned] مسارات إيصال الحالة، إصدارات Status Mapping، عرض الحمولة،
            │                                #   وإجراءا replay / resolve_review
            ├── orders.py                    # [Planned] مسارات عرض الطلبات للمطعم والفرع
            ├── analytics.py                 # [Planned] مسارات لوحة التحليلات والمقارنات التشغيلية
            └── ml.py                        # [Planned] مسارات عرض التنبؤات والتوصيات الترويجية
```

### ج. خريطة تسكين المكونات التسعة لإدارة المهام والاستقبال

| المكوّن المعماري المطلوب | موقعه في شجرة `backend/app/` | المسؤولية التنفيذية الدقيقة (وفق `Ingestion Pipeline v0.3.1.1`) |
| :--- | :--- | :--- |
| **1. Worker Runtime** | `workers/runtime.py` | إقلاع عملية العامل المستقلة، التحقق الصارم من معادلات المهلات (`Lease ≥ 3 × Heartbeat` إلخ) ورفض الإقلاع عند مخالفتها (`LK-8`)، إدارة حلقة طلب المهام، وتشغيل مهام الصيانة الدورية والإغلاق الآمن. |
| **2. Job Dispatcher** | `workers/dispatcher.py` | استلام المهمة المحجوزة من `TC` وتوجيهها بحسب `job_type` إلى `parse_raw_processor` أو `apply_event_processor`، ومراقبة مهلة `T2` الكلية (`45s`) وعلامة `lease_lost` لإيقاف التنفيذ طوعاً عند فقدان العقد. |
| **3. Job Lifecycle Management** | `workers/lifecycle.py` | تنفيذ معاملة الاستلام الحصري `TC` (`FOR UPDATE SKIP LOCKED` + `attempt_token` جديد) عبر `queue_session_factory` (`ordura_worker_queue`)، تشغيل `Heartbeat` كل `20s` عبر `heartbeat_autocommit_engine` المستقل بمهلة `5s`، تنفيذ جملة `CAS / Fencing` النهائية (`LK-2`)، تنفيذ مسار الفشل وإعادة الجدولة بالتباعد `TF`، وحساب حالة الحدث الخام المشتقة `derive` تحت قفل `L4` دون امتلاك صلاحية `SELECT` على `Raw Payload` أو الأعمدة التجارية للطلبات (`T45`). |
| **4. PARSE_RAW Processor** | `workers/parse_raw_processor.py` | العمل عبر `parse_raw_session_factory` (`ordura_worker_parse`) المقيّد بسياق `ordura.current_tenant_id = job.tenant_id` (`Fail-Closed`): قراءة بايتات `Raw Payload` والتحقق من بصمة `SHA-256`، استدعاء `Adapter.parse(...)` النقي، ثم حسم إحدى ثلاث معاملات ذرية بـ `CAS (L3)` و`derive (L4)`: (1) **`TP`** لتثبيت مهام `APPLY_EVENT` وحالة `PARSE_RAW = SUCCEEDED`، أو (2) **`TP (ADAPTER_DRIFT)`** لتحويل `PARSE_RAW` إلى `NEEDS_REVIEW (ADAPTER_DRIFT)` واعتماد ذلك (`COMMIT`) دون إنشاء مهام جديدة أو تعديل مهام سابقة (`§7`, `T32`)، أو (3) **`TPr`** لتحويل `PARSE_RAW` إلى `REJECTED` عند خطأ التحليل الدائم (`PARSE_ERROR` / `MISSING_FIELD` / `UNSUPPORTED_EVENT`). ولا يحدث `ROLLBACK` إلا عند الفشل التقني قبل `COMMIT` أو فشل `CAS (0 صفوف)`. |
| **5. APPLY_EVENT Processor** | `workers/apply_event_processor.py` | العمل عبر `t2_session_factory` (`ordura_worker_apply`) دون قراءة `Raw Payload` أو تشغيل `Adapter`: يضبط أولاً `SET LOCAL ordura.current_tenant_id = job.tenant_id`، ثم يقرأ `Integration` ضمن نطاق `RLS` ويتحقق من `integration.tenant_id == job.tenant_id` (`AU-5`)؛ فإن تعارضت المؤسسة أو غاب الربط يرفض المهمة (`CAS -> REJECTED`) ويعتمد الرفض دون أي قراءة أو كتابة في `Order Core` (`T45`). وعند تطابق `AU-5`: يستدعي `Contract Validator` ثم `Branch Resolver` ثم `Status Mapper`، يأخذ القفل الاستشاري `L1`، ينفّذ `order_management_service.apply_event` عبر واجهة تنفيذ `Order Core` الضيقة والمضبوطة، يعالج `WAITING_FOR_ORDER` (حتى حد 100)، ثم ينفذ `CAS` النهائي وتسوية الحدث الخام والـ `COMMIT`. وعند تحقق نتيجة `ApplyResult == CREATED` ونجاح `COMMIT`، يمكنه **خارج `T2`** تشغيل محاولة إطلاق فورية غير ملزمة للمنتظرين على `ordering_key` عبر `queue_session_factory` دون التأثير على نجاح إنشاء الطلب أو مسؤولية `Releaser` (`§5.2`, `§9.2`, `I6`). |
| **6. Reaper** | `workers/maintenance.py` | دورة كل `15s` عبر `queue_session_factory` (مع انتخاب تحسيني عبر `pg_try_advisory_lock`)؛ تستعيد المهام `RUNNING` التي انتهت صلاحية عقدها (`lease_expires_at < clock_timestamp()`) إلى `QUEUED` بتباعد أو `NEEDS_REVIEW (RETRIES_EXHAUSTED)` عند بلوغ 5 إخفاقات، مع مسح `attempt_token` وتسجيل `LEASE_EXPIRED`. |
| **7. Releaser** | `workers/maintenance.py` | دورة كل `5s` في كل عامل دون انتخاب قائد عبر `queue_session_factory`؛ تقرأ واجهة وجود الطلب الضيقة (`4` أعمدة مفتاح فقط) وتختار حتى 200 مهمة `WAITING_FOR_ORDER` ثبُت طلبها بـ `SKIP LOCKED` وتحولها إلى `QUEUED` بشرط `release_count = 0` مع زيادة `release_count + 1` وتسوية `Raw Event`، وتظل الضامن المرجعي الأصيل لإطلاق المنتظرين (`I6`) سواء نجح التسريع الفوري بعد `CREATED` أم تعذر. |
| **8. Sweeper & Purger** | `workers/maintenance.py` | يعملان عبر `queue_session_factory`: **Sweeper:** ينقل `WAITING_FOR_ORDER` المنتهية مهلتها (`24h`) بلا طلب إلى `NEEDS_REVIEW (WAITING_TIMEOUT)` ويفحص/يصلح اتساق الحالة المشتقة للحدث الخام (`I5`). **Purger:** ينفذ يومياً على دفعات مقفلة (`L3` بـ `SKIP LOCKED` ثم `L4`) تنظيف عمود `Raw Payload` إلى `NULL` بعد **90 يوماً من `received_at`** بشرط انتهاء جميع مهام الوحدة واستثناء أي وحدة تضم مهمة غير منتهية أو `NEEDS_REVIEW` (دون مساس بـ `CanonicalEvent`)؛ ويحذف الوحدات المنتهية بالكامل (المحاولات ثم المهام بما فيها `CanonicalEvent` ثم `Raw Event`) بعد **سنة من آخر نشاط نهائي للمهمة** شريطة عدم وجود مهمة `NEEDS_REVIEW` غير محسومة (`D4`, `§13`). |
| **9. Replay & resolve_review** | `services/ingestion_ops_service.py` *(تُستدعى عبر `api/v1/ingestion_ops.py`)* | تنفيذ الإجراءات اليدوية المصرح بها (`ingestion.replay` لمهام `APPLY_EVENT` فقط شريطة بقاء `CanonicalEvent IS NOT NULL`، و `ingestion.resolve_review` لإغلاق المهمة إلى `CANCELLED` بسبب إلزامي) مع كتابة سطر `Ingestion Audit Log` وتسوية `Raw Event` في معاملة `TM` واحدة، إضافةً لإدارة نشر إصدارات `SourceStatusMapping` وتحديث مؤشر `SourceConfig` وعرض الحمولة المحمي. |

---

## 3. المحور الأول: حدود الوحدات، المكونات التنفيذية، ومصفوفة ملكية البيانات

### أ. التمييز بين وحدات الأعمال (`Business Modules`) والمكونات التنفيذية داخلها

يتكون الـ Backend من **نواة تقنية مشتركة (`Core`) + 5 وحدات أعمال رئيسية**. لا يُعد كل معالج أو عامل وحدة أعمال منفصلة؛ بل تتوزع المكونات التنفيذية داخل وحدات الأعمال المالكة لها على النحو التالي:

#### 0. النواة المشتركة (`Core & Shared Infrastructure`)

* تشمل `config.py`، `database.py`، `rls.py`، `security.py`، و `exceptions.py`.
* لا تضم أي منطق أعمال تجاري أو قواعد دورة حياة مهام أو طلبات، ولا تستورد أي شيء من بقية الطبقات.

#### 1. وحدة الهوية والمؤسسات وإعدادات ربط الشركاء (`IAM, Tenants & Partner Mapping Module`)

* **نطاق الملكية الحصرية للكتابة (`iam_tenant_service.py` و `partner_mapping_service.py`):** إدارة المؤسسات (`tenants`)، الفروع (`branches`)، المستخدمين والصلاحيات وإسناد الفروع (`users`, `user_branch_assignments`)، تعريف مصادر التوصيل (`delivery_partners`)، إدارة **هوية كيان `Integration` وربطها بالمؤسسة (`tenant_id`) والمصدر (`source_id`) وحالتها وإصدار وتدوير وإبطال اعتمادات `HMAC` المشفرة بـ Pepper خارجي** (مواءمةً لجدول `partner_api_credentials` الحالي)، وربط المتاجر الخارجية بالفروع (`branch_partner_mappings`)، وسجل التدقيق الأمني العام (`security_audit_logs`).
* **حد فاصل صارم مع `Ingestion`:** لا تملك هذه الوحدة أو `partner_mapping_service.py` أي صلاحية كتابة أو تعديل على جداول المهام أو الأحداث الخام أو **`SourceStatusMapping` أو `SourceConfig` (مؤشر الإصدار النشط لتحويل الحالات)**؛ ويجوز لها فقط قراءة بيانات إصدارات `SourceStatusMapping` للعرض الإداري إن لزم.

#### 2. وحدة استقبال البيانات وخط أنابيب المهام الدائمة (`Ingestion & Durable Job Pipeline Module`)

تُعد هذه الوحدة وحدة أعمال واحدة متكاملة تملك دورة حياة الحدث منذ وصول البايتات الخام وحتى تسليم `ResolvedEvent` إلى وحدة الطلبات، كما **تملك حصرياً إعدادات تحويل الحالات (`SourceStatusMapping` بإصداراتها غير القابلة للتعديل، ومؤشر الإصدار النشط وإعدادات التحويل في `SourceConfig` وفق `§3` و`§11.3` من `Ingestion Pipeline v0.3.1.1`)**. أما بيانات `IAM & Partner Mapping` فتستهلكها **`Ingestion` بالقراءة فقط** عبر حدود منضبطة: قراءة ضيقة ومحصورة بالمعرّف لاعتمادات `Integration` في `Source Authenticator`، وقراءة تطابق مؤسسة التكامل (`AU-5`) وبيانات `branches` و`branch_partner_mappings` داخل `T2`، دون أي كتابة في جداول `IAM`.

> **قاعدة الفصل بين الملكية المنطقية والتمثيل الفيزيائي في ERD (`F-01`):** تملك `IAM & Partner Mapping` كيان `Integration` (الهوية والربط بـ `tenant_id` و`source_id` والاعتمادات والحالة)، بينما تملك `Ingestion` كيان `SourceStatusMapping` و`SourceConfig` (مؤشر الإصدار النشط). يُحظر وجود ملكية كتابة مشتركة أو غامضة بين الوحدتين؛ وأياً كان التمثيل الفيزيائي النهائي في وثيقة **ERD**، يجب ألا تُدمج اعتمادات وحالة `Integration` مع مؤشر `SourceConfig` في جدول واحد مشترك الكتابة.

وتتألف وحدة `Ingestion` داخلياً من المكونات التنفيذية التالية:

* **`Intake API` + `Intake Service` (`api/v1/ingest.py`, `services/intake_service.py`):** مسؤولة حصراً عن توثيق المصدر عبر `Source Authenticator` (قراءة ضيقة فقط من `Integration`)، وتطبيق محدد المعدل (`429`)، والفحص النحوي لـ JSON، وحفظ البايتات الخام ومهمة `PARSE_RAW` في `T1`/`T1r` ثم الرد `202` أو `400`. **يُحظر عليها تشغيل `Adapter` أو `Contract Validator` أو `Order Management`.**
* **`Partner Adapters` (`adapters/*`):** مكونات تحويل نقية حتمية داخل نطاق الاستقبال، تحوّل بايتات المصدر إلى قائمة `CanonicalEvent` تحمل الحالة الأصلية `source_status_raw` فقط دون أي اتصال بقاعدة البيانات أو قرارات Mapping.
* **`Ingestion Orchestrator & Pipeline Steps` (`workers/parse_raw_processor.py`, `workers/apply_event_processor.py`, `services/ingestion_pipeline_steps.py`):** تنسق مرحلتي التحليل (`TP`/`ADAPTER_DRIFT`/`TPr`) والتطبيق (`T2`)، وتشغّل بالترتيب: `Contract Validator` (فحص الشكل والقيم فقط دون قراءة حالة الطلب أو الـ Mapping) ثم `Branch Resolver` (قراءة فقط من `branch_partner_mappings` و`branches`) ثم `Status Mapper` (قراءة متسقة للإصدار النشط من `SourceStatusMapping` و`SourceConfig` باستعلام واحد `MP-3`)، وتدير القفل الاستشاري `L1` ومعاملة `T2` وتستدعي `Order Core` لتنفيذ قواعد الطلب.
* **`Worker Runtime & Maintenance` (`workers/runtime.py`, `lifecycle.py`, `dispatcher.py`, `maintenance.py`):** البنية التنفيذية الخلفية المملوكة لوحدة `Ingestion` لاستلام المهام وإدارة العقود (`Lease`/`Heartbeat`/`Fencing`) وتشغيل `Reaper` و `Releaser` و `Sweeper` و `Purger` عبر مصانع جلسات معزولة الصلاحيات. **تشغيل `Worker` لمعالج `APPLY_EVENT` لا يجعله مالكاً لجداول الطلبات؛ إذ يظل مجرد منسق يمرر الجلسة النشطة إلى `Order Core`.**
* **`Ingestion Operations, Status Mapping & Manual Review` (`services/ingestion_ops_service.py`):** تنشر الإصدارات الجديدة غير القابلة للتعديل من `SourceStatusMapping` وتحدّث مؤشر الإصدار النشط في `SourceConfig` حصرياً، وتنفذ إجراءي `replay` و `resolve_review` ضمن معاملة `TM` مع كتابة `Ingestion Audit Log`، وتتحكم في عرض `Raw Payload` المقيد بصلاحية `ingestion.view_payload`.

#### 3. وحدة الطلبات الموحدة ومحرك الحالات (`Order Core & State Engine` / `Order Management`)

* **نطاق الملكية الحصرية للكتابة:** المالكة الوحيدة لكتابة وتحديث الطلبات الموحدة وعناصرها وسجل حالاتها ونسخ المحتوى السابقة المنقحة (`Order`, `OrderItem`, `OrderStatusHistory`, `Order Content Revision` وفق `Canonical Order Model v1.1 / v1.2`).
* تطبق قواعد التكرار وبصمة المحتوى (`content_hash`) وعلامة الحداثة، التحقق من انتقالات الحالة وحماية الطلب النهائي، كشف تعارض الحقول الثابتة والشذوذ الزمني، وحفظ مراجع التتبع (`raw_event_id`, `job_id`) كمعرّفات مجردة بلا مفاتيح خارجية (`D17`).
* توفر استثناءً وحيداً مضبوطاً للقراءة الخارجية: **واجهة وجود الطلب الضيقة** التي تكشف أعمدة المفتاح الأربعة فقط (`tenant_id`, `source_id`, `integration_id`, `external_order_id`) ليستخدمها `Releaser` (`§9.2`).
* **محظوراتها:** لا تقرأ جداول الأحداث الخام أو المهام إطلاقاً، ولا تستدعي `commit()` أو `rollback()` أبداً.

#### 4. وحدة التحليلات وذكاء الأعمال (`Analytics & Operational BI Module`)

* **نطاق الملكية:** وحدة قراءة تحليلية خالصة (`Strictly Read-Only`) تنفذ استعلامات مباشرة مفهرسة (`ADR-005`) على جداول الطلبات والفروع والشركاء، ولا تقرأ جداول المهام أو الأحداث الخام ولا تعدّل أي جدول.

#### 5. وحدة التعلم الآلي والتوصيات الترويجية (`ML Forecasting & Promo Recommendations Module`)

* **نطاق الملكية:** وحدة قراءة تحليلية خالصة (`Read-Only`) عبر `ml_service.py` لتغذية خوارزميات `ml/` المعزولة، دون اتصال مباشر من `ml/` بقاعدة البيانات ودون أي كتابة في جداول الطلبات أو الاستقبال.

---

### ب. مصفوفة ملكية البيانات والوصول الموسّعة (Table / Entity Ownership & Access Matrix)

> **تنبيه مرجعي حول الأسماء:** الجداول الثمانية الأولى تحمل أسماءها الفيزيائية المنفذة فعلياً في PostgreSQL (`[Implemented]`). أما كيانات الاستقبال والمهام والطلبات المخططة للمرحلة القادمة (`[Planned]`) فتحمل الأسماء المعمارية المعتمدة في `Ingestion Pipeline v0.3.1.1` (مع مقابلاتها في `system_design.md`) لأن التسمية الفيزيائية النهائية بـ `snake_case` مؤجلة رسمياً إلى وثيقة **ERD** وفق `§17`. لكل جدول/كيان **مالك كتابة واحد فقط**.

| الجدول / الكيان المعماري | الحالة | وحدة الأعمال المالكة للكتابة (`Single Write Owner`) | تفصيل عمليات الكتابة المسموحة ومن ينفذها داخلياً | من يملك صلاحية القراءة (`Read Access`) | محظورات صارمة |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **`tenants`** | `Implemented` | **IAM & Partner Mapping** | إنشاء وتعديل بيانات المؤسسات وحالتها. | IAM، Analytics *(ضمن RLS)* | يُمنع تعديله من غير مدير المنصة. |
| **`branches`** | `Implemented` | **IAM & Partner Mapping** | إنشاء وتحديث الفروع الجغرافية للمؤسسة. | IAM، `Branch Resolver` *(قراءة فقط في T2)*، Orders، Analytics، ML | لا تعدله وحدات الاستقبال أو الطلبات. |
| **`users`** | `Implemented` | **IAM & Partner Mapping** | إنشاء وتحديث المستخدمين والأدوار وكلمات المرور. | IAM & Auth *(ضمن RLS أو `auth_email`)* | معزول عن العمال الخلفيين والـ Adapters. |
| **`user_branch_assignments`** | `Implemented` | **IAM & Partner Mapping** | ربط المشرفين بالفروع بمفاتيح مركبة `(tenant_id, branch_id)`. | IAM & Auth، Orders/Analytics *(لفلترة فروع المشرف)* | يُحظر كسر القيد المركب للمؤسسة. |
| **`delivery_partners`** *(Sources)* | `Implemented` | **IAM & Partner Mapping** | تعريف مصادر التوصيل واسم المحول `adapter_name`. | IAM، Intake، Ingestion Steps *(قراءة فقط)*، Analytics | قراءة فقط خارج إدارة المنصة. |
| **`partner_api_credentials`** *(Phase 1 Legacy Auth)* | `Implemented` | **IAM & Partner Mapping** | إصدار وتدوير وإبطال مفاتيح وأسرار التكامل الحالية على مستوى الشريك (تُواءم في ERD مع كيان `Integration` المؤسسي). | `Source Authenticator` *(تحقق مقيد بالمعرّف في `intake_service` فقط)* | يُحظر تخزين أسرار نصية أو قراءتها من العمال. |
| **`Integration`** *(هوية التكامل المؤسسي وربط `tenant_id` بالمصدر واعتماداته وحالته)* | `Planned` | **IAM & Partner Mapping** *(`partner_mapping_service`)* | إنشاء التكامل وربطه بـ `(tenant_id, source_id)` وإدارة حالته (`is_active`) وتدوير وإبطال أسرار `HMAC` المشفرة بـ Pepper خارجي. | `IAM`، `Source Authenticator` *(قراءة ضيقة مقيدة بالمعرّف في `Pre-Auth` فقط)*، وفحص تطابق المؤسسة `AU-5` في `T2` *(بدون كشف الأسرار)*. | لا تكتب فيه `Ingestion`؛ لا يقرأ العمال أسرار `HMAC`؛ **ويُحظر دمجه للكتابة المشتركة مع `SourceConfig` / `SourceStatusMapping`**. |
| **`branch_partner_mappings`** | `Implemented` | **IAM & Partner Mapping** | إنشاء وتفعيل/تعطيل ربط `external_store_id` بالفرع. | IAM، `Branch Resolver` *(قراءة فقط أثناء T2)*، Analytics | حظر إعادة استخدام `external_store_id` نهائياً. |
| **`security_audit_logs`** | `Implemented` | **IAM & Security Audit** | إضافة فقط (`Append-Only INSERT`) لأحداث المصادقة والأمان العام. | Platform Admin، مسؤولو المؤسسة *(لسجلاتهم)* | ممنوع `UPDATE` و `DELETE` بـ Trigger. |
| **`Raw Event`** *(شاملاً عمود بايتات **`Raw Payload`**)* | `Planned` | **Ingestion Module** | • **الإنشاء:** `Intake Service` في `T1` / `T1r` (بايتات ثابتة لا تتغير).<br>• **تحديث الحالة المشتقة والعدادات:** دالة التسوية `derive` تحت قفل `L4`.<br>• **تنظيف `Raw Payload` (`SET NULL`):** `Purger` بعد **90 يوماً من `received_at`** بشرط انتهاء كل مهام الوحدة واستثناء أي وحدة تضم مهمة غير منتهية أو `NEEDS_REVIEW` (`RT-1`, `RT-5`).<br>• **حذف صف `Raw Event` وبياناته الوصفية:** `Purger` بعد **سنة من آخر نشاط نهائي لمهام الوحدة** (دون مساس بوحدات `NEEDS_REVIEW`). | • **`PARSE_RAW Processor` (`parse_raw_session_factory`):** يقرأ بايتات `Raw Payload` ضمن `job.tenant_id` (`RLS`) فقط.<br>• **مسارات حالة الاستقبال:** تقرأ الحالة المشتقة والعدادات فقط *(بدون الحمولة)*.<br>• **عرض الحمولة:** بصلاحية `ingestion.view_payload` ضمن `RLS` المؤسسة. | ممنوع تعديل البايتات؛ **وممنوع قراءة عمود `Raw Payload` من `Queue / Maintenance` (`ordura_worker_queue`) أو `APPLY_EVENT` أو `Order Core` أو `Analytics`**. |
| **`Processing Job`** *(شاملاً جسم **`CanonicalEvent`** في `APPLY_EVENT`)* | `Planned` | **Ingestion Module** | • **إنشاء `PARSE_RAW`:** `Intake Service` (`T1` / `T1r`).<br>• **إنشاء `APPLY_EVENT` (مع `CanonicalEvent`):** `PARSE_RAW Processor` في `TP` (ولا تُنشأ مهام جديدة ولا تُعدّل السابقة عند `ADAPTER_DRIFT`).<br>• **الاستلام والـ Lease والـ Heartbeat والـ CAS والـ Retry:** `Job Lifecycle` (`TC`, `Heartbeat`, `TP`/`ADAPTER_DRIFT`/`TPr`/`T2`, `TF`).<br>• **الاستعادة والإطلاق وإنهاء المهلة:** `Reaper`, `Releaser`, `Sweeper` (`TR`) ومحاولة التسريع بعد `CREATED` على `queue_session_factory`.<br>• **الإعادة والإغلاق اليدوي:** `replay` و `resolve_review` (`TM`).<br>• **الحذف (ومعه `CanonicalEvent`):** `Purger` بعد **سنة من آخر نشاط نهائي للمهمة**، مع عدم حذف أو تنظيف أي مهمة `NEEDS_REVIEW` قبل حسمها (`D4`, `§13`). | مكونات `Ingestion` والـ `Workers`، وواجهات مراقبة المهام للمؤسسة. | `CanonicalEvent` لا يُنظف عند الـ 90 يوماً ولا يُفرَّغ أبداً طوال عمر المهمة؛ و `Order Core` لا يقرأ هذا الجدول. |
| **`Job Attempt History`** | `Planned` | **Ingestion Module** | إدراج سطر عند الاستلام (`TC`) وتحديث نتيجته عند انتهاء المحاولة (`TP`/`ADAPTER_DRIFT`/`TPr`/`T2`/`TF`/`Reaper`)؛ وحذفه عبر `Purger` قبل حذف المهمة بعد **سنة من آخر نشاط نهائي للمهمة** (وبعد حسم أي `NEEDS_REVIEW`). | مكونات `Ingestion` ومراقبة التشغيل. | لا يحوي حمولة خاماً ولا أسراراً؛ لا يقرؤه `Order Core`. |
| **`SourceStatusMapping` & `SourceConfig`** *(إصدارات تحويل الحالات ومؤشر الإصدار النشط)* | `Planned` | **Ingestion Module** *(`ingestion_ops_service`)* | نشر إصدار جديد غير قابل للتعديل (`Immutable Published Version` - `MP-4`) وتحديث مؤشر الإصدار النشط وإعدادات تحويل المصدر؛ لا يُحذف ولا يُعدَّل إصدار منشور. | `Status Mapper` *(قراءة متسقة باستعلام واحد داخل `T2` - `MP-3`)*، و `IAM / Admin Portal` *(قراءة فقط للعرض)*. | **يُحظر على `IAM` أو `partner_mapping_service` الكتابة فيه**؛ لا يقرؤه `PARSE_RAW` أو `Adapter`؛ ويُفصل فيزيائياً عن كتابة اعتمادات `Integration`. |
| **`Ingestion Audit Log`** *(لـ `replay` و `resolve_review`)* | `Planned` | **Ingestion Module** *(`ingestion_ops_service`)* | إضافة فقط (`Append-Only INSERT`) داخل معاملة الإجراء اليدوي `TM` حصراً (`D12`, `AU-1`, `AU-2`). لا يُنظف تلقائياً في هذه المرحلة. | مديرو المنصة والمؤسسة المخولون. | ممنوع `UPDATE` و `DELETE`؛ ولا انتقال يدوي بدونه. |
| **`Order`** *(`orders`)* | `Planned` | **Order Core & State Engine** | إنشاء الطلب وتحديث حالته الحالية وحقول الملخص وعلامة الحداثة وبصمة المحتوى وفق قواعد `v1.1/v1.2` داخل `T2` فقط (دون `commit`). دائم ولا يخضع لتنظيف `Ingestion`. | `Order Core` *(عبر واجهة تنفيذ ضيقة ومضبوطة في `T2`)*، `Order Query`، `Analytics`، `ML`؛ و **`Order Existence Interface`** *(أعمدة المفتاح الـ 4 فقط للـ `Releaser`)*. | لا تملك أدوار الـ `Worker` (`ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`) صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية (`T45`)؛ و `Ingestion` لا تكتب فيه مباشرة. |
| **`OrderItem`** *(`order_items_snapshot`)* | `Planned` | **Order Core & State Engine** | إدراج واستبدال عناصر الطلب كلقطة موحدة تحت القفل `L1` و `L2` داخل `T2`. دائم مع الطلب. | `Order Core`، `Order Query`، `Analytics`، `ML`. | ممنوع تعديله خارج `Order Core`. |
| **`OrderStatusHistory`** *(`order_status_events`)* | `Planned` | **Order Core & State Engine** | إضافة تراكمية فقط (`Append-Only INSERT`) لسجل الحالات مع `source_status_raw` و `mapping_version` ومرجعي `raw_event_id` و `job_id` بلا مفتاح خارجي (`D17`). دائم. | `Order Core`، `Order Query`، `Analytics`. | ممنوع `UPDATE` و `DELETE`؛ وممنوع ربطه بـ FK مع جدول المهام أو الأحداث الخام. |
| **`Order Content Revision`** | `Planned` | **Order Core & State Engine** | إدراج نسخة موحدة منقحة من محتوى الطلب السابق قبل استبداله في نفس معاملة التحديث `T2` (`D7`, `§13.4`) بدون `source_extras` أو بيانات شخصية. دائم مع الطلب (`RT-3`). | `Order Core`، ومراجعة الطلبات المصرح بها. | دائم مع الطلب ولا يخضع لتنظيف `Purger`. |

---

## 4. المحور الثاني: طريقة التواصل الداخلي واتجاه الاعتماديات وتسلسلات العمل

### أ. مخطط اتجاه الاعتماديات غير الدائري (Acyclic Dependency Direction)

تتواصل المكونات داخل العملية الواحدة عبر استدعاءات بايثون غير متزامنة محكومة بعقود بيانات (`Immutable DTOs`) وباتجاه اعتماد تنازلي صارم يمنع الاستيراد العكسي، ويحصر الوصول إلى `Order Core` الكاملة في `APPLY_EVENT Processor` وحده بينما يقتصر `Releaser` على واجهة وجود الطلب الضيقة:

```mermaid
flowchart TD
    subgraph Entrypoints["نقاط الدخول التشغيلية المستقلة (Independent Process Entrypoints)"]
        HTTP["API Surface Layer (api/v1/*, deps.py)<br/>Intake API & Portal REST Endpoints"]
        WRK["Worker Runtime (workers/runtime.py)<br/>Startup Checks (LK-8) & Poll Loop"]
        MAINT["Maintenance Daemons (workers/maintenance.py)<br/>Reaper, Releaser, Sweeper & Purger (TR)"]
    end

    subgraph PipelineOrch["منسقات التنفيذ الخلفي (Worker Execution Coordinators)"]
        DISP["Job Dispatcher & Lifecycle (workers/dispatcher.py, lifecycle.py)<br/>TC, Heartbeat, CAS/Fencing, TF, derive(L4)"]
        P_RAW["PARSE_RAW Processor (workers/parse_raw_processor.py)<br/>TP, ADAPTER_DRIFT (NEEDS_REVIEW) & TPr Coordinator"]
        P_APP["APPLY_EVENT Processor (workers/apply_event_processor.py)<br/>T2 Coordinator, L1 Lock & Post-COMMIT Release Hint"]
    end

    subgraph DomainSvcs["خدمات المجال والعقود الضيقة (services/*)"]
        INTAKE["Intake & Ingestion Ops Services<br/>(intake_service.py, ingestion_ops_service.py)"]
        STEPS["Ingestion Pipeline Steps<br/>(Contract Validator, Branch Resolver, Status Mapper)"]
        OM["Order Core & State Engine<br/>(order_management_service.py -> apply_event)"]
        OEI["Narrow Order Existence Interface<br/>(4 Key Columns ONLY for Releaser - §9.2 / T45)"]
        BIZ["IAM, Partner Mapping, Order Query, Analytics & ML Services"]
    end

    subgraph PureEngines["المحركات النقية عديمة الحالة والاتصال (Pure Stateless Engines)"]
        ADAPT["Partner Adapters (adapters/*)<br/>parse(raw_bytes, ctx) -> list[CanonicalEvent]"]
        MLENG["ML Algorithms (ml/*)<br/>Pandas & Scikit-learn Pipelines"]
    end

    DATA["Models & Schemas (models/*, schemas/*)"]
    CORE["Core Infrastructure (core/config, database, rls, security, exceptions)"]

    HTTP --> INTAKE
    HTTP --> BIZ
    WRK --> DISP
    WRK --> MAINT
    DISP --> P_RAW
    DISP --> P_APP

    P_RAW --> ADAPT
    P_RAW --> DATA
    P_APP --> STEPS
    P_APP --> OM
    MAINT --> OEI
    MAINT --> DATA
    OM -.->|"Provides narrow read contract"| OEI

    INTAKE --> DATA
    STEPS --> DATA
    OM --> DATA
    OEI --> DATA
    BIZ --> MLENG
    BIZ --> DATA
    ADAPT --> DATA
    MLENG --> DATA
    DATA --> CORE
    INTAKE --> CORE
    DISP --> CORE
    OM --> CORE
    BIZ --> CORE
```

**قواعد التواصل الملزمة:**

1. **`Intake API` مفصولة كلياً عن `Adapters` و `Order Core`:** مسار `api/v1/ingest.py` يستدعي `intake_service` فقط، وينتهي عمله فور اعتماد `T1` أو `T1r`. لا يستورد `adapters/` ولا `order_management_service.py` ولا `workers/`.
2. **`Worker Runtime` لا يتصل بـ `Order Core` مباشرة:** تقتصر علاقة التنفيذ الخلفي ببيانات الطلبات على مسارين مضبوطين فقط:
   * `APPLY_EVENT Processor` يستدعي `order_management_service.apply_event(db, resolved_event)` داخل معاملة `T2` عبر `t2_session_factory`؛ وبعد نجاح `COMMIT` لنتيجة `CREATED` فقط، يجوز له تشغيل محاولة إطلاق فورية غير ملزمة للمنتظرين **خارج `T2`** عبر `queue_session_factory` (`§5.2`, `§9.2`).
   * `Releaser` (ضمن `workers/maintenance.py` على `queue_session_factory`) يستعلم حصراً عبر **واجهة وجود الطلب الضيقة (`Order Existence Interface`)** التي تكشف أعمدة المفتاح الأربعة فقط (`tenant_id`, `source_id`, `integration_id`, `external_order_id`) دون أي عمود تجاري (`§9.2`, `T45`).
3. **عزل طبقة البروتوكول:** لا تستورد `services/` أو `workers/` أو `adapters/` كائنات `FastAPI` (`Request`, `HTTPException`).
4. **العقد الفاصل بين `Ingestion` و `Order Core`:**
   * يُخرج `Adapter` كائن **`CanonicalEvent`** (يحمل `source_status_raw` فقط دون حالة موحدة، ويُخزن كجسم لمهمة `APPLY_EVENT`).
   * داخل `T2`، يبني `APPLY_EVENT Processor` (عبر `Branch Resolver` و `Status Mapper`) كائن **`ResolvedEvent`** ويمرره إلى `Order Core`.
   * تعيد `Order Core` كائن **`ApplyResult`** كقيمة مهيكلة (بما في ذلك `ORDER_NOT_FOUND` كقيمة طبيعية لا كاستثناء)، دون أن تلمس جداول المهام أو تنفذ `commit()`.
5. **حدود التواصل بين `IAM & Partner Mapping` و `Ingestion`:** تستهلك `Ingestion` هوية `Integration` واعتماداتها وبيانات `branches` و`branch_partner_mappings` **بالقراءة فقط** وفق قيود `Pre-Auth` و`T2`، بينما تختص `ingestion_ops_service.py` وحدها بالكتابة على `SourceStatusMapping` و`SourceConfig`.

---

### ب. مخطط تسلسل استقبال الـ Webhook (`Webhook Intake Flow — Pre-Auth Lookup, Rate Limit, T1 & T1r`)

يوضح المخطط التالي كيف يتم تطبيق الحرس الأولي للطلب (`415/413` وحدّ الـ IP الوقائي الاختياري)، ثم التحقق الأولي المقيد من بيانات الاعتماد قبل معرفة المؤسسة، فالتحقق من حد المعدل الخاص بالـ `Integration` بعد إثبات هويتها، وأخيراً الانتقال إلى سياق `RLS` الخاص بالمؤسسة لكتابة الحدث الخام ومهمته:

```mermaid
sequenceDiagram
    participant Src as External Delivery Source
    participant API as api/v1/ingest.py (Intake API)
    participant Svc as services/intake_service.py
    participant DB as PostgreSQL 18 (RLS Active)

    Src->>API: POST Webhook (Raw Bytes + Credential Identifier + HMAC & Timestamp Headers)
    API->>Svc: receive_webhook(db, headers, raw_bytes)
    Svc->>Svc: Check Content-Type == JSON (415), Size <= 256KB (413), Optional IP Guard (429)
    Note over Svc,DB: Phase 1 (Pre-Tenant Auth): Short read-only verification ended BEFORE opening T1 / T1r
    Svc->>DB: Narrow lookup of active non-revoked Integration credential by identifier -> End read tx
    Svc->>Svc: Verify HMAC-SHA256 over raw_bytes + 5-minute timestamp window (No tenant RLS injected yet)
    alt Unknown / Inactive Credential OR Invalid HMAC / Expired Timestamp
        Svc-->>API: Auth Failed (T1 / T1r never opened; zero rows written)
        API-->>Src: 401 Unauthorized
    else Authenticated Source (tenant_id, source_id, integration_id proven from credential)
        Svc->>Svc: Check Per-Integration Rate Limit (In-Process Approximate - A9)
        alt Per-Integration Rate Limit Exceeded
            Svc-->>API: Rate Limited (T1 / T1r never opened; zero rows written)
            API-->>Src: 429 Too Many Requests
        else Within Integration Rate Limit
            Svc->>Svc: Syntactic JSON Check ONLY (UTF-8, Valid JSON, Depth <= 64)
            alt Valid JSON Syntax (Fresh Persistence Transaction T1)
                Svc->>DB: BEGIN T1 + Inject Tenant RLS Context (ordura.current_tenant_id = tenant_id)
                Svc->>DB: INSERT Raw Event (raw_bytes, sha256, sig_fingerprint, state=RECEIVED) ON CONFLICT DO NOTHING
                alt New Raw Event Inserted (No Conflict)
                    Svc->>DB: INSERT Processing Job (type=PARSE_RAW, state=QUEUED)
                    Svc->>DB: COMMIT T1 (Durable before HTTP response; SET LOCAL auto-cleared)
                    Svc-->>API: Receipt(raw_event_id, status_code=202)
                    API-->>Src: 202 Accepted {"raw_event_id": "..."}
                else Conflict on UNIQUE(integration_id, sig_fingerprint) (IDM-5 / T03)
                    Note over Svc,DB: No new Raw Event or Processing Job inserted; persisted state unchanged
                    Svc->>DB: SELECT original raw_event_id by (integration_id, sig_fingerprint) -> End T1
                    Svc-->>API: Original Receipt(raw_event_id, status_code=202)
                    API-->>Src: 202 Accepted {"raw_event_id": "..."}
                end
            else Malformed JSON Syntax (Fresh Persistence Transaction T1r - Decision D1)
                Svc->>DB: BEGIN T1r + Inject Tenant RLS Context (ordura.current_tenant_id = tenant_id)
                Svc->>DB: INSERT Raw Event (raw_bytes, state=REJECTED, reason=MALFORMED_JSON) ON CONFLICT DO NOTHING
                alt New Raw Event Inserted (No Conflict)
                    Svc->>DB: INSERT Processing Job (type=PARSE_RAW, state=REJECTED, reason=MALFORMED_JSON)
                    Svc->>DB: COMMIT T1r (Never enters QUEUED - IN-3; SET LOCAL auto-cleared)
                    Svc-->>API: Receipt(raw_event_id, status_code=400)
                    API-->>Src: 400 Bad Request {"raw_event_id": "..."}
                else Conflict on UNIQUE(integration_id, sig_fingerprint) (D1 / IDM-5 / T03)
                    Note over Svc,DB: No new Raw Event or Processing Job inserted; original result unchanged
                    Svc->>DB: SELECT original raw_event_id by (integration_id, sig_fingerprint) -> End T1r
                    Svc-->>API: Original Receipt(raw_event_id, status_code=400)
                    API-->>Src: 400 Bad Request {"raw_event_id": "..."}
                end
            else Database Unavailable / Commit Failure
                Svc->>DB: ROLLBACK (Nothing persisted - IN-1)
                API-->>Src: 503 Service Unavailable (Source retries safely)
            end
        end
    end
```

---

### ج. مخطط تسلسل المعالجة الخلفية المستقلة (`Worker Processing Flow — TC, TP / ADAPTER_DRIFT / TPr, T2 & Immediate Release Hint`)

```mermaid
sequenceDiagram
    participant W as Worker Runtime & Lifecycle
    participant HB as Heartbeat Task (Autocommit Conn)
    participant P1 as PARSE_RAW Processor
    participant Adp as Pure Adapter (No DB)
    participant P2 as APPLY_EVENT Processor
    participant Steps as Validator + Branch + Mapper
    participant OM as Order Core (v1.1/v1.2)
    participant DB as PostgreSQL 18

    rect rgb(240, 248, 255)
        Note over W,DB: Stage A: Claim & Execute PARSE_RAW (Independent of HTTP)
        W->>DB: BEGIN TC (queue_session_factory / ordura_worker_queue) -> SELECT PARSE_RAW FOR UPDATE SKIP LOCKED
        W->>DB: UPDATE state=RUNNING, new attempt_token, lease=60s + INSERT Attempt -> COMMIT TC
        W->>HB: Start 20s Heartbeat loop on heartbeat_autocommit_engine (lease_expires_at > clock_timestamp())
        W->>P1: execute_parse_raw(job)
        P1->>DB: Read Raw Payload bytes & verify SHA-256 (parse_raw_session_factory + SET LOCAL job.tenant_id)
        P1->>Adp: parse(raw_bytes, integration_context)
        alt Adapter Succeeded -> list[CanonicalEvent]
            Adp-->>P1: list[CanonicalEvent] (carries source_status_raw ONLY)
            P1->>DB: BEGIN TP (parse_raw_session_factory, READ COMMITTED + SET LOCAL job.tenant_id)
            alt Prior APPLY_EVENT Jobs Have Mismatched adapter_version or Count (ADAPTER_DRIFT - T32)
                Note over P1,DB: Zero new APPLY_EVENT inserted; existing APPLY_EVENT rows untouched
                P1->>DB: CAS UPDATE PARSE_RAW -> NEEDS_REVIEW (ADAPTER_DRIFT) (L3: token, RUNNING, lease > clock_timestamp())
                P1->>DB: Update Attempt + Lock Raw Event (L4) & derive = NEEDS_REVIEW -> COMMIT TP
            else No Drift (Normal TP)
                P1->>DB: INSERT APPLY_EVENT jobs (CanonicalEvent, event_ordinal, ON CONFLICT DO NOTHING)
                P1->>DB: CAS UPDATE PARSE_RAW -> SUCCEEDED (L3: token, RUNNING, lease > clock_timestamp())
                P1->>DB: Update Attempt + Lock Raw Event (L4) & derive = PARSED -> COMMIT TP
            end
        else Permanent Parse Error (PARSE_ERROR / MISSING_FIELD / UNSUPPORTED_EVENT)
            Adp-->>P1: ParseError
            P1->>DB: BEGIN TPr (parse_raw_session_factory, READ COMMITTED + SET LOCAL job.tenant_id)
            P1->>DB: CAS UPDATE PARSE_RAW -> REJECTED (L3: token, RUNNING, lease > clock_timestamp())
            P1->>DB: Update Attempt + Lock Raw Event (L4) & derive = REJECTED -> COMMIT TPr
        end
        Note over P1,DB: On CAS == 0 rows OR Technical DB Failure before COMMIT -> Full ROLLBACK (Recovered via Lease/Reaper)
        W->>HB: Stop Heartbeat
    end

    rect rgb(245, 255, 245)
        Note over W,DB: Stage B: Claim & Execute Each APPLY_EVENT Independently (T2)
        W->>DB: BEGIN TC (queue_session_factory) -> Claim APPLY_EVENT (SKIP LOCKED) -> RUNNING + attempt_token -> COMMIT TC
        W->>HB: Start 20s Heartbeat on heartbeat_autocommit_engine (No lock conflict - T2 holds no L3 yet)
        W->>P2: execute_apply_event(job) [Uses stored CanonicalEvent ONLY - Zero Raw Payload access]
        P2->>DB: BEGIN T2 (t2_session_factory, READ COMMITTED, statement_timeout=15s, lock_timeout=5s, idle_tx=30s)
        P2->>DB: Early non-locking check -> SET LOCAL ordura.current_tenant_id = job.tenant_id (FIRST)
        P2->>DB: Read Integration under RLS & verify integration.tenant_id == job.tenant_id (AU-5)
        alt AU-5 Mismatch or Integration Not Visible in Tenant RLS (T45)
            Note over P2,DB: Zero Order Core read or write executed
            P2->>DB: CAS UPDATE APPLY_EVENT -> REJECTED (L3: job_id, attempt_token, RUNNING, lease > clock_timestamp())
            alt CAS Affected 1 Row
                P2->>DB: Update Attempt + Lock Raw Event (L4) & derive status -> COMMIT T2 (REJECTED)
            else CAS Affected 0 Rows
                P2->>DB: ROLLBACK T2 Completely
            end
        else AU-5 Verified
            P2->>Steps: 1. Contract Validator -> 2. Branch Resolver -> 3. Status Mapper (1-query active version)
            Steps-->>P2: ResolvedEvent (with mapped status & mapping_version)
            P2->>DB: Acquire Advisory Lock L1 on hash64(ordering_key)
            P2->>OM: apply_event(db, resolved_event) [Controlled narrow Order Core interface; reads after L1, locks L2, flush() ONLY, NO commit()]
            OM-->>P2: ApplyResult (e.g. CREATED / UPDATED / STATUS_APPLIED / ORDER_NOT_FOUND / ...)
            opt ApplyResult == ORDER_NOT_FOUND
                P2->>DB: Count WAITING_FOR_ORDER under L1 (<= 100 -> WAITING_FOR_ORDER 24h, else NEEDS_REVIEW)
            end
            P2->>DB: Final Fencing CAS on Job (L3): check job_id + attempt_token + RUNNING + lease > clock_timestamp()
            alt CAS Affected 1 Row
                P2->>DB: Update Attempt + Lock Raw Event (L4) & derive status (PARSED / SETTLED / NEEDS_REVIEW)
                P2->>DB: COMMIT T2
            else CAS Affected 0 Rows (Lease Lost / Reaped)
                P2->>DB: ROLLBACK T2 Completely (Zero Order side-effects persisted - LK-2)
            end
        end
        W->>HB: Stop Heartbeat
        opt ApplyResult == CREATED and T2 COMMIT Succeeded (Outside T2 - Non-Binding Acceleration)
            P2->>DB: Best-effort immediate release for ordering_key on queue_session_factory (CAS release_count=0 -> QUEUED)
            Note over P2,DB: Failure ignored safely; periodic 5s Releaser remains authoritative (I6)
        end
    end
```

---

## 5. المحور الثالث: حدود المعاملات، إدارة الجلسات، وبروتوكول PostgreSQL RLS

### أ. الخريطة الشاملة لحدود المعاملات وترتيب الأقفال (`Transaction Boundaries & Lock Ordering`)

لا توجد في النظام أي معاملة تمتد عبر مراحل الاستقبال والتحليل والتطبيق، ولا توجد أي معاملة تبقى مفتوحة أثناء انتظار العامل للمهام. كافة مقارنات الزمن تعتمد حصراً على ساعة قاعدة البيانات **`clock_timestamp()`** (وليس `now()` الثابتة منذ بداية المعاملة وفق `D15`)، وبمستوى عزل **`READ COMMITTED`**.

#### 1. جدول حدود المعاملات المعتمدة ومالك الـ `COMMIT` وسياق `RLS`

| رمز المعاملة | المرحلة / العملية | المنسق المالك لـ `BEGIN / COMMIT` ومصنع الجلسة | ما يدخل في المعاملة ذرياً (النتيجة الطبيعية عند النجاح) | سلوك الفشل والـ `Rollback` | سياق `PostgreSQL RLS` وحدود الصلاحية |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **`T1`** | استقبال حمولة سليمة نحوياً | `intake_service` *(ضمن طلب Intake HTTP)* | بعد انتهاء مرحلة التحقق الأولي وإثبات هوية الـ Integration واجتياز حد المعدل الخاص بها (`429`): معاملة حفظ جديدة تدرج `Raw Event` (بايتات خام، بصمتا الحمولة والتوقيع، `RECEIVED`) + مهمة `PARSE_RAW` بحالة `QUEUED`؛ ثم `COMMIT` قبل إرجاع `202`. | عند تعذر الحفظ: `ROLLBACK` كامل ولا يُخزّن شيء ويُردّ `503`. تعارض `UNIQUE(integration_id, signature_fingerprint)` لا ينشئ صفوفاً مكررة ويُرجع الإيصال الأول (`202`, `IDM-5`, `T03`). | لا يُحقن سياق المؤسسة قبل إثبات الهوية؛ تبدأ `T1` نظيفة بعد إغلاق `Pre-Auth` وتحقن `ordura.current_tenant_id` للمؤسسة الموثقة. |
| **`T1r`** | استقبال JSON فاسد نحوياً من مصدر موثّق (`D1`) | `intake_service` *(ضمن طلب Intake HTTP)* | بعد انتهاء مرحلة التحقق الأولي وإثبات هوية الـ Integration واجتياز حد المعدل الخاص بها (`429`): معاملة حفظ جديدة تدرج `Raw Event` بايتات + مهمة `PARSE_RAW` بحالة `REJECTED (MALFORMED_JSON)` مباشرةً دون دخول `QUEUED` + الحالة المشتقة `REJECTED`؛ ثم `COMMIT` قبل إرجاع `400`. | عند تعذر الحفظ: `ROLLBACK` كامل ويُردّ `503`. عند تعارض `UNIQUE(integration_id, signature_fingerprint)`: لا يُنشأ `Raw Event` أو `Job` مكرر، وتُحفظ النتيجة الأصلية، ويُرجع الـ `400` والإيصال الأول نفسه (`D1`, `IDM-5`, `T03`). | لا يُحقن سياق المؤسسة قبل إثبات الهوية؛ تبدأ `T1r` نظيفة بعد إغلاق `Pre-Auth` وتحقن `ordura.current_tenant_id` للمؤسسة الموثقة. |
| **`TC`** | استلام مهمة جاهزة (`Worker Claim`) | `workers/lifecycle.py` *(`queue_session_factory`)* | اختيار مهمة `QUEUED` (`run_at <= clock_timestamp()`) بـ `FOR UPDATE SKIP LOCKED` -> تحويلها إلى `RUNNING` + `attempt_token` عشوائي + `lease_expires_at (+60s)` + `attempt_no + 1` + إدراج سطر `Job Attempt History`؛ ثم **`COMMIT` فوري** قبل بدء العمل. | تبقى المهمة `QUEUED`؛ لا يُمسك أي قفل أثناء تنفيذ المعالج. | دور طابور العامل المقيّد (`ordura_worker_queue`): وصول طابور عابر للمؤسسات دون `SELECT` على `Raw Payload` أو الأعمدة التجارية للطلبات (`T45`). |
| **`HB`** | تجديد عقد المهمة (`Heartbeat`) | `workers/lifecycle.py` *(`heartbeat_autocommit_engine`)* | جملة `UPDATE` وحيدة كل `20s` (مهلة جملة `5s`) تمدد `lease_expires_at` بشرط `job_id` و `attempt_token` و `RUNNING` و `lease_expires_at > clock_timestamp()`. | عند `0 صفوف`: يرفع علامة `lease_lost` لإيقاف المعاملة الجارية طوعاً. لا يوقظ عقداً منتهياً (`LK-4`). | دور طابور العامل المقيّد على صف المهمة المملوكة فقط. |
| **`TP`** | تثبيت مخرجات تحليل الحمولة الخام أو إحالة `ADAPTER_DRIFT` | `workers/parse_raw_processor.py` *(`parse_raw_session_factory`)* | • **المسار الطبيعي:** إدراج مهام `APPLY_EVENT` بـ `CanonicalEvent` و`event_ordinal` (`ON CONFLICT DO NOTHING`) + `CAS` نجاح `PARSE_RAW -> SUCCEEDED` (`L3`) + تحديث المحاولة + تسوية `Raw Event` (`L4`) إلى `PARSED` ثم **`COMMIT`**.<br>• **مسار `ADAPTER_DRIFT` (`§7`, `T32`):** عند وجود مهام `APPLY_EVENT` سابقة لنفس `raw_event_id` باختلاف `adapter_version` أو العدد -> **لا تُنشأ مهام جديدة ولا تُعدّل المهام السابقة**، ويُحوّل `PARSE_RAW` بـ `CAS (L3)` إلى **`NEEDS_REVIEW (ADAPTER_DRIFT)`** + تحديث المحاولة + تسوية `Raw Event` (`L4`) إلى `NEEDS_REVIEW` ثم **`COMMIT`** (لا يُعامل كـ `REJECTED` ولا يُعاد تحليله تلقائياً). | **فقط عند تعطل المعاملة تقنياً قبل `COMMIT` أو فشل شرط الـ `CAS` (`0 صفوف`):** يحدث `ROLLBACK` كامل (لا مهام جزئية إطلاقاً) وتُستعاد المهمة وفق آلية الـ `Lease`. | دور `PARSE_RAW` المقيّد (`ordura_worker_parse`) بسياق مؤسسة واحد (`SET LOCAL ordura.current_tenant_id = job.tenant_id`؛ `Fail-Closed`): يقرأ `Raw Payload` لمؤسسة المهمة فقط دون أي وصول لجداول الطلبات التجارية أو `SourceStatusMapping`. |
| **`TPr`** | رفض حمولة أثناء `PARSE_RAW` (خطأ تحليل دائم) | `workers/parse_raw_processor.py` *(`parse_raw_session_factory`)* | **عند نجاح المعاملة:** يُعتمد (`COMMIT`) تحويل `PARSE_RAW` بـ `CAS` إلى `REJECTED` (`L3`) بسبب خطأ التحليل الدائم (`PARSE_ERROR` / `MISSING_FIELD` / `UNSUPPORTED_EVENT`) وتحديث المحاولة وتسوية `Raw Event` (`L4`) إلى `REJECTED` **كنتيجة مستقرة لا تُعاد تلقائياً ولا يدعمها `replay`**. *(متميزة عن `ADAPTER_DRIFT` التي تُعتمد `NEEDS_REVIEW` في `TP` وعن العطل التقني).* | **فقط عند تعطل المعاملة تقنياً قبل `COMMIT` أو فشل شرط الـ `CAS` (`0 صفوف`):** يحدث `ROLLBACK` وتُستعاد المهمة بعد انتهاء الـ `Lease`. | دور `PARSE_RAW` المقيّد بسياق `ordura.current_tenant_id = job.tenant_id` على جداول الاستقبال وحدها. |
| **`T2`** | تطبيق حدث موحّد واحد (`APPLY_EVENT`) | `workers/apply_event_processor.py` *(`t2_session_factory`)* | ضبط `SET LOCAL ordura.current_tenant_id = job.tenant_id` **أولاً**، ثم قراءة `Integration` ضمن نطاق `RLS` والتحقق من `integration.tenant_id == job.tenant_id` (`AU-5`) — وعند عدم التطابق يُعتمد رفض المهمة بـ `CAS -> REJECTED` وتحديث المحاولة وتسوية `Raw Event (L4)` دون أي قراءة أو كتابة في `Order Core` (`T45`). وعند التطابق: تحقق العقد + حل الفرع + `Status Mapping` + القفل الاستشاري `L1` + تنفيذ قواعد `Order Core` عبر واجهتها الضيقة المضبوطة (`L2` بـ `flush` فقط) أو حساب `WAITING_FOR_ORDER` + **`CAS` النهائي (`L3`)** + تحديث المحاولة + تسوية `Raw Event` (`L4`) ثم `COMMIT`. *(بعد نجاح `COMMIT` لنتيجة `CREATED`: يمكن تنفيذ محاولة إطلاق فورية غير ملزمة خارج `T2` عبر `queue_session_factory` — `§5.2`, `§9.2`, `I6`).* | `ROLLBACK` كامل عند أي خطأ مؤقت أو عند فشل الـ `CAS` (`0 صفوف` = محو تام لأي تعديل على الطلب). *(ملاحظة: فشل تطابق `AU-5` مع نجاح `CAS -> REJECTED` يُعتمد بـ `COMMIT` كنتيجة رفض نهائية دون أي أثر في `Order Core`).* | دور تطبيق الحدث (`ordura_worker_apply`): يضبط `SET LOCAL ordura.current_tenant_id = job.tenant_id` قبل فحص `AU-5`؛ **لا يمتلك صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية في `Order Core` ولا على `Raw Payload`**، وينفذ `Order Core` حصراً عبر واجهة تنفيذ ضيقة ومضبوطة تحقق `T45` وتحفظ ذرية `T2` *(يُحسم تمثيلها الفيزيائي في ERD — انظر `5.ج.6`)*. |
| **`TF`** | تسجيل الفشل المؤقت وجدولة التباعد (`Retry`) | `workers/lifecycle.py` *(`queue_session_factory`)* | `CAS` بشرط `job_id` و `attempt_token` و `state = RUNNING` يزيد `failed_attempts`؛ يعيدها لـ `QUEUED` بتباعد (`1m, 5m, 30m, 2h`) أو `NEEDS_REVIEW (RETRIES_EXHAUSTED)` عند المحاولة الخامسة + تحديث المحاولة + تسوية `Raw Event` (`L4`) ثم `COMMIT`. | إن فشل الـ `CAS` فالمهمة انتقلت لعامل آخر ولا يُكتب شيء. | دور طابور العامل المقيّد (`ordura_worker_queue`): جداول الطابور والمحاولات والأحداث الخام الوصفية فقط دون `Raw Payload` أو `Order Core`. |
| **`TR`** | مهام الصيانة الدورية (`Reaper`, `Releaser`, `Sweeper`, `Purger`) | `workers/maintenance.py` *(`queue_session_factory`)* | جمل مجموعية بدفعات صغيرة تستخدم `SKIP LOCKED` و `CAS` على صفوف المهام (`L3`)، يليها قفل وتسوية `Raw Event` (`L4`) بترتيب `raw_event_id` تصاعدياً ثم `COMMIT`. *(يشمل كذلك تسريع الإطلاق غير الملزم بعد `CREATED` خارج `T2`).* | `ROLLBACK` للدفعة الحالية فقط وتُعاد في الدورة التالية بأمان تام. | دور طابور العامل المقيّد (`ordura_worker_queue`): عمليات طابور عابرة للمؤسسات بسياسة `RLS` مخصصة للدور + واجهة وجود الطلب الضيقة (`4 أعمدة مفتاح فقط`) + صلاحية `Purger` لتصفير `Raw Payload` إلى `NULL` دون `SELECT` على بايتاته ولا على الأعمدة التجارية للطلبات (`T45`). |
| **`TM`** | الإجراءات اليدوية (`replay` و `resolve_review`) | `services/ingestion_ops_service.py` *(`http_session_factory`)* | قفل المهمة (`L3`) ثم الحدث الخام (`L4`) + انتقال الحالة بـ `CAS` + إدراج سطر `Ingestion Audit Log` إلزامي + تسوية `Raw Event`؛ مع فحص القيد المؤجل عند `COMMIT` (`AU-1`, `LF-3`). | `ROLLBACK` كامل: يستحيل حدوث انتقال يدوي بلا سطر `Audit` أو العكس. | `ROLE ordura_app` + فحص الصلاحية في Backend (`D5`) + `ordura.current_tenant_id` لمسؤول المؤسسة أو `ordura.is_platform_admin` لمدير المنصة المخول. |
| **`T-Portal`** | مسارات القراءة والإدارة للوحة المطعم والمنصة | مسار الـ API أو منسق الخدمة في `api/v1/*` *(`http_session_factory`)* | قراءة الطلبات/التحليلات/التنبؤات أو تعديل إعدادات الفروع والمستخدمين وربط المتاجر وتسجيل `security_audit_logs`. | `ROLLBACK` تلقائي عند فشل العملية (مع اعتماد سجل التدقيق الأمني قبل رفع `401/403` عند فشل الدخول). | `ROLE ordura_app` + `ordura.current_tenant_id` أو `ordura.is_platform_admin` أو `ordura.auth_email` (وفق `deps.py` و `auth.py`). |

#### 2. الترتيب العام الصارم للأقفال لمنع الـ `Deadlock` (`TX-3`)

كل معاملة في النظام تلتزم بأخذ ما تحتاجه من الأقفال بالترتيب التصاعدي التالي حصراً دون أي استثناء عكسي:

1. **`L1`:** القفل الاستشاري على مستوى المعاملة `pg_advisory_xact_lock(hash64(ordering_key))` — تأخذه `T2` فقط قبل أول قراءة لحالة الطلب.
2. **`L2`:** صفوف جداول `Order Core` بالترتيب: `Order` ثم `OrderItem` ثم `OrderStatusHistory` ثم `Order Content Revision` — تأخذها `T2` عبر `Order Core`.
3. **`L3`:** صف المهمة في `Processing Job` — يُؤخذ في الـ `CAS` النهائي داخل `T2`/`TP`/`TPr`/`TF`، وبـ `SKIP LOCKED` في `Reaper`/`Releaser`/`Sweeper`/`Purger`، ومباشرة في `TM` و `Heartbeat`.
4. **`L4`:** صف الحدث الخام في `Raw Event` — يُؤخذ دائماً أخيراً لتسوية الحالة المشتقة (وبترتيب `raw_event_id` تصاعدياً عند معالجة دفعة في `TR`).

---

### ب. قواعد مشاركة `AsyncSession` وفصل مصانع الجلسات (`Worker Session Separation`)

1. **التمرير الصريح وملكية القرار (`Explicit Session Passing & Caller Owns Commit`):**
   * تُمرر `db: AsyncSession` صراحةً كمعامل إلى الخدمات المشاركة في المعاملة الواحدة (مثل تمرير جلسة `T2` من `apply_event_processor` إلى `Contract Validator` و `Branch Resolver` و `Status Mapper` ثم `order_management_service.apply_event`).
   * المنسق الأعلى للمعاملة هو **الوحيد** الذي يستدعي `commit()` أو `rollback()`.
   * الخدمات الفرعية و `Order Core` تستخدم **`await db.flush()` فقط** عند الحاجة لفحص القيود أو توليد المعرفات دون إنهاء المعاملة أو إسقاط سياق `SET LOCAL`.
2. **حظر الجلسات الخفية ومشاركة الجلسات العابرة:**
   * لا يجوز لأي خدمة فرعية فتح `AsyncSessionLocal()` خفية داخل معاملة قائمة.
   * **يُحظر منعاً باتاً** تمرير جلسة HTTP (`Depends(get_db)`) إلى `Worker` أو إلى أي `BackgroundTasks`.
   * كل دورة استلام أو معالجة في `Worker` (`TC`، `TP`، `T2`، `TF`، `TR`) تحصل على جلسة واتصال مستقلين خاصين بتلك المعاملة وحدها، ولا تُتشارك جلسة واحدة بين مهمتي معالجة مستقلتين، كما يعمل `Heartbeat` على اتصال مستقل خاص به تماماً.
3. **مصانع الجلسات المعزولة بحسب الصلاحية (`Isolated Session Factories`):**
   * لمنع تسرب صلاحية قراءة `Raw Payload` عبر المؤسسات إلى مكونات الطابور، ولمنع وصول `PARSE_RAW` أو `Maintenance` إلى `Order Core`، يعتمد النظام خمسة مسارات اتصال ومصانع جلسات منفصلة بوضوح تام:
     * **`http_session_factory` (`AsyncSessionLocal` — دور `ordura_app`):** لمسارات الـ API الإدارية والتحليلية والعمليات اليدوية (`T-Portal`, `TM`)، ولجلب `Pre-Auth` الضيق وحفظ `T1`/`T1r` وفق ضوابط القسم `5.ج.2`.
     * **`queue_session_factory` (دور `ordura_worker_queue`):** يستخدمه `Job Lifecycle` (`TC`, `TF`) و`Maintenance` (`Reaper`, `Releaser`, `Sweeper`, `Purger`) والتسريع الاختياري بعد `CREATED`؛ يعمل بصلاحية طابور عابرة للمؤسسات **بدون أي صلاحية `SELECT` على عمود `Raw Payload` وبدون أي `SELECT` على الأعمدة التجارية في `Order Core`**، ولا يُستخدم أبداً لتشغيل `PARSE_RAW` أو `T2`.
     * **`heartbeat_autocommit_engine` (دور `ordura_worker_queue`، وضع `autocommit` بمهلة `5s`):** اتصال مستقل تماماً لـ `HB` لتمديد `lease_expires_at` على صف المهمة المملوكة فقط.
     * **`parse_raw_session_factory` (دور `ordura_worker_parse`):** يستخدمه `PARSE_RAW Processor` (`TP`, `ADAPTER_DRIFT`, `TPr`)؛ يفتح معاملة بمستوى `READ COMMITTED` ويحقن فوراً `SET LOCAL ordura.current_tenant_id = job.tenant_id` (`Fail-Closed`)، وبذلك **يُحظر على `PARSE_RAW` قراءة أي `Raw Payload` خارج مؤسسة المهمة الواحدة** كما يُحظر عليه الوصول إلى `Order Core` أو `SourceStatusMapping`.
     * **`t2_session_factory` (دور `ordura_worker_apply` / واجهة تنفيذ `Order Core` الضيقة والمضبوطة):** يستخدمه `APPLY_EVENT Processor` وحده؛ يفتح معاملة `T2` بمستوى `READ COMMITTED` ومهلات (`15s` / `5s` / `30s`)، **يضبط أولاً `SET LOCAL ordura.current_tenant_id = job.tenant_id` ثم يقرأ `Integration` ضمن نطاق `RLS` للتحقق من `AU-5`** (وعند التعارض يعتمد رفض المهمة `REJECTED` دون مساس بـ `Order Core`)، ولا يملك أي صلاحية قراءة على `Raw Payload`، **ولا يمتلك صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية في `Order Core`**، بل ينفذ عمليات `Order Core` حصراً عبر واجهة تنفيذ ضيقة ومضبوطة تحقق `T45` وتحافظ على ذرية `T2`.

---

### ج. تصميم سياقات `PostgreSQL RLS`، مصادقة الاستقبال ومحدد المعدل، والفصل الصلاحي لأدوار قاعدة البيانات

#### 1. الواقع المنفّذ حالياً في المرحلة الأولى (`[Implemented]`)

* في `backend/app/core/rls.py` وترحيل `001_initial_phase1_schema.py`، يوجد حالياً دور تطبيقي واحد غير مميز هو `ordura_app` (`NOSUPERUSER`, `NOBYPASSRLS`) يمنحه الترحيل الأول صلاحيات `SELECT, INSERT, UPDATE, DELETE` على جميع جداول `public` مع `ALTER DEFAULT PRIVILEGES` ومع تحكّم كامل عبر سياسات `RLS` ومتغيرات الجلسة المحصورة بالمعاملة (`is_local = true`): `ordura.current_tenant_id`، `ordura.is_platform_admin`، `ordura.auth_email`، و `ordura.current_partner_id`.
* بفضل `SET LOCAL` و `set_config(..., true)`، **تُمحى جميع متغيرات السياق والدور المحلي تلقائياً فور تنفيذ `COMMIT` أو `ROLLBACK`**، فلا يتسرب سياق أي مؤسسة أو مصدر عبر مجمع الاتصالات (`Connection Pool`). *(تنبيه للمرحلة 2: بسبب `ALTER DEFAULT PRIVILEGES ... TO ordura_app` في الترحيل `001`، يجب في ترحيل المرحلة القادمة سحب الصلاحيات الزائدة عن جداول الطابور و`Ingestion` حسب مصفوفة الأدوار أدناه).*

#### 2. سياق `RLS`، وحدود `Pre-Auth`، ومحدد المعدل ذو المستويين (`429`) في `Intake`

عند وصول طلب `Webhook` إلى `Intake API`، لا يُعرف `tenant_id` مسبقاً ولا يُسمح باستخراجه من جسم الطلب أو مساره، بل يجب إثباته من بيانات اعتماد الـ `Integration` وحدها (`§12.1`). ولمنع فتح معاملات كتابة قبل التحقق، ومنع هجمات استنزاف الحصة بانتحال المعرّف العلني، تنقسم بوابة الاستقبال إلى المراحل المتعاقبة التالية:

1. **فحص الشكل الأوّلي والحرس الوقائي للاتصال (قبل قاعدة البيانات):**
   * التحقق من `Content-Type == application/json` (`415`)، وحد الحجم `≤ 256 KB` (`413`).
   * **محدد معدل وقائي اختياري على مستوى الـ IP / مصدر الاتصال:** مفتاحه عنوان الـ IP أو الاتصال وليس معرّف الـ `Integration` غير الموثق، لمنع إغراق خط التحقق قبل المصادقة (`429`) دون لمس قاعدة البيانات.
2. **مرحلة التحقق الأولي للقراءة فقط (`Pre-Auth Verification — Ends Before Persistence Transaction`):**
   * **لا يُحقن أي سياق مؤسسة (`ordura.current_tenant_id`) خلال هذه المرحلة إطلاقاً** لأن هوية الـ `Integration` لم تثبت بعد.
   * يقدم المرسل في الترويسات معرّف الاعتماد غير السري مع توقيع `HMAC-SHA256` والطابع الزمني، فيُجري `Source Authenticator` عملية قراءة قصيرة ومحصورة بالمعرّف المقدم فقط لجلب سجل `Integration` النشط غير المبطل دون كشف بقية صفوف الجدول (ويُثبّت التمثيل الفيزيائي لآلية التحقق الضيقة في وثيقة **ERD**).
   * **تنتهي معاملة/خطوة التحقق الأولي وتُغلق بالكامل قبل التحقق التشفيري أو فتح أي معاملة حفظ.** ثم يتحقق `Source Authenticator` بالزمن الثابت (`hmac.compare_digest`) من التوقيع ونافذة الـ 5 دقائق؛ وعند أي فشل يُردّ `401` فوراً دون فتح `T1` أو `T1r` ودون تخزين أي بايت.
3. **محدد المعدل الخاص بكل `Integration` (`Per-Integration Rate Limit — A9`):**
   * **متى يُطبّق؟** **فقط بعد** نجاح مصادقة `HMAC` وإثبات هوية الـ `Integration`، وقبل فتح معاملة `T1` أو `T1r`، بحيث لا يستطيع أي طرف غير موثق استنزاف حصة شريك شرعي عبر انتحال معرّفه العلني.
   * **مفتاح الحد، السلوك، والآلية:** مفتاحه `integration_id` المثبت؛ وعند التجاوز يُردّ فوراً **`429 Too Many Requests`** دون فتح `T1`/`T1r` ودون كتابة أي صف في قاعدة البيانات.
   * **الدقة وحدود الحل الحالي (`A9`):** وفق القرار المعتمد **`A9`** في `Ingestion Pipeline v0.3.1.1`، يعمل العداد في الذاكرة المحلية لكل عملية خادم (`Approximate In-Process Rate Limiter` بنافذة منزلقة أو دلو رموز دون كتابة في PostgreSQL ودون إضافة `Redis` أو بنية خارجية). حده التنظيمي تقريبي لكل عملية (`N × limit` عند تشغيل `N` عمليات خادم)، وتُقاس العتبات العددية الدقيقة وتُضبط لاحقاً في مرحلة الاختبارات والـ `API Contracts` (`A11`).
4. **معاملة حفظ البيانات المستقلة تحت سياق المؤسسة (`Fresh Persistence Transaction T1 / T1r`):**
   * بعد اجتياز حد المعدل وإتمام الفحص النحوي لـ JSON (`UTF-8`، نحو سليم، عمق `≤ 64`)، تُفتح **معاملة كتابة جديدة ونظيفة (`BEGIN T1` أو `BEGIN T1r`)** يُحقن في مطلعها `set_config('ordura.current_tenant_id', str(tenant_id), true)`، فتُكتب صفوف `Raw Event` ومهمة `PARSE_RAW` تحت عزل `RLS` للمؤسسة المالكة حصراً ثم تُعتمد (`COMMIT`). وعند تعارض `UNIQUE(integration_id, signature_fingerprint)` في أيٍّ من `T1` أو `T1r`، لا يُنشأ `Raw Event` أو `Job` جديد وتُعاد النتيجة والإيصال الأصلي (`202` أو `400`) دون تغيير (`IDM-5`, `T03`).

#### 3. الفصل الصارم بين طبقات الهوية والصلاحيات (`Application Roles` vs `Permissions` vs `DB Roles` vs `RLS Policies`)

تلتزم معمارية ORDURA بعدم الخلط بين طبقات الحماية الأربع:

1. **أدوار المستخدمين في التطبيق (`Application Roles` في عمود `users.role` المنفّذ):** وهي القيم المثبتة في الكود الحالي (`PLATFORM_SUPER_ADMIN`، `RESTAURANT_ADMIN`، `BRANCH_SUPERVISOR`). وتُقرّر وثيقة المعمارية وجوب تثبيت المطابقة الحرفية بين هذه القيم وبين فئات جدول الصلاحيات في `Ingestion Pipeline v0.3.1.1 §12.2` قبل اعتماد `ERD` (بحيث تظل الصلاحيات الثلاث محظورة قطعياً على `BRANCH_SUPERVISOR` دون اختراع أسماء أدوار جديدة غير مثبتة).
2. **الصلاحيات النطاقية الدقيقة (`Granular Permissions` — `D5`, `D16`, `AU-3`, `A13`):** وهي `ingestion.replay` و`ingestion.resolve_review` و`ingestion.view_payload`؛ تُخزّن وتُفحص في طبقة الـ Backend (`services/ingestion_ops_service.py` و`deps.py`) شاملةً اشتراط التحقق من امتلاك الصلاحية صراحةً حتى لمدير المنصة، وتُثبّت طريقة تمثيلها في الجداول في وثيقة **ERD**.
3. **أدوار قاعدة البيانات (`PostgreSQL Database Roles`):** حسابات/أدوار تقنية تنفيذية في محرك PostgreSQL (`NOSUPERUSER NOBYPASSRLS`) تُفرض بها صلاحيات `GRANT / REVOKE` على الجداول والأعمدة والدوال حسب مبدأ الحد الأدنى (`ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`).
4. **سياسات الأمان على مستوى الصفوف (`PostgreSQL RLS Policies`):** قواعد SQL مرتبطة بكل `Database Role` عبر `CREATE POLICY ... TO <role>` وتعتمد على متغيرات الجلسة المحلية (`SET LOCAL`) لتحديد الصفوف المرئية داخل المعاملة.

#### 4. مصفوفة أدوار قاعدة البيانات ومسؤولياتها (`Database Role Matrix`)

> [!IMPORTANT]
> **لماذا لا يجوز استخدام الدور `ordura_app` بصلاحياته الحالية لتشغيل جلسات الـ `Worker`؟**  
> الدور `ordura_app` الحالي يملك صلاحية `SELECT` شاملة على كافة أعمدة الجداول في نطاق المؤسسة. في المقابل، تنص `Ingestion Pipeline v0.3.1.1` (`§9.2`, `§12.1`, `T45`) على أن **دور `Worker` لا يملك `SELECT` على أي عمود تجاري في جداول الطلبات، وله فقط واجهة وجود الطلب الضيقة بأعمدة المفتاح الأربعة**، كما يجب ألا تحصل عمليات الطابور (`TC`, `HB`, `TR`) على صلاحية قراءة `Raw Payload` عبر المؤسسات.

تثبّت هذه الوثيقة **المصفوفة المعيارية لأدوار قاعدة البيانات** وحدود كل دور قبل ترجمتها إلى جمل `DDL` و`GRANT` في وثيقة **ERD**:

| الدور المنطقي ومصنع الجلسة | نطاق المؤسسات وسياق `RLS` المطلوب | الجداول والبيانات المسموح قراءتها | عمليات الكتابة المسموحة | العمليات المحظورة قطعياً (`Least Privilege & T45`) |
| :--- | :--- | :--- | :--- | :--- |
| **`ordura_app`**<br>*(`http_session_factory` — بوابة المطعم والمنصة و`T-Portal` و`TM` و`Intake`)* | **مؤسسة واحدة** (`ordura.current_tenant_id`) أو مدير منصة (`ordura.is_platform_admin = 'true'`) أو سياق مصادقة ضيق (`ordura.auth_email` / `Pre-Auth` المقيد بالمعرّف). `Fail-Closed` عند غياب السياق. | جداول المرحلة 1 + الطلبات والتحليلات والتقارير + حالات الاستقبال والمهام و`CanonicalEvent` و`SourceStatusMapping` و`Ingestion Audit Log` + قراءة `Raw Payload` فقط عند استدعاء مسار محمي بصلاحية `ingestion.view_payload` في Backend (`T52`). | كتابات الإدارة للمطعم والفروع والمستخدمين و`Integration` والربط، و`T1`/`T1r`، ونشر `SourceStatusMapping`/`SourceConfig`، و`TM` (`replay`/`resolve_review` + `Ingestion Audit Log`). | يُمنع استخدامه في أي عملية `Worker`؛ ويُمنع من الكتابة المباشرة على جداول الطلبات أو تجاوز `TM` / `Append-Only Triggers`. |
| **`ordura_worker_queue`**<br>*(`queue_session_factory` & `heartbeat_autocommit_engine` — `TC`, `HB`, `TF`, `TR`, التسريع الفوري بعد `CREATED`)* | **عابر للمؤسسات (Multi-Tenant Queue Scope)** بموجب سياسات `RLS` مخصصة لدور الطابور على جداول الطابور والواجهة الضيقة فقط (دون الحاجة لـ `ordura.current_tenant_id` واحد). | الأعمدة الوصفية والحالوية في `Processing Job` و`Job Attempt History` و`Raw Event` **(باستثناء بايتات `Raw Payload`)** + **واجهة وجود الطلب الضيقة فقط** (`tenant_id`, `source_id`, `integration_id`, `external_order_id`). | استلام المهام (`TC`), تجديد `HB`, تسجيل الفشل (`TF`), استعادة `Reaper`, إطلاق `Releaser` والتسريع بعد `CREATED`, مهلة `Sweeper`, تسوية `derive (L4)`, وحذف/تصفير `Purger` (`SET Raw Payload = NULL` دون قراءته). | **حظر تام (`0 Columns`)** لـ `SELECT` على بايتات `Raw Payload` في `Raw Event`، وحظر تام لـ `SELECT / DML` على الأعمدة التجارية في `Order` و`OrderItem` و`OrderStatusHistory` و`Order Content Revision` (`T45`)، وحظر قراءة `users` وأسرار `Integration`. |
| **`ordura_worker_parse`**<br>*(`parse_raw_session_factory` — `PARSE_RAW`: `TP`, `ADAPTER_DRIFT`, `TPr`)* | **مؤسسة واحدة حصراً** (`SET LOCAL ordura.current_tenant_id = job.tenant_id`؛ `Fail-Closed` عند الغياب). | صف `Raw Event` شاملاً بايتات **`Raw Payload`** لمؤسسة المهمة فقط، وبيانات وصف `Processing Job` و`Job Attempt History` و`delivery_partners` اللازمة للتحليل. | إدراج مهام `APPLY_EVENT` بـ `CanonicalEvent` في `TP`, تحديث `PARSE_RAW` بـ `CAS (L3)` إلى `SUCCEEDED` أو `NEEDS_REVIEW (ADAPTER_DRIFT)` أو `REJECTED (TPr)`, تحديث المحاولة, وتسوية `Raw Event (L4)`. | **حظر تام** للوصول إلى `Raw Payload` لأي مؤسسة أخرى، وحظر تام للقراءة أو الكتابة على أي جدول من جداول `Order Core` أو `SourceStatusMapping` أو `users` أو أسرار `Integration`. |
| **`ordura_worker_apply`**<br>*(`t2_session_factory` — `APPLY_EVENT`: معاملة `T2`)* | **مؤسسة واحدة حصراً:** يضبط أولاً **`SET LOCAL ordura.current_tenant_id = job.tenant_id`** (`Fail-Closed`)، ثم يقرأ `Integration` ضمن نطاق `RLS` للتحقق من `integration.tenant_id == job.tenant_id` (`AU-5`)؛ وعند عدم التطابق يعتمد رفض المهمة `REJECTED` دون أي قراءة أو كتابة في `Order Core`. | `CanonicalEvent` المخزن في المهمة + `Integration` ضمن `RLS` (بدون أسرار) + `branches` و`branch_partner_mappings` و`SourceStatusMapping`/`SourceConfig` + استدعاء واجهة تنفيذ `Order Core` الضيقة والمضبوطة فقط *(لا يمتلك صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية في `Order Core`)*. | تنفيذ عمليات `Order Core` (`Order`, `OrderItem`, `OrderStatusHistory`, `Order Content Revision`) حصراً عبر واجهة التنفيذ الضيقة والمضبوطة المحسومة في `ERD` + `CAS` النهائي (`L3`) على `Processing Job` (بما في ذلك `REJECTED` عند تعارض `AU-5`) + تحديث المحاولة وتسوية `Raw Event (L4)`. | **حظر تام** لقراءة بايتات `Raw Payload` (`D14`)، وحظر تام لامتلاك صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية لجدول `Order` أو `OrderItem` أو `OrderStatusHistory` أو `Order Content Revision` (`T45`)، وحظر تام للوصول لأي صف خارج `job.tenant_id`. |

#### 5. تشغيل عمليات الطابور العابرة للمؤسسات بأمان تحت `PostgreSQL RLS`

تعمل معاملات `TC` (استلام المهمة التالية من أي مؤسسة) و`HB` و`TR` (`Reaper`, `Releaser`, `Sweeper`, `Purger`) عبر جميع المؤسسات ولا تملك `ordura.current_tenant_id` واحداً في الجلسة. لكي لا تعيد هذه الاستعلامات `0 صفوف` عند تفعيل `FORCE ROW LEVEL SECURITY` **ودون تعطيل `RLS` أو منح وصول تجاري واسع**:
* تُعرّف في وثيقة **ERD** سياسات `RLS` منفصلة ومصرح بها صراحةً لكل `Database Role` (`CREATE POLICY ... TO ordura_worker_queue`) على جداول `Processing Job` و`Job Attempt History` و`Raw Event` وواجهة وجود الطلب الضيقة، بينما تظل سياسات `ordura_app` و`ordura_worker_parse` و`ordura_worker_apply` مقيدة بـ `ordura.current_tenant_id` (`Fail-Closed`).
* يتكامل ذلك في PostgreSQL مع **حجب الصلاحيات العمودية والجدولية (`Column/Table REVOKE`)** بحيث لا يستطيع `ordura_worker_queue` قراءة عمود `Raw Payload` ولا أي عمود تجاري في `Order Core` حتى ضمن صلاحياته العابرة للمؤسسات.

#### 6. التوفيق المعماري بين تنفيذ `APPLY_EVENT → Order Core` في `T2` وشرط الاختبار `T45`

تنشأ الحساسية من التقاء متطلبين معتمدين: (1) وجوب تنفيذ `order_management_service.apply_event(db, resolved_event)` داخل معاملة `T2` لتطبيق قواعد `v1.1/v1.2` ذرياً، و(2) نص `Ingestion Pipeline v0.3.1.1` (`§9.2`, `§12.1`, `T45`) على أن دور الـ `Worker` لا يملك `SELECT` على أي عمود تجاري في جداول الطلبات، وله فقط واجهة وجود الطلب الضيقة بأعمدة المفتاح الأربعة (`Releaser`).

> [!IMPORTANT]
> **حدود `FORCE RLS` وصلاحيات `ordura_worker_apply` (`T45`):**  
> تقنية **`FORCE ROW LEVEL SECURITY` تصفّي الصفوف أفقياً حسب `tenant_id`، لكنها لا تكفي وحدها لمنع قراءة الأعمدة التجارية** إذا مُنح الدور صلاحية `SELECT` على جداول `Order Core`. وبالمثل، **لا يُعد مجرد فصل دور `ordura_worker_apply` بدون وراثة بديلاً كافياً عن ضمان `T45`** إذا بقي هذا الدور يمتلك `SELECT` مباشرة وعامة على الأعمدة التجارية للطلبات.

* **الحل المعماري الثابت في هذه الوثيقة:**
  1. يتم تجريد أدوار الطابور و`PARSE_RAW` (`ordura_worker_queue` و`ordura_worker_parse`) تجريداً تاماً من أي وصول لجدول الطلبات، مع حصر `Releaser` في **واجهة وجود الطلب الضيقة ذات أعمدة المفتاح الأربعة فقط** (`tenant_id`, `source_id`, `integration_id`, `external_order_id`).
  2. في بداية معاملة `T2` عبر `t2_session_factory` (`ordura_worker_apply`)، **يُضبط أولاً `SET LOCAL ordura.current_tenant_id = job.tenant_id`**، ثم يُقرأ سجل `Integration` ضمن نطاق `RLS` ويُتحقق من `integration.tenant_id == job.tenant_id` (`AU-5`)؛ وعند عدم التطابق أو عدم ظهور الربط في نطاق المؤسسة، تُرفض المهمة (`CAS -> REJECTED`) وتُعتمد (`COMMIT`) دون تنفيذ أي قراءة أو كتابة في `Order Core` (`T45`).
  3. **لا يمتلك دور `ordura_worker_apply` صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية في `Order Core` (`Order`, `OrderItem`, `OrderStatusHistory`, `Order Content Revision`)**؛ بل يتم الوصول إلى عمليات `Order Core` داخل `T2` حصراً عبر **واجهة تنفيذ ضيقة ومضبوطة (`Narrow Controlled Execution Interface`)** على نفس الاتصال والمعاملة، بحيث تحقق شرط `T45` وتحافظ على ذرية `T2` وعزل `RLS` للمؤسسة في آنٍ واحد.
  4. **القرار الفيزيائي المؤجل إلى `ERD`:** تُحسم في وثيقة **ERD** الآلية الفيزيائية الدقيقة في PostgreSQL لتنفيذ هذه الواجهة الضيقة والمضبوطة (مثل تغليف عمليات `Order Core` بدوال قاعدة بيانات ضيقة ومقيدة `SECURITY DEFINER` تخضع لسياق `RLS` المؤسسة أو آلية تحكم فيزيائية مكافئة لا تمنح `SELECT` عاماً على الأعمدة التجارية)، دون الإخلال بذرية `T2` أو استبدال `T45` بدور منفصل ذي `SELECT` مباشر.

```mermaid
flowchart TB
    subgraph IntakeFlow["مسار الاستقبال (Intake HTTP)"]
        IA1["1. Pre-Auth Narrow Read Step (No Tenant RLS Yet)<br/>Check 415/413/IP Guard -> Verify Integration HMAC -> Close Pre-Auth"]
        IA2["2. Per-Integration Rate Limit (A9) -> 429 if Exceeded<br/>Then Open Fresh Tx (T1 / T1r) with SET LOCAL ordura.current_tenant_id"]
        IA3["3. Persist Raw Event + PARSE_RAW (IDM-5 Duplicate Safe)<br/>COMMIT -> Context Wiped"]
        IA1 --> IA2 --> IA3
    end

    subgraph WorkerQueueFlow["مسار الطابور والصيانة (queue_session_factory / ordura_worker_queue)"]
        WQ1["Cross-Tenant Queue Scope under Role-Specific RLS<br/>NO SELECT on Raw Payload & NO SELECT on Commercial Orders (T45)"]
        WQ2["TC / HB / TF / Reaper / Sweeper / Purger + Narrow 4-Key Order Existence Interface (Releaser)"]
        WQ3["COMMIT Claim / Batch -> Safe Release Hint After CREATED"]
        WQ1 --> WQ2 --> WQ3
    end

    subgraph WorkerParseFlow["مسار التحليل (parse_raw_session_factory / ordura_worker_parse)"]
        WP1["Single-Tenant RLS: SET LOCAL ordura.current_tenant_id = job.tenant_id<br/>Reads Raw Payload Bytes for That Tenant ONLY"]
        WP2["Run Pure Adapter -> COMMIT TP / ADAPTER_DRIFT (NEEDS_REVIEW) / TPr (REJECTED)<br/>ZERO Access to Order Core or Status Mapping"]
        WP1 --> WP2
    end

    subgraph WorkerApplyFlow["مسار تطبيق الحدث الموحد (t2_session_factory / ordura_worker_apply)"]
        WA1["1. SET LOCAL ordura.current_tenant_id = job.tenant_id FIRST<br/>2. Read Integration under RLS & Verify AU-5 (Else COMMIT REJECTED, 0 Order Writes)"]
        WA2["Narrow Controlled Order Core Execution Interface inside T2<br/>(NO Direct General SELECT on Commercial Order Columns - T45; Mechanism in ERD)"]
        WA3["Final Fencing CAS (L3) + Derive Raw Event (L4)<br/>COMMIT or Full ROLLBACK -> Context Wiped"]
        WA1 --> WA2 --> WA3
    end
```

---

## 6. القيود والقرارات الإلزامية واجبة النقل إلى ERD والترحيل القادم

عند الانتقال من هذه الوثيقة إلى تصميم مخطط قاعدة البيانات التفصيلي (**ERD**) وترحيلات `Alembic` للمرحلة الثانية، **يجب نقل وتثبيت القيود المعمارية المعتمدة التالية دون إسقاط أي منها**:

### 1. قيد بقاء `CanonicalEvent` طوال عمر مهمة `APPLY_EVENT` (`D4`, `D14`, `RT-1`, `RT-2`)

يجب ألا يصبح `canonical_event` فارغاً أبداً طوال فترة الاحتفاظ بمهمة `APPLY_EVENT` (**سنة بعد آخر نشاط نهائي للمهمة**، وطوال بقاء `NEEDS_REVIEW` دون حسم، وسواء قبل تنظيف `Raw Payload` عند 90 يوماً أو بعده):

```sql
CHECK (
    job_type <> 'APPLY_EVENT'
    OR canonical_event IS NOT NULL
)
```

* **اختبار الإثبات الواجب إرفاقه عند التنفيذ:** اختبار قاعدة بيانات يحاول تنفيذ `UPDATE` لتفريغ `canonical_event = NULL` على مهمة `APPLY_EVENT` قائمة، ويتأكد من رفض محرك PostgreSQL للعملية فوراً.

### 2. حزمة القيود البنيوية الأخرى المعتمدة في `Ingestion Pipeline v0.3.1.1` للـ ERD

* **اكتمال حقول الحالة (`LF-4`):** قيود `CHECK` تفرض أن `state = 'RUNNING'` يستلزم وجود `attempt_token` و `locked_by` و `lease_expires_at` غير فارغة؛ وأن `state = 'WAITING_FOR_ORDER'` يستلزم `expires_at` و `ordering_key`؛ وأن `job_type = 'APPLY_EVENT'` يستلزم `ordering_key`؛ وأن `MALFORMED_JSON` يقترن بحالة `REJECTED` فقط (`IN-3`).
* **منع التكرار بقيود قاعدة البيانات (`D10`, `IDM-1`..`IDM-8`):**
  * `UNIQUE (integration_id, signature_fingerprint)` على `Raw Event` (`IDM-5`).
  * فهرس فريد جزئي يفرض مهمة `PARSE_RAW` واحدة لكل `raw_event_id`، وقيد `UNIQUE (raw_event_id, event_ordinal)` لمهام `APPLY_EVENT` (`IDM-4`).
  * فهرس فريد جزئي على `Job Attempt History`: `UNIQUE (job_id) WHERE outcome = 'SUCCEEDED'` (`IDM-6`).
  * `CHECK (release_count <= 1)` على المهام لمنع الإطلاق المزدوج من `WAITING_FOR_ORDER` (`IDM-8`, `WR-2`).
* **حراس الانتقال وعدم القابلية للتعديل (`Triggers`):**
  * Trigger على جدول المهام يفرض جدول الانتقالات المسموحة (`§4.2`)، ويمنع الخروج من `SUCCEEDED` و `CANCELLED`، ويتحقق بتأجيل إلى `COMMIT` من وجود سطر مطابق في `Ingestion Audit Log` لكل انتقال يدوي (`LF-3`, `AU-1`).
  * Trigger على `Raw Event` يمنع تعديل بايتات الحمولة إلا ضبطها إلى `NULL` بواسطة التنظيف (`IN-2`).
  * Trigger على `Ingestion Audit Log` وعلى إصدارات `SourceStatusMapping` المنشورة وعلى `OrderStatusHistory` يمنع `UPDATE` و `DELETE` (`AU-2`, `MP-4`, `IDM-2`)، و Trigger يحرس الأعمدة الثابتة للطلب (`IDM-7`).
* **فك الارتباط المرجعي للحذف الآمن بعد انتهاء الاحتفاظ (`D17`, `RT-4`):** حقلا `raw_event_id` و `job_id` في `Order Core` (`OrderStatusHistory` / `Order Content Revision`) يُعرّفان كمعرّفات `UUID` للتتبع **بدون `FOREIGN KEY`** حتى لا يعطّل حذف المهام والمحاولات والأحداث الخام (بعد **سنة من آخر نشاط نهائي للمهمة**) السجل الدائم للطلبات.
* **الفصل الفيزيائي لملكية `Integration` عن `SourceStatusMapping` / `SourceConfig` (`F-01`):** التزام `ERD` بقاعدة `Single Write Owner` بحيث لا تُدمج اعتمادات وحالة `Integration` (ملكية `IAM & Partner Mapping`) مع مؤشر `SourceConfig` وإصدارات `SourceStatusMapping` (ملكية `Ingestion`) في جدول واحد مشترك الكتابة.
* **واجهة وجود الطلب الضيقة وفصل أدوار وسياسات `PostgreSQL RLS` (`§9.2`, `T45`, `F-02`):**
  * توفير واجهة وجود الطلب الضيقة بأعمدة المفتاح الأربعة فقط لـ `Releaser`، وحجب صلاحية `SELECT` المباشرة والعامة على الأعمدة التجارية لجدول الطلبات (`Order`, `OrderItem`, `OrderStatusHistory`, `Order Content Revision`) عن جميع أدوار الـ `Worker` (`ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`) (`T45`)، وعدم الاكتفاء بـ `FORCE RLS` أو بفصل دور غير وريث ذي `SELECT` مباشر.
  * تصميم واجهة تنفيذ ضيقة ومضبوطة لعمليات `Order Core` داخل `T2` تتيح لـ `ordura_worker_apply` تنفيذ `apply_event` بذرية كاملة وتحت `RLS` المؤسسة مع بقاء `T45` محترماً، مع تعريف سياسات `FORCE ROW LEVEL SECURITY` مخصصة لكل `Database Role` (`CREATE POLICY ... TO <role>`) وصلاحيات `GRANT / REVOKE` الجدولية والعمودية، وسحب الصلاحيات الزائدة التي أورثتها `ALTER DEFAULT PRIVILEGES` لدور `ordura_app` في الترحيل `001`.

---

## 7. أنماط الكود القياسية مقابل الأخطاء المحظورة (Do's & Don'ts)

### أ. النمط الصحيح: تنفيذ `CAS` النهائي داخل `T2` مع عدم استدعاء `commit()` في `Order Core`

```python
# نمط مرجعي توضيحي لما سيُنفذ في: backend/app/workers/apply_event_processor.py [Planned]
async def run_t2_transaction(
    t2_session_factory: async_sessionmaker[AsyncSession],
    queue_session_factory: async_sessionmaker[AsyncSession],
    job_snapshot: ClaimedJobDTO,
) -> None:
    apply_result: ApplyResult | None = None

    async with t2_session_factory() as db:
        async with db.begin():  # READ COMMITTED + مهلات الجلسة (15s / 5s / 30s) مضبوطة
            # 1. ضبط سياق المؤسسة أولاً اعتماداً على job.tenant_id الموثوق (SET LOCAL)
            await bind_t2_tenant_context(db, job_snapshot.tenant_id)

            # 2. قراءة Integration ضمن نطاق RLS والتحقق من integration.tenant_id == job.tenant_id (AU-5)
            au5_matched = await verify_integration_matches_job_tenant_under_rls(
                db, job_snapshot.integration_id, job_snapshot.tenant_id
            )
            if not au5_matched:
                # تعارض AU-5: رفض المهمة REJECTED واعتماد الرفض دون أي قراءة أو كتابة في Order Core (T45)
                cas_rows = await execute_final_job_cas(
                    db,
                    job_id=job_snapshot.id,
                    attempt_token=job_snapshot.attempt_token,
                    target_state="REJECTED",
                    fields={"reason": "TENANT_INTEGRATION_MISMATCH"},
                )
                if cas_rows == 0:
                    raise LeaseLostRollbackSignal()
                await finalize_attempt_and_derive_raw_event(db, job_snapshot.raw_event_id, ...)
                return  # COMMIT للرفض النهائي فقط بلا أي أثر في Order Core

            # 3. التحقق من العقد -> حل الفرع -> تحويل الحالة (من CanonicalEvent المخزن فقط)
            resolved_event = await resolve_pipeline_steps(db, job_snapshot)

            # 4. القفل الاستشاري L1 قبل أي قراءة لحالة الطلب (TX-2)
            await acquire_ordering_advisory_lock(db, job_snapshot.ordering_key)

            # 5. استدعاء Order Core على نفس الجلسة عبر واجهتها الضيقة المضبوطة (flush() فقط، بلا commit)
            apply_result = await order_management_service.apply_event(db, resolved_event)

            # 6. معالجة الحاجة للانتظار تحت L1 إن كان الطلب غير موجود بعد
            target_state, extra_fields = await evaluate_post_apply_state(
                db, job_snapshot, apply_result
            )

            # 7. ضمان Fencing القطعي (L3): CAS في جملة UPDATE واحدة بساعة قاعدة البيانات
            cas_rows = await execute_final_job_cas(
                db,
                job_id=job_snapshot.id,
                attempt_token=job_snapshot.attempt_token,
                target_state=target_state,
                fields=extra_fields,
            )
            if cas_rows == 0:
                # فُقد العقد لصالح Reaper/عامل آخر -> التراجع الكامل عن كل أثر في Order Core!
                raise LeaseLostRollbackSignal()

            # 8. تحديث سطر المحاولة وقفل صف الحدث الخام (L4) لتسوية حالته المشتقة
            await finalize_attempt_and_derive_raw_event(db, job_snapshot.raw_event_id, ...)
            # الخروج بنجاح من كتلة db.begin() ينفذ COMMIT ذري واحد للكل!

    # 9. تسريع اختياري غير ملزم خارج T2 بعد نجاح COMMIT لنتيجة CREATED (§5.2 / §9.2 / I6)
    if apply_result is not None and apply_result.outcome == "CREATED":
        try:
            async with queue_session_factory() as qdb:
                async with qdb.begin():
                    await trigger_non_binding_immediate_release(qdb, job_snapshot.ordering_key)
        except Exception:
            # الفشل هنا لا يؤثر على إنشاء الطلب؛ يظل Releaser الدوري (5s) هو الضامن الأصيل (I6)
            logger.warning("Non-binding post-CREATED immediate release skipped", exc_info=True)
```

### ب. الأنماط المحظورة قطعياً (`Forbidden Anti-Patterns`)

```python
# [محظور 1]: تشغيل Adapter أو Order Management داخل مسار استقبال Webhook!
@router.post("/ingest/{partner_code}")
async def bad_intake_endpoint(payload: dict, db: AsyncSession = Depends(get_db)):
    dto = adapter.parse(payload)                   # <--- خطأ معماري جسيم!
    await order_service.apply(db, dto)             # <--- خطأ جسيم! المعالجة تمر عبر T1 -> PARSE_RAW -> TP -> APPLY_EVENT
    return {"status": "ok"}

# [محظور 2]: استخدام FastAPI BackgroundTasks كبديل عن طابور المهام الدائم في PostgreSQL!
background_tasks.add_task(process_webhook_in_memory, raw_bytes)  # <--- ممنوع! يفقد الأحداث عند توقف العملية

# [محظور 3]: إعادة قراءة Raw Payload أو تشغيل Adapter أثناء APPLY_EVENT أو Replay!
# يجب أن تعمل APPLY_EVENT و Replay حصراً على CanonicalEvent المخزن داخل المهمة (D14, RT-2).

# [محظور 4]: استخدام now() بدلاً من clock_timestamp() في شروط Lease أو مهلات الانتظار!
# now() تعيد وقت بدء المعاملة فتخترق ضمانة انتهاء العقد في المعاملات الطويلة (D15).

# [محظور 5]: استدعاء db.commit() داخل Order Core أو قفل صف المهمة L3 في بداية T2!
# قفل L3 مبكراً يحجب جملة الـ Heartbeat ويكسر الضمان LK-3.

# [محظور 6]: إطلاق WAITING_FOR_ORDER داخل T2، أو معاملة ADAPTER_DRIFT كـ REJECTED/ROLLBACK،
# أو استخدام queue_session_factory لقراءة Raw Payload عبر المؤسسات!
# الإطلاق الفوري بعد CREATED اختياري وخارج T2، و ADAPTER_DRIFT يُعتمد NEEDS_REVIEW بـ CAS (T32).
```

---

## 8. قائمة الفحص الإلزامية لمراجعة الكود (Architecture Enforcement Checklist)

يُحظر قبول أو دمج أي `Pull Request` في المراحل القادمة ما لم يجتز **الفحوص الخمسة عشر (15 بنداً)** التالية:

* [ ] **1. عزل `Intake API`:** لا يستدعي مسار الاستقبال أي `Adapter` أو `Contract Validator` أو `Branch Resolver` أو `Status Mapper` أو `Order Management`، بل يكتفي بـ `T1` (`202`) أو `T1r` (`400`).
* [ ] **2. عدم تنفيذ `Order Management` ضمن مسار HTTP:** كافة كتابات وتحديثات الطلبات تتم حصراً عبر عامل خلفي ينفذ معاملة `T2`.
* [ ] **3. حظر `BackgroundTasks` للمعالجة الأساسية:** وجود `Worker` مستقل يدير المهام الدائمة في PostgreSQL، وعدم استخدام `FastAPI BackgroundTasks` بديلاً عن `Processing Job`.
* [ ] **4. نقاء وحتمية `Adapters` و `ML`:** خلو `adapters/` و `ml/` تماماً من أي استيراد لـ `sqlalchemy` أو `AsyncSession` أو `fastapi` أو استدعاءات الشبكة أو الساعة، وإخراج `Adapter` للحالة الأصلية `source_status_raw` فقط (`MP-1`).
* [ ] **5. ملكية الكتابة الحصرية (`Single Write Owner`):** التزام كل خدمة بكتابة وتعديل الجداول المملوكة لوحدتها فقط وفق مصفوفة القسم 3-ب (شاملاً ملكية `IAM` الحصرية لهوية واعتمادات `Integration`، وملكية `Ingestion` الحصرية لـ `SourceStatusMapping` و`SourceConfig`، وملكية `Order Core` الحصرية لجداول الطلبات)، وعدم قراءة `Order Core` لجداول المهام أو الأحداث الخام.
* [ ] **6. استقلال معاملات `PARSE_RAW` و `APPLY_EVENT` وحسم `ADAPTER_DRIFT` و`Releaser`:** انفصال معاملة `TC` عن `TP`/`ADAPTER_DRIFT`/`TPr` وعن `T2`، وعدم فتح أي معاملة أثناء خمول العامل، واعتماد `ADAPTER_DRIFT` في `PARSE_RAW` بحالة `NEEDS_REVIEW` عبر `CAS` دون إنشاء أو تعديل مهام `APPLY_EVENT` (`T32`)، واعتماد خطأ التحليل الدائم بـ `REJECTED` في `TPr` دون إعادة تلقائية، وبقاء التسريع الفوري بعد `CREATED` خارج `T2` وغير ملزم (`D9`, `I6`).
* [ ] **7. التزام `Lease` و `Heartbeat` و `Fencing (CAS)`:** عدم قفل صف المهمة `L3` قبل الـ `CAS` النهائي في `T2` (`LK-3`)، وتشغيل `Heartbeat` على اتصال مستقل، والتراجع الكامل (`ROLLBACK`) عند فشل جملة الـ `CAS` النهائية (`LK-2`).
* [ ] **8. ترتيب الأقفال الصارم ومستوى العزل:** الالتزام بترتيب الأقفال `L1 → L2 → L3 → L4` دون استثناء (`TX-3`)، واستخدام `READ COMMITTED` وقراءة حالة الطلب بعد أخذ `L1` (`TX-2`)، واعتماد `clock_timestamp()` في كل شروط الزمن (`D15`).
* [ ] **9. انضباط `AsyncSession` ومنع الـ `Commit` المبكر:** عدم وجود أي `db.commit()` داخل `Order Core` أو الخدمات الفرعية، وعدم تمرير جلسات HTTP إلى العمال.
* [ ] **10. فصل مرحلة التحقق الأولي ومحدد المعدل عن الحفظ في `Intake`:** عدم حقن `ordura.current_tenant_id` قبل إثبات هوية الـ `Integration`، وإنهاء مرحلة `Pre-Auth` وإغلاقها قبل فتح `T1` أو `T1r`، وتطبيق حد المعدل الخاص بالـ `Integration` (`429`, `A9`) **بعد** نجاح `HMAC`، وإرجاع الإيصال الأصلي في `T1` و`T1r` عند تعارض بصمة التوقيع (`IDM-5`, `T03`).
* [ ] **11. عزل `RLS` وفصل مصانع الجلسات وأدوار العمال (`T45` & `AU-5`):** ضبط `SET LOCAL ordura.current_tenant_id = job.tenant_id` (`is_local = true`) **أولاً** في `T2` قبل قراءة `Integration` والتحقق من `AU-5` (واعتماد `REJECTED` عند التعارض دون لمس `Order Core`)، والفصل الصارم بين `queue_session_factory` (لا قراءة لـ `Raw Payload` ولا لأعمدة الطلبات التجارية) و`parse_raw_session_factory` (`job.tenant_id` لـ `Raw Payload` فقط) و`t2_session_factory` (دون امتلاك `SELECT` مباشرة وعامة على الأعمدة التجارية في `Order Core`، مع استدعائها عبر واجهة التنفيذ الضيقة والمضبوطة فقط)، واقتصار `Releaser` على واجهة وجود الطلب ذات الـ 4 أعمدة (`T45`)، وعدم الخلط بين أدوار التطبيق والصلاحيات النطاقية وأدوار قاعدة البيانات.
* [ ] **12. بقاء `CanonicalEvent` طوال صلاحية `APPLY_EVENT`:** وجود قيد `CHECK (job_type <> 'APPLY_EVENT' OR canonical_event IS NOT NULL)` وعدم مساس `Purger` بـ `CanonicalEvent` عند تنظيف الـ 90 يوماً (`RT-1`).
* [ ] **13. اتساق سياسة الاحتفاظ واستثناء `NEEDS_REVIEW`:** تنظيف `Raw Payload` بعد 90 يوماً من `received_at` فقط للوحدات المنتهية بالكامل، وحذف المهام والمحاولات والحدث الخام بعد **سنة من آخر نشاط نهائي للمهمة**، مع عدم تنظيف أو حذف أي وحدة تضم مهمة غير منتهية أو `NEEDS_REVIEW` قبل حسمها (`D4`, `RT-5`).
* [ ] **14. استقلال `Replay` عن `Raw Payload`:** اقتصار `replay` على مهام `APPLY_EVENT` (`REJECTED` / `NEEDS_REVIEW`) بالاعتماد على `CanonicalEvent` المخزن دون اشتراط بقاء `Raw Payload` أو فحص `payload_purged_at`، ومنع `replay` لمهام `PARSE_RAW` (`RT-2`, `A3`).
* [ ] **15. حتمية التدقيق اليدوي (`TM`) وحماية `Raw Payload`:** تنفيذ `replay` و `resolve_review` مع سطر `Ingestion Audit Log` في معاملة `TM` واحدة (`D5`, `AU-1`)، وتقييد عرض البايتات الخام بصلاحية `ingestion.view_payload` ونطاق المؤسسة مع تسجيل المحاولات في سجل التطبيق دون طبع الحمولة أو الأسرار (`D16`, `§12.4`).

---

## 9. المسائل الفيزيائية المؤجلة للبتّ فيها في ERD وعقود APIs (Open Decisions)

بعد إغلاق الملاحظات المعمارية (`F-01` إلى `F-06`) وحسم حدود الملكية المنطقية ومصفوفة الأدوار وفصل جلسات العمال على المستوى المعماري، تقتصر المسائل المؤجلة على **تفاصيل التمثيل الفيزيائي في `ERD` وعقود الواجهات البرمجية في `API Contracts`** وفق القسم `17` من `Ingestion Pipeline v0.3.1.1`:

1. **ERD — التمثيل الفيزيائي لكيان `Integration` المنفصل عن `SourceConfig` وآلية استعلام `Pre-Auth` الضيقة (وتحديث `ADR-003`):**
   * *لماذا أُجّل؟* حُسمت الملكية المنطقية في هذه الوثيقة (`IAM` تملك `Integration` واعتماداته، و`Ingestion` تملك `SourceStatusMapping` و`SourceConfig`)؛ أما تصميم الأعمدة الفيزيائية وكيفية مواءمة جدول `partner_api_credentials` من المرحلة 1 فمكانه الطبيعي وثيقة `ERD`.
   * *ما الذي يجب حسمه تالياً؟* تحديد أعمدة كيان `Integration` (ربط `tenant_id` بالمصدر وحالة التكامل وبيانات `HMAC`)، فصله فيزيائياً عن جدول `SourceConfig` / `SourceStatusMapping`، اختيار الآلية الفيزيائية في PostgreSQL للاستعلام الأولي الضيق في `Pre-Auth` (متغير جلسة مؤقت مقيد بالمعرّف على غرار `ordura.auth_email` أم دالة تحقق ضيقة النطاق)، وتوثيق تعديل `ADR-003` عبر `ADR` تكميلي.
2. **ERD — التمثيل الفيزيائي لواجهة تنفيذ `Order Core` الضيقة وأدوار وسياسات `PostgreSQL` (`DDL / RLS / T45`):**
   * *لماذا أُجّل؟* حُسمت المتطلبات المعمارية والأمنية: `ordura_worker_queue` و`ordura_worker_parse` و`ordura_worker_apply` لا تملك صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية لـ `Order Core`، ولا يكفي `FORCE RLS` أو مجرد فصل دور غير وريث ذي `SELECT` مباشر لتحقيق `T45`؛ بينما صياغة أوامر `CREATE ROLE / GRANT / REVOKE / CREATE POLICY` والدوال الضيقة مرتبطة مباشرة بأسماء الجداول والأعمدة الفيزيائية في `ERD`.
   * *ما الذي يجب حسمه تالياً؟* اختيار وتصميم الآلية الفيزيائية الدقيقة في PostgreSQL للواجهة التنفيذية الضيقة والمضبوطة التي تستدعيها `ordura_worker_apply` داخل `T2` لتنفيذ عمليات `Order Core` بذرية كاملة وتحت `RLS` المؤسسة دون منح `SELECT` عام على الأعمدة التجارية (`T45` — مثل دوال قاعدة بيانات ضيقة ومقيدة `SECURITY DEFINER` أو آلية تحكم فيزيائية مكافئة)، وتثبيت واجهة `Releaser` ذات أعمدة المفتاح الأربعة فقط، وتعريف سياسات `RLS` المخصصة لدور `ordura_worker_queue`، وسحب الصلاحيات الزائدة التي أورثتها `ALTER DEFAULT PRIVILEGES` لـ `ordura_app` في الترحيل `001`.
3. **ERD — تثبيت الأسماء الفيزيائية بـ `snake_case`، ومطابقة أدوار `users.role`، وتمثيل الصلاحيات الثلاث (`D5`, `D16`):**
   * *لماذا أُجّل؟* تسمية الجداول والأعمدة والفهارس الجزئية وجدول إسناد الصلاحيات جزء أصيل من مخطط `ERD` (`§17`).
   * *ما الذي يجب حسمه تالياً؟* تثبيت الأسماء الفيزيائية للكيانات التسعة المخططة (`Raw Event`, `Processing Job`, `Job Attempt History`, `SourceStatusMapping`, `SourceConfig`, `Ingestion Audit Log`, `Order`, `OrderItem`, `OrderStatusHistory`, `Order Content Revision` وفق `Canonical Order Model v1.1/v1.2`)، وتثبيت جدول المطابقة الحرفي بين أدوار `users.role` المنفذة (`PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`) وأدوار جدول `§12.2` (`T42`)، وحسم تمثيل منح الصلاحيات الثلاث (`ingestion.replay`, `ingestion.resolve_review`, `ingestion.view_payload`).
4. **API Contracts — مسارات الاستقبال والواجهات الإدارية وضبط العتبات العددية وتحديث المسودات الأقدم:**
   * *لماذا أُجّل؟* تفاصيل الترويسات ومسارات الـ REST وصيغ أخطاء `4xx` والعتبات العددية لمحدد المعدل لا تؤثر على حدود الوحدات أو المعاملات أو تصميم الجداول.
   * *ما الذي يجب حسمه تالياً؟* توثيق مسارات الاستقبال وإيصال الحالة وإجراءات المراجعة، وترويسات التوقيع، وأشكال استجابات `4xx`، وعتبات `Rate Limiting` الأولية القابلة للقياس (`A9`, `A11`)، ثم تحديث مسودة `docs/project/INTEGRATION_CONTRACT.md` والفقرة `5-أ` في `system_design.md` بعد اعتماد `ERD` وعقود APIs (`§17`).
