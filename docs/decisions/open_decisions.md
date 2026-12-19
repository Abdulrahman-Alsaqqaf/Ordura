# سجل القرارات المعمارية المفتوحة للنقاش (Open Decisions Tracking)
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **تحديث الحالة (2026-12-19):** تم حسم واعتماد حزمة القرارات المعمارية للمرحلة 0 والمرحلة 1 رسمياً، وكذلك قرارات التخطيط المعمارية `OAD-01` .. `OAD-07` الخاصة بـ `Phase 3 — Backend Prep` (انظر القسم 1-A). أُغلقت `Phase 3 Backend Prep` ببوابة التحقق الحي `B0-Template → B0 → B1 → B2` (`PASS`، حدثت قبل PR #8 ولم يُعِد PR #8 أو PR #11 تشغيلها)، ودُمجت مخرجاتها وحزم التوثيق والتشغيل اللاحقة في `main @ 02546f2f66f15ea548cd98da90f29ffab6659f39` عبر **PR #6** (`1745062`)، و**PR #7** (`e51592c`)، و**PR #8** (`9e347f8`)، و**PR #9** (`8066ca7` — [`phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md))، و**PR #10** (`658189f` — حزمة تسليم وتوثيق الواجهة الأمامية `Frontend Handoff v1.1` فقط)، و**PR #11** (`02546f2` — `scripts/run_offline_tests.py` و[`ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md)). ولم يبدأ تنفيذ `Phase 3 Frontend` (`Slice F0`) بعد، وتظل حالة `Frontend Live Mode = Not Verified`.\
> هذا الملف مخصص لحصر وتتبع أي قرارات جديدة تطرأ أثناء مراحل التخطيط والتنفيذ قبل اعتمادها.

---

## 1. القرارات التي تم حسمها واعتمادها حديثاً (Resolved Decisions)

تم حسم القرارات الأساسية وفق التوجيهات الرسمية وتوثيقها في سجلات القرارات المعمارية المعتمدة:

| مسألة القرار | الحالة | الوثيقة المعتمدة | ملخص القرار الحاسم |
| :--- | :--- | :--- | :--- |
| **1. نطاق المنصة والمعمارية النمطية** | **معتمد (Accepted)** | [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md) | ORDURA منصة تكامل بيانات وتحليلات؛ اعتماد Modular Monolith مع Python/FastAPI و PostgreSQL، وتطبيق نمط لقطة الأصناف. |
| **2. نمط استقبال البيانات (Webhooks vs Polling)** | **معتمد (Accepted)** | [`ADR-002`](./ADR-002-webhook-ingestion-and-polling-deferral.md) | استقبال البيانات عبر Webhooks فقط في MVP، مع إبقاء المحولات مهيأة لدعم Polling مستقبلاً. |
| **3. إدارة مفاتيح الشركاء ومطابقة الفروع** | **معتمد (Accepted)** | [`ADR-003`](./ADR-003-partner-api-key-and-branch-mapping.md) | مفتاح تكامل مخصص لكل شركة توصيل مع التحقق عبر `branch_partner_mappings`، وتطبيق أقل الصلاحيات والتدوير والإبطال. |
| **4. التعامل مع الأحداث المتأخرة وغير المرتبة** | **معتمد (Accepted)** | [`ADR-004`](./ADR-004-out-of-order-events-and-state-resolution.md) | حفظ الأحداث بسجل تاريخي، وفصل `event_timestamp` و `received_at`، ومنع ارتداد الحالة، وعدم الاعتماد على التوقيت بمفرده في الحالات المشكوك فيها. |
| **5. استراتيجية الاستعلامات التحليلية** | **معتمد (Accepted)** | [`ADR-005`](./ADR-005-direct-indexed-analytics-queries.md) | استعلامات مباشرة مفهرسة في MVP، وتأجيل التجميع المسبق إلى حين ثبوت الحاجة الفعلية عبر قياسات الأداء. |
| **6. فرادة البريد الإلكتروني (Global Email Uniqueness)** | **معتمد (Accepted)** | [`phase1_schema_spec.md`](../architecture/phase1_schema_spec.md) | فرض فرادة البريد الإلكتروني على مستوى المنصة بالكامل عبر فهرس غير حساس لحالة الأحرف `UNIQUE(LOWER(email))`. |
| **7. سجل التدقيق الأمني (Security Audit Logs)** | **معتمد (Accepted)** | [`phase1_schema_spec.md`](../architecture/phase1_schema_spec.md) | إنشاء جدول مبسط وتراكمي غير قابل للتعديل (`Append-Only`) باسم `security_audit_logs` لتسجيل الأحداث الأمنية والإدارية الحساسة. |
| **8. طابور PostgreSQL الدائم وكيان `Integration` المؤسسي** | **معتمد (Accepted)** | [`ADR-006`](./ADR-006-durable-pg-queue-and-tenant-integration.md) | استبدال `FastAPI BackgroundTasks` بطابور مهام دائم في PostgreSQL وعامل مستقل، وتحديث `ADR-003` لكيان `Integration` المرتبط بالمؤسسة (`tenant_id + source_id`) مع حدود الملكية و`T45`. |
| **9. معمارية الواجهة الخلفية وهيكل المشروع (`v0.1.2`)** | **معتمد رسمياً (Approved)** | [`Backend Architecture v0.1.2`](../architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md) | اعتماد المرجع المعماري الرسمي للـ Backend (حدود الوحدات، تخطيط المشروع، معاملات `T1/T1r/T2`، ترتيب `SET LOCAL -> AU-5`، وأدوار العامل وعزل `RLS`). |

---

## 1-A. قرارات `Phase 3 Backend Prep` (`OAD-01` .. `OAD-07`)

اعتمدها المعماري ضمن `ordura_phase3_backend_prep_plan_v1.0.3.md` (`v1.0.3 Final Clarified`، اعتماد `2026-12-17`، [`docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md`](../planning/ordura_phase3_backend_prep_plan_v1.0.3.md))، ونُفّذ منها ما يخص `P3-BP-1..3` وفق الجدول. **التمييز بين «اعتماد القرار» و«تنفيذ العنصر المرتبط به» إلزامي:**

| الرمز | الموضوع | القرار المعتمد | حالة القرار | حالة التنفيذ |
| :---: | :--- | :--- | :---: | :--- |
| **`OAD-01`** | تطبيع الكتالوج ومعرّفات الشركاء | تطبيع حتمي لأسماء الكتالوج مع حفظ `ZWJ`/`ZWNJ`، وفصل دلالة `external_item_id` (سياسة مفاتيح روابط الكتالوج) عن اسم الصنف | `Approved` | منفّذ ضمن `P3-BP-1` (ويُستخدم في `P3-BP-3`) ومدموج في `main` (**PR #7**) |
| **`OAD-02`** | صلاحيات الكتالوج (`Catalog RBAC`) | `RESTAURANT_ADMIN`: قراءة وكتابة؛ `BRANCH_SUPERVISOR`: قراءة فقط؛ `PLATFORM_SUPER_ADMIN`: `403` دائماً | `Approved` | منفّذ ضمن `P3-BP-1` و`P3-BP-2` ومدموج في `main` (**PR #7**) |
| **`OAD-03`** | موضع حل الكتالوج في `APPLY_EVENT` | `Option 1A`: حل الكتالوج قبل `L1`، مع حفظ النتيجة فقط عند الإنشاء أو استبدال المحتوى فعلياً | `Approved` | منفّذ ضمن `P3-BP-3` ومدموج في `main` (**PR #7**) |
| **`OAD-04`** | التعبئة التاريخية (`Historical Backfill`) | `Deferred — P3-BP-4 Historical Backfill`؛ لا تعديل لبيانات تاريخية ولا `Migration 007` | `Approved (Deferred)` | **غير منفّذ (`Deferred`)** — قرار تأجيل وليس عملاً منفذاً |
| **`OAD-05`** | عقد `OrderItemDTO` | يبقى دون `menu_item_id` طوال التسلسل الأساسي `P3-BP-1..3` | `Approved` | مُحافَظ عليه في `main` (لا تغيير في العقد) |
| **`OAD-06`** | بادئة مسارات الكتالوج | بادئة موحدة `/api/v1/catalog/` مع تحديث جرد الـ API المتوافق (`scripts/check_api_inventory.py`) | `Approved` | منفّذ ضمن `P3-BP-1` و`P3-BP-2` ومدموج في `main` (**PR #7** — `21` عملية OpenAPI) |
| **`OAD-07`** | `GET /api/v1/catalog/unmapped-items` | `Alternative A1` — تأجيل المسار بالكامل خارج التسلسل الأساسي (لا `A2`، لا `B`، لا `Migration 007`) | `Approved (A1)` | **غير منفّذ (`Deferred`)** — مسار `/unmapped-items` مؤجَّل |

> **تنبيه تمييز حرفي:** رموز `OAD-0X` (قرارات تخطيط `Phase 3 Backend Prep`) مستقلة تماماً عن رموز `OD-0X` الواردة في `ERD v0.1 §12.1` وسجل الحالة (`PROJECT_STATUS.md §6-ب`). فـ `OAD-04` لا علاقة له بـ `OD-04`، و`OAD-07` (مسار `unmapped-items`) لا علاقة له بـ `OD-07` (بروتوكول توقيع الـ Webhook الإنتاجي). لم تُحوَّل أي حالة `OD-0X` استناداً إلى تشابه الرمز.

### قرارات مؤجلة أو بانتظار قرار/تفويض مستقل بعد إغلاق `Phase 3 Backend Prep`

| العنصر | الحالة |
| :--- | :--- |
| `P3-BP-4 — Historical Backfill` (`OAD-04`) | `Deferred` — يحتاج قراراً معمارياً وتفويضاً مستقلين |
| `GET /api/v1/catalog/unmapped-items` (`OAD-07 A1`) | `Deferred` — لا `A2` ولا `B` دون قرار معماري مستقل |
| أي `Migration 007` مستقبلية | لا وجود لها في خط الأساس الحالي (`Migrations 001–006`)؛ تحتاج قراراً معمارياً مستقلاً |
| `Phase 3 Frontend — Arabic RTL SPA` | دُمجت حزمة التوثيق والتسليم `Frontend Handoff v1.1` عبر **PR #10** (`frontend/`، `Mock Mode` موثق) — **لم يبدأ تنفيذ `Slice F0` بعد و`Frontend Live Mode = Not Verified`** |

---

## 2. المسائل المعمارية المفتوحة للمراحل القادمة (Open Items for Future Sprints)

المسائل التالية مؤجلة للدراسة والمفاضلة عند بدء الشرائح الخاصة بها:

### أ. بروتوكول توقيع الـ Webhook الإنتاجي (`OD-07` — Production Webhook Signature Protocol)
* **السياق:** لكل شركة توصيل أسلوب مختلف في توقيع الحمولات (مثل `HMAC-SHA256` أو توكن ثابت في الترويسة).
* **الخيارات:**
  - دعم توقيع مرن يتم ضبطه لكل شركة في إعدادات محولها (`Adapter Settings`).
  - توفير وثيقة مواصفات قياسية خاصة بـ ORDURA تلتزم بها الشركات عند الربط المباشر.
* **الحالة:** **`Deferred / Future Work`** — يُستخدم `ORDURA-DEV-AUTH-v1` في بيئة التطوير فقط (معطّل قاطعاً في الإنتاج) وهو **ليس** بروتوكولاً إنتاجياً؛ ولم يُحسم بروتوكول الإنتاج المستقل بعد، ويبقى مؤجلاً إلى قرار معماري مستقل. (`OD-07` مختلف عن `OAD-07`.)

### ب. صيغ تصدير التقارير في لوحة المطعم (Reporting Export Formats)
* **السياق:** دعم تصدير البيانات التحليلية لمدير المطعم (Excel / CSV / PDF).
* **الحالة:** `Pending — Phase 4 (Analytics Module)` (مجدول للحسم في المرحلة 4 — وحدة التحليلات ولوحة التحكم؛ لم يُحسم ضمن Stage C).
