# ORDURA — Phase 3 Backend Prep: Final Architecture Decision & Execution Plan v1.0.3 (Final Clarified)

> **نوع الوثيقة:** الخطة المعمارية والتنفيذية النهائية المعتمدة (`v1.0.3 — Final Clarified`)\
> **حالة الوثيقة والتفويض:** **`PLANNING BASELINE APPROVED — IMPLEMENTATION NOT YET AUTHORIZED`** (الاعتماد المعماري لخط أساس التخطيط: **مكتمل في `2026-12-17`** · التفويض بالتنفيذ البرمجي: **معلّق وبانتظار إذن مستقل لـ `P3-BP-1`**)\
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **خط الأساس المرجعي المعتمد (`main` نظيف ومتزامن):**
> - **المستودع الرسمي:** `Ordura-official` (`https://github.com/Abdulrahman-Alsaqqaf/Ordura.git`)
> - **الفرع و`HEAD` = `origin/main` المحلي:** `main @ c5f71fd44125578d7eb82f9b99f6ac232f9ed466`
> - **مواءمة ما قبل النشر على `v1.0.3 (Final Clarified)` (دون إعادة فتح قرارات `OAD-01..07` أو تغيير نطاق الشرائح):**
>   - مواءمة حالة الاعتماد الرسمي لخط أساس التخطيط (`APPROVED: 2026-12-17`) وفصلها بوضوح عن تفويض التنفيذ المعلّق؛ والفصل الدقيق بين فشل حل الفرع (`NEEDS_REVIEW / UNMAPPED_STORE`) وبين التخطّي الآمن لغياب `trusted_external_store_id` الاختياري بعد نجاح حل الفرع؛ وتحديد الفاصل بين سياسة مفاتيح روابط الكتالوج وعقد الاستقبال الوارد القائم؛ واشتراط نشاط المتجر والفرع الأب لإنشاء أو إعادة تفعيل أو تغيير `menu_item_id` للروابط مع إبقاء المراجعة والتعطيل وحده متاحين دائماً.

---

## 1. Executive Decision Summary

اعتمد **المعماري (`Project Architect`)** رسمياً هذه النسخة **`v1.0.3 (Final Clarified)`** في **`2026-12-17`** بوصفها خط الأساس التخطيطي النهائي لحزمة **`Phase 3 — Backend Prep`**. وتُعدّ القرارات المعمارية **`OAD-01` حتى `OAD-07`** قرارات تخطيطية معتمدة، بينما يبقى البدء بتنفيذ **`P3-BP-1`** محجوباً حتى صدور **تفويض تنفيذ مستقل وصريح**:

| الرمز | الموضوع | القرار التخطيطي المعتمَد (`v1.0.3 Final Clarified`) |
| :---: | :--- | :--- |
| **`OAD-01`** | تطبيع أسماء الكتالوج ومعرّفات الشركاء | تطبيع حتمي محافظ بترتيب منقّح من 8 خطوات لأسماء الكتالوج مع حفظ `ZWJ`/`ZWNJ`، وفصل كامل عن `normalize_optional_external_item_id()` لإعداد روابط الكتالوج (حافظ لدلالة المعرّف مع رفض `ZWJ`/`ZWNJ` و`Bidi`/`Cf` غير الآمنة دون تعديل أو تشديد عقد الاستقبال الوارد القائم). |
| **`OAD-02`** | صلاحيات الكتالوج (`Catalog RBAC`) | `RESTAURANT_ADMIN`: قراءة وكتابة كاملتان؛ `BRANCH_SUPERVISOR`: قراءة فقط (ضمن الفروع المسندة حيث ينطبق)؛ `PLATFORM_SUPER_ADMIN`: محظور (`403 Forbidden`) مع مسح `RLS`. |
| **`OAD-03`** | موضع حل الكتالوج في `APPLY_EVENT` | **`Option 1A`** في [`apply_event_processor.py`](../../backend/app/workers/apply_event_processor.py#L678-L708): بعد نجاح `resolve_branch()` (مع بقاء فشل المتجر/الفرع `NEEDS_REVIEW / UNMAPPED_STORE`)، يُنفّذ استعلام الحل قبل `L1` و`SAVEPOINT` لكل `ORDER_UPSERT` يحمل `trusted_external_store_id` موثوقاً، ولا تُحفظ النتيجة في `Order Core` إلا عند الإنشاء أو الاستبدال الفعلي للمحتوى. |
| **`OAD-04`** | التعبئة التاريخية (`Historical Backfill`) | **مؤجّلة (`Deferred — P3-BP-4`)**؛ لا `Migration 007` ولا تعديل بيانات تاريخية ولا `UPDATE` لـ `ordura_app` على `Order Core`. |
| **`OAD-05`** | عقد [`OrderItemDTO`](../../backend/app/schemas/order.py#L226-L245) | يبقى **دون أي تغيير** (`9` حقول دون `menu_item_id`) طوال `P3-BP-1..3`. |
| **`OAD-06`** | بادئة مسارات الكتالوج | بادئة موحدة `/api/v1/catalog/` للموارد `/items` و`/stores` و`/mappings` مع تحديث الجرد التعاقدي الآلي [`docs/api/phase2_backend_api_contract.md`](../../docs/api/phase2_backend_api_contract.md) وحارس الانحراف [`scripts/check_api_inventory.py`](../../scripts/check_api_inventory.py). |
| **`OAD-07`** | `GET /api/v1/catalog/unmapped-items` | **اعتماد البديل `A1` قراراً تخطيطياً ملزماً:** تأجيل المسار بالكامل خارج `P3-BP-2` وخارج التسلسل الأساسي (لا `A2`، لا `B`، لا `Migration 007`). |

- **الأثر الإجمالي على الترحيلات (`Migrations`):** **صفر ترحيلات جديدة (`No Migration 007`)** في التسلسل الأساسي `P3-BP-1 → P3-BP-2 → P3-BP-3`.
- **الأثر الإجمالي على مسارات OpenAPI:** يرتفع عدد المسارات الوظيفية من **`11`** (`13` عملية OpenAPI شاملة مسارَي الصحة) إلى **`15`** بعد `P3-BP-1` (`17` OpenAPI)، ثم إلى **`19`** بعد `P3-BP-2` (`21` OpenAPI)، ويبقى **`19`** بعد `P3-BP-3`.

---

## 2. Corrections & Evidence Reconciliation Baseline

### 2.1 مصفوفة تصنيف الأدلة لـ `Migration 005` والكتالوج (تمييز رباعي ملزم)

تحتفظ الخطة بالتمييز الدقيق غير المتداخل بين الطبقات الأربع التالية دون دمج أو مبالغة:

| الطبقة | الحالة الفعلية في `main @ c5f71fd` | المرجع المصدري / الوثائقي |
| :--- | :--- | :--- |
| **1. الأدلة الحية التاريخية (`Historical Live Evidence`)** | **موثّقة ومكتملة على البيئتين بشكل منفصل:**<br>• **`ordura_test @ 127.0.0.1:15432`:** تقرير **Slice 2** يوثّق الترقية الحية `REV_005 → REV_006` و`alembic current`/`alembic check` والتراجع وإعادة الترقية؛ وتؤكد الدالة الحية الملتزمة [`test_live_slice2_migration_006_rls_gateway_t45_and_downgrade_on_isolated_pg_15432`](../../tests/test_pre_phase3_slice2_auth_security.py#L2174-L2300) حالة `REV_006` و`T45` بـ 4 طبقات شاملة `PG 18 MAINTAIN`.<br>• **`ordura_dev @ 127.0.0.1:5432`:** ملحق **Slice 3** الحي يوثّق `Bootstrap` من الصفر حتى `REV_006` (مروراً بـ `005`) والأدوار الثمانية و`alembic check`؛ وملحق **Slice 4** يوثّق `6/6 PASS` Live RLS Smoke Test. | [`PROJECT_STATUS.md`](../../docs/project/PROJECT_STATUS.md#L19-L22), [`L211-L216`](../../docs/project/PROJECT_STATUS.md#L211-L216), [`README.md`](../../README.md#L126) |
| **2. الاختبارات الآلية الملتزمة (`Committed Automated Offline Tests`)** | **مكتملة ومُثبتة في `main`:** فحص ORM metadata، صفر `SAWarning`، فهارس `Option A`، 4-layer `T45`، `column-level GRANTs`، تناظر `downgrade()`، وبصمات SHA-256 (بصفر اتصالات DB). | [`tests/test_pre_phase3_slice1_catalog_and_def09.py`](../../tests/test_pre_phase3_slice1_catalog_and_def09.py#L1-L200) |
| **3. اختبارات الانحدار الحية القابلة للتكرار لجداول الكتالوج (`Missing Repeatable Live Catalog Regression Tests`)** | **غائبة حالياً في `main` ومخطط لها في بوابة التحقق الحي المستقبلية:** لا يوجد بعد `@pytest.mark.db_integration` مخصص يختبر حياً `INSERT`/`UPDATE` العمودي لـ `ordura_app` ورفض `DELETE`/الأعمدة المحظورة بـ `42501` وعزل `FORCE RLS` و`uq_pmim_scope_*` و`fk_order_items_menu_item ON DELETE RESTRICT`. | غياب `@pytest.mark.db_integration` في [`test_pre_phase3_slice1_catalog_and_def09.py`](../../tests/test_pre_phase3_slice1_catalog_and_def09.py#L1-L12) |
| **4. اختبارات `E2E` الحية لحل الكتالوج (`Future Live E2E Catalog Resolution Tests`)** | **غير منفذة بعد (مجدولة بعد `P3-BP-3`):** لأن [`serialize_canonical_items_for_gateway()`](../../backend/app/services/order_management_service.py#L334) لا تزال تمرّر `"menu_item_id": None`. | [`order_management_service.py:L334`](../../backend/app/services/order_management_service.py#L334) |

### 2.2 مصالحة ملحق `DEF-07` Bootstrap Addendum (17 ديسمبر)

- **موجود ومثبت في `main @ 7ee43b0`:** (1) سحب عضويات PostgreSQL 16/18 الصريح مع `GRANTED BY <grantor> CASCADE` في [`scripts/bootstrap_dev_database.py:L654-677`](../../scripts/bootstrap_dev_database.py#L654-L677) ومختبر في [`test_pre_phase3_slice3_worker_and_dev_runtime.py:L1607-1635`](../../tests/test_pre_phase3_slice3_worker_and_dev_runtime.py#L1607-L1635)، و(2) دمج `stdout + stderr` في فحص `alembic current` و`alembic check` (`cur_combined` / `chk_combined`) في [`scripts/bootstrap_dev_database.py:L748-761`](../../scripts/bootstrap_dev_database.py#L748-L761).
- **تحفظ الشفافية:** وثيقة الملحق الخارجي غير متتبعة داخل المستودع؛ لذا إن وُجد فيها أي إصلاح إضافي خارج هذين البندين فيُصنّف `Unverified / Not in main` لحين المطابقة المباشرة.

### 2.3 حوكمة الوثائق الوصفية ومعالجة `GAP-06`

تُميّز الخطة بوضوح قاطع بين ثلاث فئات من الوثائق داخل المستودع:

1. **الأصول المعمارية المجمدة دائماً (`Permanently Frozen Baselines — NEVER Modified`):**\
   `Migrations 001–006`، [`alembic/env.py`](../../alembic/env.py)، [`tests/db_guard.py`](../../tests/db_guard.py)، `ADR-001` حتى `ADR-006`، [`ERD v0.1`](../../docs/architecture/ORDURA%20%E2%80%93%20Database%20Design%20%26%20ERD%20v0.1.md)، `ORDURA Ingestion Pipeline v0.3.1.1`، `Canonical Order Model`، و[`ORDURA – Backend Architecture v0.1.2`](../../docs/architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md).
2. **جرد عقد الـ API المربوط آلياً بالبناء والاختبارات (`Machine-Checked API Route Inventory`):**\
   [`docs/api/phase2_backend_api_contract.md`](../../docs/api/phase2_backend_api_contract.md) — يُحدَّث حصراً ضمن `P3-BP-1` و`P3-BP-2` بالتزامن مع إضافة المسارات الجديدة تحت `/api/v1/catalog/` لضمان اجتياز حارس الانحراف الآلي [`scripts/check_api_inventory.py`](../../scripts/check_api_inventory.py) وفق `OAD-06`.
3. **الوثائق الوصفية وحالة المشروع — نطاق مهمة المواءمة التوثيقية المستقلة (`4` ملفات موحدة بالضبط):**
   - [`docs/project/PROJECT_STATUS.md`](../../docs/project/PROJECT_STATUS.md)
   - [`docs/project/PROJECT_ROADMAP.md`](../../docs/project/PROJECT_ROADMAP.md#L28) (و[`L86-L92`](../../docs/project/PROJECT_ROADMAP.md#L86-L92))
   - [`docs/project/PROJECT_BRIEF.md`](../../docs/project/PROJECT_BRIEF.md#L59)
   - [`docs/decisions/open_decisions.md`](../../docs/decisions/open_decisions.md#L29-L34)
   - **قاعدة الحوكمة الصارمة لهذه الملفات الأربعة:**
     - **مجمّدة تماماً طوال تنفيذ الشرائح البرمجية `P3-BP-1` و`P3-BP-2` و`P3-BP-3`** (لا يُسمح بأي تعديل عليها داخل أي شريحة تنفيذ).
     - **مؤهّلة للتعديل حصراً في مهمة مواءمة توثيقية مستقلة ومصرّح بها صراحةً (`Separately Authorized Documentation Alignment Task`) بعد اجتياز بوابة التحقق لـ `Phase 3 Backend Prep`.**

- **معالجة `GAP-06` الضيقة (تُدرج في `P3-BP-1`):** توحيد استخلاص الإعدادات في [`_extract_dashboard_token_claims()`](../../backend/app/api/deps.py#L267-L289) مع [`get_current_user()`](../../backend/app/api/deps.py#L124-L132) عبر حقن `request: Request` وتمرير `active_settings = getattr(request.app.state, "settings", settings)` إلى `decode_token(..., settings_obj=active_settings)`.

---

## 3. Detailed Specification of `OAD-01` through `OAD-07`

### 3.1 `OAD-01` — تطبيع أسماء الكتالوج مقابل معرّفات الشركاء الخارجيين

#### أ. الدالة الموحّدة لأسماء الكتالوج: `normalize_catalog_item_name(raw: str) -> str`

دالة نقية واحدة تُستخدم في **إنشاء ربط `NORMALIZED_NAME`** (`P3-BP-2`) وفي **حل الكتالوج داخل `APPLY_EVENT`** (`P3-BP-3`)، وتؤثر **حصراً في `normalized_name_key`** ولا تغيّر مطلقاً اسم الصنف المعروض (`order_items.item_name`) أو الاسم الموحّد (`menu_items.canonical_name_ar`).

**ترتيب المعالجة الصارم (8 خطوات متسلسلة):**
1. **تطبيق `Unicode NFC`:** `unicodedata.normalize("NFC", raw)` (يحظر استخدام `NFKC` أو `NFKD` أو أي مطابقة تقريبية).
2. **توحيد المسافات البيضاء المسموحة:** تحديد كافة محارف المسافات البيضاء اليونيكودية المسموحة — بما فيها مسافة ASCII `' '`، و`NBSP` (`\u00A0`)، والجدولة `\t`، وفواصل الأسطر `\n`, `\r`, `\v`, `\f`, `NEL \u0085`، وفواصل الفئة `Zs` (`\u1680`, `\u2000..\u200A`, `\u202F`, `\u205F`, `\u3000`) وفئتي `Zl`/`Zp` (`\u2028`, `\u2029`) — وتحويل كل محرف منها إلى مسافة ASCII واحدة `' '`.
3. **دمج المسافات المتكررة والقص الطرفي:** طيّ كل تتابع من `' '` إلى مسافة ASCII واحدة `' '` ثم قص المسافات البادئة واللاحقة (`strip(' ')`).
4. **رفض أحرف التحكم المتبقية المحظورة:** رفض أي محرف متبقٍ ينتمي إلى فئة التحكم **`Cc`** (مثل `NUL \u0000` ومحارف C0/C1 غير البيضاء `\x01..\x08`, `\x0e..\x1f`, `\x7f..\x9f`) أو البدائل **`Cs`** (Surrogates).
5. **المعالجة الصريحة لأحرف التنسيق `Cf` (بدلاً من حظر شامل غير مبرر):**
   - **محفوظة (`Preserved`) دون حذف أو دمج:** **`ZWNJ` (`\u200C`)** و**`ZWJ` (`\u200D`)** لأن لهما وظيفة إملائية واتصالية مشروعة في النصوص العربية/الفارسية والرموز المركبة؛ ويبقى النص الحامل لـ `ZWNJ`/`ZWJ` متمايزاً حتمياً عن النص الخالي منهما.
   - **مرفوضة (`Rejected`) صراحةً لخطر التضليل والتطابق البصري الخادع (`Visual Spoofing`):**
     - محارف التحكم في الاتجاه (`Bidi controls`): `U+061C` (ALM)، `U+200E` (LRM)، `U+200F` (RLM)، `U+202A..U+202E` (LRE/RLE/PDF/LRO/RLO)، `U+2066..U+2069` (LRI/RLI/FSI/PDI).
     - المحارف الخفية الصفرية/الفاصلة غير الاتصالية: `U+200B` (ZWSP)، `U+FEFF` (BOM/ZWNBSP)، `U+00AD` (Soft Hyphen)، `U+2060` (Word Joiner)، وما تبقى من محارف `Cf` غير `ZWJ`/`ZWNJ`.
6. **تطبيق `casefold()` الحتمي:** `str.casefold()` لتوحيد حالة الأحرف اللاتينية حتمياً.
7. **رفض النتيجة الفارغة:** إذا أصبحت السلسلة `""` يُرفع خطأ تحقق (`CatalogNormalizationError` / `ValueError`).
8. **فرض الحد الأقصى للطول بعد التطبيع:** رفض أي مفتاح يتجاوز **`255` حرفاً** (`len(key) > 255`) مطابقةً لـ `partner_menu_item_mappings.normalized_name_key VARCHAR(255)`.

**الثوابت الإملائية العربية المحفوظة 100% (لا تُعدّل في أي خطوة):**
- حفظ التشكيل العربي (`الحركات` مثل `بُرْجَر` ≠ `برجر`).
- حفظ التطويل (`ـ` `U+0640` مثل `شاورمـا` ≠ `شاورما`).
- حفظ تمايز الهمزات (`أ` ≠ `إ` ≠ `آ` ≠ `ا`).
- حفظ التمييز بين التاء المربوطة والهاء (`ة` ≠ `ه`، مثل `بطاطة` ≠ `بطاطه`).
- حفظ التمييز بين الألف المقصورة والياء (`ى` ≠ `ي`، مثل `مقلى` ≠ `مقلي`).

#### ب. الدالة المستقلة لمعرّفات الشركاء الخارجيين في إعداد روابط الكتالوج: `normalize_optional_external_item_id(raw: Optional[str]) -> Optional[str]`

معرّفات الشركاء الخارجيين (`external_item_id`) **ليست أسماء كتالوج** ويجب حفظ دلالتها التمييزية حرفياً؛ كما يجب الفصل الصريح بين **عقد الاستقبال الوارد القائم (`Inbound Ingestion Contract`)** وبين **سياسة إعداد مفاتيح روابط الكتالوج (`Catalog Mapping Configuration Policy`)**:

> **توضيح فاصل بين السياستين (`OAD-01`):** قد تكون قواعد التحقق من مفاتيح روابط الكتالوج (`Catalog mapping-key validation`) أشد صرامةً من قواعد التحقق في الاستقبال الوارد (`Inbound ingestion validation`). يؤثر هذا الفارق في مطابقة الكتالوج فقط، ولا يجوز أبداً أن يرفض طلباً سليماً أو يغيّر قيمة `external_item_id` الواردة.

1. **عقد الاستقبال الوارد القائم (يبقى متوافقاً عكسياً دون أي تعديل أو تشديد):**
   - يُنفّذ حالياً عبر [`optional_trimmed_str`](../../backend/app/adapters/base.py#L247-L286) و[`validate_nonempty_trimmed_str`](../../backend/app/schemas/common.py#L235-L253) و[`CanonicalOrderItem._validate_external_item_id`](../../backend/app/schemas/ingestion.py#L437-L442) و[`_normalize_optional_nfc_nonempty`](../../backend/app/services/ingestion_pipeline_steps.py#L169-L206) (التحقق من النوع، `NFC` والقص الطرفي، عدم الفراغ، رفض `NUL \x00`، وحد الطول `128`).
   - **يُحظر** تعديل عقد المحوّلات أو `CanonicalEvent` أو `Contract Validator` ضمن هذه الخطة.
2. **سياسة إعداد روابط الكتالوج (`normalize_optional_external_item_id()`):**
   - إذا `raw is None` → يُرجع `None`.
   - يرفض الأنواع غير النصية (`not isinstance(raw, str)`).
   - يطبّق **التطبيع الحدودي المعتمد فقط:** `unicodedata.normalize("NFC", raw).strip()`.
   - يرفض السلسلة الفارغة بعد القص (`""`)، ويفرض الطول الأقصى **`<= 128` حرفاً** (`VARCHAR(128)`).
   - يرفض `NUL` (`\x00`) وأي محرف تحكم `Cc` (بما فيها `\n`, `\r`, `\t` داخل المعرّف) وأحرف البدائل `Cs`.
   - **معالجة صريحة لأحرف التنسيق `Cf` في المعرّفات المبهمة (`Opaque External Identifiers`):**
     - رفض محارف التحكم بالاتجاه (`Bidi controls`: `U+061C`, `U+200E`, `U+200F`, `U+202A..U+202E`, `U+2066..U+2069`).
     - رفض `ZWSP` (`\u200B`) و`BOM` (`\uFEFF`) و`Soft Hyphen` (`\u00AD`) و`Word Joiner` (`\u2060`) وبقية محارف التنسيق الخفية غير المسموحة.
     - **اعتماد الافتراضي المحافظ برفض `ZWJ` (`\u200D`) و`ZWNJ` (`\u200C`) صراحةً في معرّفات روابط الكتالوج المبهمة** بدلاً من حذفها أو إعادة كتابة المفتاح بصمت *(تختص هذه القاعدة بالمعرّفات المبهمة فقط ولا تغيّر قاعدة أسماء الكتالوج العربية في `§3.1.أ` التي تحفظ `ZWJ`/`ZWNJ`)*.
   - **محظورات قطعية على `normalize_optional_external_item_id()`:**
     - **لا `casefold()`** (`"Item-AbC"` ≠ `"item-abc"`).
     - **لا حذف للأصفار البادئة** (`"0042"` تبقى `"0042"` ≠ `"42"`).
     - **لا حذف أو تعديل لعلامات الترقيم** (`"SKU_01-A/2"` تبقى `"SKU_01-A/2"`).
     - **لا طيّ أو استبدال للمحارف أو المسافات الداخلية** (`"A  B"` تبقى `"A  B"`).
     - **يُحظر حذف أو تعديل أي محرف داخلي في المعرّف:** وتُسمح حصراً عمليتا `NFC` والقص الطرفي للمسافات البيضاء عبر `.strip()` كما هو محدد أعلاه، ولا يُسمح بتغيير حالة الأحرف أو الأصفار البادئة أو علامات الترقيم أو المسافات الداخلية.
3. **أثر التشديد على مسار `APPLY_EVENT` الوارد:**
   - إذا ورد بند طلب يحمل `external_item_id` غير `NULL` قبله عقد الاستقبال القائم لكن رفضته سياسة معرّفات الكتالوج (مثلاً احتوى محرف `Cf` أو `ZWJ`/`ZWNJ` أو `Cc` غير `NUL`):
     - **لا يُرفض الطلب السليم**، وتُحفظ قيمة `external_item_id` الواردة في `CanonicalOrderItem` و`Order Core` كما هي وفق عقد الاستقبال القائم دون إعادة كتابة صامتة.
     - يُتخطّى حل الكتالوج لذلك البند فقط فيبقى **`menu_item_id = NULL`**.
     - **يُحظر السقوط (`NO fallback`) إلى `NORMALIZED_NAME`** ما دام `external_item_id` الوارد غير `NULL` حتى لو رفضته سياسة معرّفات الكتالوج.

#### ج. حالات الاختبار الإلزامية لـ `OAD-01` (تُنفذ في `P3-BP-1` و`P3-BP-3`)

| الفئة | أمثلة حالات الاختبار الإلزامية | النتيجة المتوقعة |
| :--- | :--- | :--- |
| **عربي — حفظ التمايز** | `"بُرْجَر دجاج"` vs `"برجر دجاج"`؛ `"شاورمـا"` vs `"شاورما"`؛ `"أرز"` vs `"ارز"` vs `"إرز"` vs `"آرز"`؛ `"بطاطة"` vs `"بطاطه"`؛ `"مقلى"` vs `"مقلي"` | جميعها تنتج مفاتيح **مختلفة**؛ صفر حذف أو دمج |
| **إنجليزي ومختلط + `casefold`** | `"  Chicken\u00A0\tBurger\n\rLarge  "`؛ `"شاورما   BBQ\u00A0Combo"`؛ `"Straße"` | `"chicken burger large"`؛ `"شاورما bbq combo"`؛ `"strasse"` |
| **Unicode `NFC` vs عدم `NFKC`** | `"Café"` بصيغة `NFD` (`e + \u0301`) vs `NFC` (`é`)؛ رقم أو كسر متوافق مثل `"½"` أو `"²"` أو أشكال العرض العربية `FB50..FDFF` | `NFD` و`NFC` يتطابقان؛ بينما `"½"` لا يتحول إلى `"1/2"` (إثبات عدم استخدام `NFKC`) |
| **أحرف التنسيق `Cf` في أسماء الكتالوج (`ZWJ`/`ZWNJ` vs مرفوضة)** | اسم عربي/فارسي يحتوي `ZWNJ` (`\u200C`) أو `ZWJ` (`\u200D`) مقابل رفض `ZWSP` (`\u200B`), `BOM` (`\uFEFF`), `Soft Hyphen` (`\u00AD`), و`Bidi` (`\u202E`, `\u200F`) | حفظ `ZWJ`/`ZWNJ` دون دمج؛ ورفض صريح لكل `Cf` محظورة |
| **أحرف التحكم والحدود (أسماء الكتالوج)** | `"a\x00b"`, `"a\x07b"`, `"   \u00A0\t\n  "`, `"a" * 256`, `" " * 10 + "a" * 255 + " " * 10` | رفض `NUL`/`Cc`/الفارغ/`256`؛ قبول `255` بعد القص والتوحيد |
| **معرّف الشريك `normalize_optional_external_item_id` (إعداد روابط الكتالوج)** | `"  00123-AbC_1/2  "`؛ `"A  B"`؛ `"SKU\x001"`؛ `"SKU\n1"`؛ `"ID\u200B1"`؛ `"ID\u202E1"`؛ `"ID\u200C1"`؛ `"ID\u200D1"`؛ `"   "`؛ `"x" * 129`؛ `None` | `"00123-AbC_1/2"` (حفظ الأصفار والحالة والترقيم)؛ `"A  B"` (بلا طيّ داخلي)؛ رفض `NUL`/`Cc`/`Bidi`/`ZWSP`/`BOM`/`ZWJ`/`ZWNJ`/فارغ/`129`؛ `None -> None` |

---

### 3.2 `OAD-02` — مصفوفة صلاحيات الكتالوج (`Catalog RBAC`)

| العملية / المورد | `RESTAURANT_ADMIN` | `BRANCH_SUPERVISOR` | `PLATFORM_SUPER_ADMIN` |
| :--- | :---: | :---: | :---: |
| قراءة أصناف كتالوج المستأجر (`GET /items`, `GET /items/{id}`) | **مسموح** | **قراءة فقط (نطاق المستأجر)** | **محظور (`403`)** |
| إنشاء صنف كتالوج (`POST /items`) | **مسموح** | **محظور (`403`)** | **محظور (`403`)** |
| تعديل / تفعيل / تعطيل صنف كتالوج (`PATCH /items/{id}`) | **مسموح** | **محظور (`403`)** | **محظور (`403`)** |
| قراءة المتاجر الموثوقة (`GET /stores`) | **مسموح** | **الفروع المسندة فقط** (`403` لفلتر فرع غير مسند) | **محظور (`403`)** |
| قراءة روابط الأصناف (`GET /mappings`) | **مسموح** | **الفروع المسندة فقط** (`403` لفلتر فرع غير مسند) | **محظور (`403`)** |
| إنشاء / إعادة ربط / تفعيل-تعطيل ربط (`POST /mappings`, `PATCH /mappings/{id}`) | **مسموح** | **محظور (`403`)** | **محظور (`403`)** |
| قراءة الأصناف غير المربوطة (`/unmapped-items`) | *(مؤجّل خارج `P3-BP-1..3` وفق `OAD-07 A1`)* | *(مؤجّل — سيُقيّد بالفروع المسندة إذا اعتُمد مستقبلاً)* | *(محظور `403` دائماً)* |

- **آلية التركيب الأمني:** تُنشأ تبعية `require_restaurant_admin_user` بتركيبها مباشرةً فوق [`require_tenant_dashboard_user`](../../backend/app/api/deps.py#L317-L427) (صفر تكرار لـ JWT أو تجاوز لفحوص `users.is_active`/`role`/`tenant_id`/`RLS`)، وعند كون `principal.role != "RESTAURANT_ADMIN"` ترفع `403 Forbidden`.
- **عزل `RLS` مغلق الفشل:** جميع العمليات تعمل تحت `ordura_app` المباشر (دون `SET ROLE`) مع `ordura.is_platform_admin = 'false'` و`ordura.current_tenant_id = str(principal.tenant_id)`.

---

### 3.3 `OAD-03` و`Resolution Semantics` — موضع ودلالات حل الكتالوج في `APPLY_EVENT`

#### أ. الموضع الدقيق (`Option 1A`) والتمييز الصارم بين فشل حل الفرع وغياب `trusted_external_store_id` الاختياري
في [`backend/app/workers/apply_event_processor.py`](../../backend/app/workers/apply_event_processor.py#L602-L730):
1. **إتمام الخطوات `1–6` وحفظ سلوك `resolve_branch()` القائم (`Case 1 — Branch Resolution Fails`):**
   - تنفيذ `AU-5` ← `canonical_event` ← `SourceConfigSnapshot` ← `Contract Validator` ← [`resolve_branch()`](../../backend/app/services/ingestion_pipeline_steps.py#L415-L477) (التي تشترط تطابق صف نشط في `branch_partner_mappings` مع فرع نشط في `branches`: `bpm.is_active = true AND b.is_active = true`).
   - **الحالة 1 — فشل حل الفرع (`Unmapped / Inactive Store or Branch`):** عند غياب سجل مطابق في `branch_partner_mappings`، أو تعطيل ربط المتجر (`bpm.is_active = false`)، أو تعطيل الفرع الأب (`branches.is_active = false`): **يُحفظ السلوك القائم 100%** في [`apply_event_processor.py:L608-620`](../../backend/app/workers/apply_event_processor.py#L608-L620) بإرجاع **`NEEDS_REVIEW`** مع رمز السبب **`UNMAPPED_STORE`**، وبصفر استعلامات كتالوج وصفر إنشاء أو تحديث في `Order Core`، مع حظر تجاوز التحقق من الفرع أو استخدام قيمة متجر خام غير موثّقة بديلاً عن ربط موثّق.
   - **مصدر الهوية الموثوقة في المسار الإنتاجي:** عند نجاح `resolve_branch()` في المسار الإنتاجي، تستخرج الدالة `trusted_external_store_id` من عمود `bpm.external_store_id` في صف `branch_partner_mappings` النشط المطابق بالضبط وتملؤه في `ResolvedEvent`؛ ولا يُسمح بأي fallback لقيمة خام غير موثّقة.
2. **نقطة الإدراج `Option 1A` (مباشرةً بعد `L691` وقبل `L696` — فقط بعد نجاح الخطوات `1–6` وحل الفرع رسمياً):**
   - **إذا `resolved_event.event.kind == "ORDER_UPSERT"` وتوفّر `trusted_external_store_id` الموثوق غير الفارغ:** تنفيذ `SELECT` مجمّع (`Batched SELECT`) عبر `CatalogResolutionService` تحت `ordura_worker_apply` وسياق `RLS` النشط، لإنتاج `resolved_menu_item_ids: Mapping[int, Optional[uuid.UUID]]` (مفهرسة بـ `line_no`) دون أي كتابات ORM معلّقة.
   - **إذا `resolved_event.event.kind == "STATUS_CHANGE"`:** تخطٍّ كامل (`resolved_menu_item_ids = None`، **صفر استعلامات كتالوج**).
   - **الحالة 2 — نجاح حل الفرع مع غياب `trusted_external_store_id` الاختياري في `ResolvedEvent` (`Compatibility/Fallback Case`):** يوجد الحقل الاختياري `trusted_external_store_id: Optional[str] = None` **حصراً لتوافق الكائنات المبنية مسبقاً والاختبارات** بعد أن تكون هوية الفرع (`branch_id`) قد حُلّت بنجاح وبشكل رسمي، **وليس** لتجاوز متجر غير مربوط أو معطّل. في هذه الحالة فقط، **يتخطّى المحلّل حل الكتالوج بالكامل** (`0` استعلامات على `partner_menu_item_mappings`)، ويبقى `menu_item_id = NULL` لكل البنود، وتستمر معالجة الطلب بصورة طبيعية للفرع المحلول مسبقاً دون رفض الطلب ودون البحث عبر متاجر أخرى.
3. متابعة الخطوات `7–10` دون تغيير: قفل `L1` ← حساب `content_hash v1` (بلا `menu_item_id`) ← `_assert_no_pending_orm_writes(session)` ← `SAVEPOINT` ← `apply_event(..., resolved_menu_item_ids=...)` ← `RELEASE`/`ROLLBACK TO SAVEPOINT` ← `L3 CAS` + `attempt close` + `L4 derive`.

#### ب. دلالات الحل المُلزِمة (`Resolution Semantics`)
1. **أهلية الربط (`Active Mapping Only`):** سجل `partner_menu_item_mappings` ذو **`is_active = true`** ضمن `(tenant_id, integration_id, trusted_external_store_id)` فقط هو المؤهل للحل.
2. **حصرية `EXTERNAL_ID`:** عندما يحمل بند الطلب `external_item_id IS NOT NULL`، يبحث المحلّل **حصراً** في `match_method = 'EXTERNAL_ID'` باستخدام المعرّف الصالح وفق `normalize_optional_external_item_id()`.
3. **منع السقوط إلى الاسم (`No Fallback When External ID Present`):** إذا كان `external_item_id` موجوداً (`IS NOT NULL`) على بند الطلب — سواء لم يطابق أي ربط نشط **أو رفضته سياسة معرّفات الكتالوج الصارمة في `OAD-01`** — **لا يجوز السقوط (`NO fallback`) إلى مطابقة `NORMALIZED_NAME`**؛ يبقى البند غير مربوط (`menu_item_id = NULL`) وتُحفظ قيمة `external_item_id` الواردة كما هي في `Order Core` دون تعديل صامت.
4. **حصرية `NORMALIZED_NAME` عند الغياب:** يُستخدم `match_method = 'NORMALIZED_NAME'` (عبر `normalize_catalog_item_name(item.item_name)`) **فقط** عندما يكون `external_item_id IS NULL`.
5. **استبعاد الروابط غير النشطة:** أي ربط بحالة `partner_menu_item_mappings.is_active = false` **غير مؤهل للحل** ويُتجاهل كلياً.
6. **سلوك عدم التطابق وفشل تطبيع مفتاح الكتالوج أو غياب `trusted_external_store_id` الاختياري (بعد نجاح حل الفرع):** يحتفظ الصنف بـ **`order_items.menu_item_id = NULL`**، **ويُحظر تماماً رفض أو تعطيل طلب سليم (سبق نجاح `resolve_branch()` له) بسبب عدم مطابقة الكتالوج أو عدم أهلية معرّف/اسم الصنف لمفتاح الكتالوج أو غياب `trusted_external_store_id` الاختياري** *(مع بقاء فشل `resolve_branch()` للمتجر/الفرع غير المربوط أو غير النشط محكوماً بـ `NEEDS_REVIEW / UNMAPPED_STORE` كما في الحالة 1)*.
7. **الفصل الصريح بين `partner_menu_item_mappings.is_active` و`menu_items.is_active`:**
   - **`partner_menu_item_mappings.is_active`** يتحكم حصراً بـ **أهلية الحل (`Resolution Eligibility`)** داخل `APPLY_EVENT` (الاستعلام يفلتر `pmim.is_active = true` فقط).
   - **`menu_items.is_active`** يتحكم بـ **توافر الصنف وإظهاره في إدارة كتالوج المطعم (`Catalog Availability for Restaurant Management`)**، ولا يوقف بذاته حل الروابط النشطة (متسقاً مع [`menu_models.py:L23-24`](../../backend/app/models/menu_models.py#L23-L24)).
   - يُحفظ هذا الفصل صراحةً في الشيفرة وفي اختبارات `P3-BP-3` (اختبار صريح لـ `pmim.is_active = true` مع `menu_items.is_active = false` → يُحلّ بنجاح، مقابل `pmim.is_active = false` مع `menu_items.is_active = true` → يعيد `None`).
8. **التمييز بين تنفيذ الاستعلام وحفظ نتيجته وأثر `content_hash v1` (`Lookup Execution vs. Order Core Persistence` — مصحّح بدقة في `v1.0.3 Final Clarified`):**
   > **يُنفّذ استعلام حل الكتالوج (`CatalogResolutionService`) قبل `L1` لكل حدث `ORDER_UPSERT` يحمل `trusted_external_store_id` موثوقاً وفق `Option 1A`. لكن نتيجة الاستعلام لا تُحفظ في `Order Core` إلا عند إنشاء الطلب (`CREATED` عبر `fn_t2_insert_new_order`) أو استبدال محتواه فعلياً (`ARCHIVE_AND_REPLACE` عبر `fn_t2_archive_and_replace_order_content`). في حالتي `DUPLICATE_IGNORED` و`SAFE_BUMP` لا يحدث أي تعديل على `order_items.menu_item_id`، حتى لو تغيّرت روابط الكتالوج منذ معالجة الحدث السابق (لأن `menu_item_id` مستبعد من `content_hash v1`). تبقى هذه السجلات دون إثراء تاريخي ضمن النطاق الحالي، وأي معالجة لها تتطلب قراراً وتفويضاً مستقلاً (`P3-BP-4`).**
9. **دلالات اللقطة وحفظ المراجعات التاريخية (`In-Flight Snapshot & Append-Only Revisions`):** كل حدث جارٍ (`in-flight`) يستخدم حالة الربط التي رصدها استعلامه المجمّع؛ وتبقى سجلات `order_content_revision_items` المؤرشفة (`Append-Only`) محمية من أي تعديل لاحق.

---

## 4. Unmapped-Item Identity Lineage Assessment (`OAD-07` — Binding Adoption of Alternative A1)

### 4.1 التتبع المصدري المثبت للحقول الخمسة

| الحقل | Adapter ← `processing_jobs.canonical_event` | `APPLY_EVENT` → `T2 Gateway` | الحالة الدائمة في `orders` / `order_items` (`RT-3`) |
| :--- | :--- | :--- | :--- |
| **`external_item_id`** | [`partner_a.py:L287-314`](../../backend/app/adapters/partner_a.py#L287-L314), [`partner_b.py:L247-282`](../../backend/app/adapters/partner_b.py#L247-L282) | يمر في `items_json` ([`order_management_service.py:L327`](../../backend/app/services/order_management_service.py#L327)) → [`002:L1571`](../../alembic/versions/2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py#L1571) | **ينجو دائماً** في `order_items.external_item_id` ([`order_models.py:L340-343`](../../backend/app/models/order_models.py#L340-L343)) |
| **`external_store_id`** | موجود كقيمة Payload غير موثّقة في `canonical_event` (تُحذف بعد سنة وفق `RT-2`) | يُطابق ضد `branch_partner_mappings` في [`resolve_branch()`](../../backend/app/services/ingestion_pipeline_steps.py#L415-L477) لكنه **غير موجود** في تواقيع `fn_t2_*` | **لا ينجو نهائياً** — لا يوجد عمود `external_store_id` في `orders` أو `order_items` أو أي جدول `Order Core` |
| **`integration_id`** | عمود ثابت في `processing_jobs` ([`ingestion_models.py:L525`](../../backend/app/models/ingestion_models.py#L525)) | موثّق بـ `AU-5` ويمر إلى `fn_t2_insert_new_order` ([`002:L1541`](../../alembic/versions/2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py#L1541)) | **ينجو دائماً** في `orders.integration_id` ([`order_models.py:L90-93`](../../backend/app/models/order_models.py#L90-L93)) |
| **`source_id`** | عمود ثابت في `processing_jobs` ([`ingestion_models.py:L520`](../../backend/app/models/ingestion_models.py#L520)) | موثّق بـ `AU-5` ويمر إلى `fn_t2_insert_new_order` ([`002:L1541`](../../alembic/versions/2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py#L1541)) | **ينجو دائماً** في `orders.source_id` ([`order_models.py:L85-89`](../../backend/app/models/order_models.py#L85-L89)) |
| **`branch_id`** | غير موجود في Payload/Jobs | يُستنتج من `resolve_branch()` ويمر إلى `fn_t2_insert_new_order` ([`002:L1541`](../../alembic/versions/2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py#L1541)) | **ينجو دائماً** في `orders.branch_id` ([`order_models.py:L81-84`](../../backend/app/models/order_models.py#L81-L84)) |

### 4.2 القرار التخطيطي الملزم (`Alternative A1 Adopted`)

> **القرار الملزم (`OAD-07 — Alternative A1`):** يُؤجَّل مسار **`GET /api/v1/catalog/unmapped-items`** بالكامل ويُستبعد نهائياً من نطاق **`P3-BP-2`** ومن كامل التسلسل الأساسي لحزمة **`Phase 3 — Backend Prep`**. لا يُنفَّذ البديل `A2` ولا البديل `B` ولا يُقترح `Migration 007` ضمن هذا التسلسل.

**المبررات المعمارية المسجّلة:**
1. لا تحفظ سجلات `Order Core` الدائمة (`orders`, `order_items`) حقل `external_store_id` الموثوق.
2. لا تضمن سياسات الاحتفاظ ([`ERD §10`](../../docs/architecture/ORDURA%20%E2%80%93%20Database%20Design%20%26%20ERD%20v0.1.md#L1805-L1811): `RT-1` 90 يوماً لـ `raw_payload`، و`RT-2/RT-4` سنة واحدة لوحدة `raw_events + processing_jobs + job_attempt_history`، وغياب FK وفق `D17`) استرداد تلك الهوية للأوامر الدائمة (`RT-3`)، كما لا يحمل `order_items` مرجع `job_id`.
3. لا يجوز تقديم `branch_id` أو قوائم المتاجر المرشّحة من `branch_partner_mappings` كإثبات لأصل المتجر الأصلي للطلب، خصوصاً مع بقاء `OD-02` (`1 Branch : N external_store_id`) مفتوحاً ([`branch_partner_mapping.py:L36-37`](../../backend/app/models/branch_partner_mapping.py#L36-L37)).
4. يبقى تقييم البديلين `A2` و`B` موضوعاً محتملاً لقرار معماري مستقل لاحقاً خارج هذا النطاق.

---

## 5. Confirmed Migration Assessment

> **الخلاصة النهائية المؤكدة:** **لا حاجة لأي ترحيل جديد (`No new migration required`) في التسلسل الأساسي `P3-BP-1` و`P3-BP-2` و`P3-BP-3`.** تبقى `Migrations 001–006` مجمدة بالكامل.

- **جاهزية [`Migration 005`](../../alembic/versions/2026_12_15_2200-a1b2c3d4e505_005_canonical_catalog_and_partner_item_mappings.py#L380-L560):** تغطي جداول `menu_items` و`partner_menu_item_mappings` بكامل قيودها المركبة وفهارس `Option A` (`uq_pmim_scope_external_item_id`, `uq_pmim_scope_normalized_name`) و`ENABLE+FORCE RLS` و`ordura_app` column-level `INSERT`/`UPDATE` (بلا `DELETE`) و`ordura_worker_apply` `SELECT`-only مع حماية `T45` و`fk_order_items_menu_item (ON DELETE RESTRICT)`.
- **جاهزية بوابات `T2` القائمة:** [`fn_t2_insert_new_order`](../../alembic/versions/2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py#L1578) و[`fn_t2_archive_and_replace_order_content`](../../alembic/versions/2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py#L859-L905) تدعمان بالفعل قراءة وكتابة `menu_item_id` من `items_json` وأرشفة القيمة القديمة في `order_content_revision_items`.
- **حدود أي `Migration 007` مستقبلية (`Deferred`):** لا تُطرح إلا بقرار معماري منفصل مستقبلاً؛ وبخصوص `P3-BP-4` (`Historical Backfill`) يُسجّل صراحةً أن إضافة `orders.external_store_id` في ترحيل مستقبلي ستوفّر نسب متجر دائماً للطلبات المكتوبة **بعد تطبيق ذلك التغيير فقط**، **ولن تستعيد تلقائياً نسب المتجر المفقود للسجلات الأقدم** — إذ يجب تقييم الاستعادة التاريخية بشكل مستقل تماماً خاصةً في الحالات التي يسمح فيها `OD-02` بتعدد المتاجر الخارجية للفرع الواحد.

---

## 6. Final Slice Decomposition

### Slice `P3-BP-1` — Catalog Normalization, Menu Items CRUD & Admin RBAC

1. **الأهداف الدقيقة:** بناء وحدة التطبيع النقية (`OAD-01`: `normalize_catalog_item_name()` + `normalize_optional_external_item_id()`)، وتأسيس إدارة `menu_items` (قراءة/تفصيل/إنشاء/تعديل/تفعيل-تعطيل) مع `RBAC` الصارم (`OAD-02`) وإصلاح `GAP-06` الضيق في `deps.py`.
2. **الاعتماديات وترتيب التنفيذ:** يبدأ فوق `main @ c5f71fd` ويُنفّذ **أولاً** كقاعدة إلزامية لـ `P3-BP-2` و`P3-BP-3`.
3. **الملفات المتوقع تعديلها/إنشاؤها:**
   - جديد: `backend/app/services/catalog_normalization.py`
   - جديد: `backend/app/schemas/catalog.py`
   - جديد: `backend/app/services/catalog_service.py`
   - جديد: `backend/app/api/v1/catalog.py`
   - تعديل: `backend/app/api/deps.py` (`require_restaurant_admin_user` + إصلاح `GAP-06` في `_extract_dashboard_token_claims`)
   - تعديل: `backend/app/api/router.py` (ربط `/catalog`)
   - تعديل: `backend/app/schemas/__init__.py`
   - تعديل (جرد تعاقدي آلي فقط): `docs/api/phase2_backend_api_contract.md` (تحديث الجرد: `15` وظيفي / `17` OpenAPI)
   - جديد + تعديل: `tests/test_phase3_bp1_catalog_normalization_and_items.py` + `tests/conftest.py` (`EXPLICIT_OFFLINE_TESTS_BY_PATH`).
4. **الأثر على قاعدة البيانات:** **صفر `Migration`.** استخدام Core `insert().values(...)` بالأعمدة الـ 6 الممنوحة لـ `ordura_app` وCore `update().values(...)` بالأعمدة الـ 5 الممنوحة فقط + `RETURNING` (صفر لمس لـ `id`/`created_at`/`updated_at`/`tenant_id` في `UPDATE`، صفر `DELETE`).
5. **الأثر على الـ API (`4` مسارات وظيفية تحت `/api/v1/catalog/`):**
   - `GET /api/v1/catalog/items` → `PaginatedResponse[MenuItemDTO]` (فلاتر `is_active`, `category`, `search` مع `escape_ilike_pattern`, `page`, `page_size`).
   - `GET /api/v1/catalog/items/{menu_item_id}` → `MenuItemDTO`.
   - `POST /api/v1/catalog/items` → `201 Created` (`MenuItemDTO`؛ `409` عند تكرار `internal_sku`).
   - `PATCH /api/v1/catalog/items/{menu_item_id}` → `200 OK` (`MenuItemDTO`؛ تحديث الحقول و/أو التفعيل والتعطيل عبر `is_active`؛ `422` لجسم فارغ أو حقل إضافي؛ `409` لتكرار SKU؛ `404` لغير الموجود/مستأجر آخر).
6. **اعتبارات الأمان و`RLS`:** `RESTAURANT_ADMIN` قراءة وكتابة، `BRANCH_SUPERVISOR` قراءة فقط (`403` على `POST`/`PATCH`)، `PLATFORM_SUPER_ADMIN` محظور (`403`) مع مسح `RLS`، واشتقاق `tenant_id` حصراً من `principal.tenant_id` تحت `ordura_app` و`FORCE RLS`.
7. **معايير القبول `Offline`:** كامل حالات اختبار `OAD-01` (ترتيب الخطوات الـ 8 لأسماء الكتالوج، حفظ العربية و`ZWJ`/`ZWNJ`، رفض `Cc`/`Bidi`/`ZWSP`/`BOM`؛ وفي `normalize_optional_external_item_id()` لإعداد روابط الكتالوج: حفظ حالة الأحرف والأصفار البادئة والترقيم والمحارف الداخلية للمعرّفات الصالحة، ورفض المعرّفات غير الآمنة شاملةً `Bidi`/`ZWSP`/`BOM`/`ZWJ`/`ZWNJ`/`Cc` دون تعديل عقد الاستقبال القائم)، ومصفوفة `RBAC`، وفحص حصر الأعمدة في `INSERT`/`UPDATE` وغياب `DELETE`، و`scripts/check_api_inventory.py = 0`، و`python -O -m pytest`، وكامل انحدار Offline.
8. **معايير القبول الحية المستقبلية على PostgreSQL:** إثبات `INSERT`/`UPDATE`/`SELECT` حياً بدور `ordura_app` على `public.menu_items` تحت `FORCE RLS`، و`409` من `uq_menu_items_tenant_sku`، و`trg_touch_updated_at`، وSQLSTATE `42501` عند محاولة `DELETE` أو تعديل أعمدة محظورة.
9. **المخاطر والقرارات المفتوحة:** خطر إرسال أعمدة محظورة بـ ORM الافتراضي (مُعالج بفرض Core `insert`/`update` بالأعمدة المسموحة فقط). لا قرارات مفتوحة متبقية لهذه الشريحة.
10. **العناصر المستبعدة صراحةً:** `/stores`، `/mappings`، `/unmapped-items`، `APPLY_EVENT`، تعديل عقد الاستقبال الوارد القائم، أي `DELETE` endpoint، أي `Migration`، `Backfill`، الواجهة الأمامية، **وأي تعديل على الوثائق الوصفية وحالة المشروع (`PROJECT_STATUS.md`, `PROJECT_ROADMAP.md`, `PROJECT_BRIEF.md`, `open_decisions.md`)**.
11. **تعريف الإنجاز:** صفر `assert` أمني، اختبارات Offline شاملة ومسجّلة في `conftest.py`، `check_api_inventory.py = 0`، `git diff --check = 0`، سلامة الأصول المجمدة والوثائق الوصفية، ومراجعة واعتماد المعماري.
12. **بوابات الاعتماد المعماري:** خط أساس التخطيط معتمد رسمياً (`2026-12-17`)؛ ويبقى بدء `P3-BP-1` مشروطاً بصدور **تفويض تنفيذ مستقل وصريح لـ `P3-BP-1` فقط**، ومراجعة واعتماد مخرجات `P3-BP-1` قبل السماح ببدء `P3-BP-2`.

---

### Slice `P3-BP-2` — Trusted Stores & Partner Mapping Management (`Option A` — Excludes `/unmapped-items`)

1. **الأهداف الدقيقة:** توفير اكتشاف المتاجر الموثوقة (`GET /api/v1/catalog/stores`) وإدارة روابط أصناف الشركاء (`partner_menu_item_mappings`) بنمط **`Option A`** (`in-place` على نفس الصف) مع استبعاد `/unmapped-items` كلياً (`OAD-07 A1`).
2. **الاعتماديات وترتيب التنفيذ:** يعتمد على اعتماد وإغلاق `P3-BP-1` (`catalog_normalization.py`, `catalog.py`, `require_restaurant_admin_user`).
3. **الملفات المتوقع تعديلها/إنشاؤها:**
   - تعديل: `backend/app/schemas/catalog.py` (`TrustedStoreDTO`, `PartnerMappingDTO`, `PartnerMappingCreateRequest`, `PartnerMappingUpdateRequest`, وفلاتر القراءة)
   - جديد: `backend/app/services/partner_mapping_service.py`
   - تعديل: `backend/app/api/v1/catalog.py` (مسارات `/stores` و`/mappings` فقط)
   - تعديل: `backend/app/schemas/__init__.py`
   - تعديل (جرد تعاقدي آلي فقط): `docs/api/phase2_backend_api_contract.md` (تحديث الجرد: `19` وظيفي / `21` OpenAPI)
   - جديد + تعديل: `tests/test_phase3_bp2_stores_and_mappings.py` + `tests/conftest.py`.
4. **الأثر على قاعدة البيانات:** **صفر `Migration`.** `INSERT` حصري للأعمدة الـ 8 الممنوحة في `Migration 005` و`UPDATE` حصري للعمودين `(menu_item_id, is_active)` فقط ([`Migration 005:L417-425`](../../alembic/versions/2026_12_15_2200-a1b2c3d4e505_005_canonical_catalog_and_partner_item_mappings.py#L417-L425))، وصفر `DELETE`.
5. **الأثر على الـ API (`4` مسارات وظيفية تحت `/api/v1/catalog/`):**
   - `GET /api/v1/catalog/stores` → `list[TrustedStoreDTO]` (حقول عرض/تصفية آمنة فقط؛ صفر أسرار أو `source_configs`).
   - `GET /api/v1/catalog/mappings` → `PaginatedResponse[PartnerMappingDTO]` (فلاتر: `integration_id`, `branch_id`, `external_store_id`, `menu_item_id`, `match_method`, `is_active`, `page`, `page_size`).
   - `POST /api/v1/catalog/mappings` → `201 Created` (`PartnerMappingDTO`):
     - `match_method = "EXTERNAL_ID"`: يمرّر `external_item_id` عبر `normalize_optional_external_item_id()` (بلا casefold ولا تعديل معرّف، مع رفض المعرّفات غير الآمنة شاملةً `Bidi`/`ZWSP`/`BOM`/`ZWJ`/`ZWNJ`/`Cc`) مع `raw_item_name = None`.
     - `match_method = "NORMALIZED_NAME"`: يشترط `external_item_id = None` ويحسب `normalized_name_key = normalize_catalog_item_name(raw_item_name)`.
     - **أهلية المتجر والفرع الأب (مطابقةً لـ `resolve_branch()`):** يتحقق من وجود `integration_id` و`menu_item_id` ضمن نفس المستأجر، **ومن أن سجل المتجر `(integration_id, external_store_id)` في `branch_partner_mappings` نشط (`bpm.is_active = true`) والفرع الأب المرتبط به في `branches` نشط (`b.is_active = true`) معاً**؛ وإذا كان أيٌّ منهما غير نشط يُرفض الإنشاء (حتى لا يُنشأ ربط يستحيل استخدامه في المحلّل الإنتاجي، دون تعديل `resolve_branch()` أو إضافة أي `Migration`).
     - عند تعارض الفرادة (نشط أو معطّل وفق `Option A`): يعيد `409 Conflict` يوجّه لاستخدام `PATCH`.
   - `PATCH /api/v1/catalog/mappings/{mapping_id}` → `200 OK` (`PartnerMappingDTO`) لتحديث `menu_item_id` و/أو `is_active` في المكان فقط (يرفض أي حقل هوية آخر بـ `422`):
     - **التعطيل وحده (`is_active = false` دون تغيير `menu_item_id`):** مسموح دائماً لأي ربط قائم **بغضّ النظر عن حالة نشاط المتجر أو الفرع الأب**.
     - **إعادة التفعيل (`is_active = true`) أو تغيير `menu_item_id` (سواء منفرداً أو مصحوباً بـ `is_active`):** يشترط أن يكون كلٌّ من **سجل المتجر (`bpm.is_active = true`) والفرع الأب (`branches.is_active = true`) نشطَين**؛ فإذا كان أيٌّ منهما غير نشط يُرفض تعديل `menu_item_id` كما تُرفض إعادة التفعيل.
     - **قراءة الروابط القائمة (`GET /api/v1/catalog/mappings`):** تبقى جميع الروابط القائمة مقروءة بأمان للمراجعة والتعطيل حتى لو أصبح المتجر أو الفرع الأب غير نشط لاحقاً.
6. **اعتبارات الأمان و`RLS`:** تقييد `BRANCH_SUPERVISOR` في `GET /stores` و`GET /mappings` عبر `JOIN branch_partner_mappings` و`bpm.branch_id IN principal.assigned_branch_ids` مع `403` موحّد لفلتر `branch_id` غير المسند (منع oracle)، و`403` على `POST`/`PATCH`؛ وحظر `PLATFORM_SUPER_ADMIN` (`403`)؛ وصفر أسرار أو `source_configs` في DTOs؛ وحماية عزل المستأجر عبر `FORCE RLS` والمفاتيح المركبة الثلاثة (`fk_pmim_integration`, `fk_pmim_store_mapping`, `fk_pmim_menu_item`).
7. **معايير القبول `Offline`:** اختبارات `GET /stores` و`GET /mappings` لـ `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR` (عزل الفروع ومنع oracle)، واختبارات `EXTERNAL_ID` (بما فيها حفظ الأصفار البادئة وحالة الأحرف ورفض المعرّفات غير الآمنة عند الإنشاء) و`NORMALIZED_NAME`، ودورة حياة `Option A` الكاملة (`Create → Deactivate → 409 on duplicate → Re-map/Reactivate via PATCH`)، و**اختبارات أهلية المتجر والفرع الأب** (رفض `POST /mappings`، ورفض إعادة التفعيل `PATCH is_active=true`، ورفض تعديل `menu_item_id` منفرداً أو مصحوباً بـ `is_active` عند كون `bpm.is_active=false` أو `branches.is_active=false`؛ مقابل نجاح التعطيل وحده `PATCH {"is_active": false}` دون تغيير `menu_item_id` ونجاح `GET /mappings` للمراجعة حتى عندما يصبح المتجر أو الفرع الأب غير نشط)، ورفض تعديل حقول الهوية (`422`)، وفحص حصر أعمدة `INSERT`/`UPDATE` وغياب `DELETE`، و`check_api_inventory.py = 0`، و`python -O -m pytest`.
8. **معايير القبول الحية المستقبلية على PostgreSQL:** إثبات `uq_pmim_scope_external_item_id` و`uq_pmim_scope_normalized_name` (شاملاً الصف المعطّل)، و`fk_pmim_store_mapping` و`fk_pmim_menu_item`، و`42501` عند محاولة `DELETE` أو `UPDATE` لغير `(menu_item_id, is_active)` بدور `ordura_app`، وعزل `FORCE RLS` بين Alpha وBeta.
9. **المخاطر والقرارات المفتوحة:** عدم السماح بإنشاء أو إعادة تفعيل أو تعديل `menu_item_id` لربط يتبع متجراً أو فرعاً أباً غير نشط (متسقاً مع `resolve_branch()` ودون أي تعارض مع قيود `Migration 005` و`Branch` و`BranchPartnerMapping`)، مع إبقاء الروابط القائمة مقروءة وقابلة للتعطيل وحده دائماً. لا قرارات مفتوحة متبقية بعد حسم `OAD-07 A1`.
10. **العناصر المستبعدة صراحةً:** **`GET /api/v1/catalog/unmapped-items` مستبعد كلياً (`OAD-07 A1`)**، حل الكتالوج في `APPLY_EVENT`، تعديل `OrderItemDTO`، أي `Migration`، `Backfill`، الواجهة الأمامية، **وأي تعديل على الوثائق الوصفية وحالة المشروع (`PROJECT_STATUS.md`, `PROJECT_ROADMAP.md`, `PROJECT_BRIEF.md`, `open_decisions.md`)**.
11. **تعريف الإنجاز:** اجتياز اختبارات Offline + `python -O` + `check_api_inventory.py = 0` + `git diff --check = 0` + سلامة الأصول المجمدة والوثائق الوصفية + اعتماد المعماري.
12. **بوابات الاعتماد المعماري:** اعتماد `P3-BP-1` وتفويض مستقل لفتح فرع `feat/phase3-bp2-stores-and-mappings`، ثم مراجعة واعتماد `P3-BP-2` قبل السماح ببدء `P3-BP-3`.

---

### Slice `P3-BP-3` — Trusted Store Propagation & `APPLY_EVENT` Catalog Resolution (`Option 1A`)

1. **الأهداف الدقيقة:** نشر `trusted_external_store_id` المرجعي من `branch_partner_mappings.external_store_id` عبر `resolve_branch()` و`ResolvedEvent`، وبناء `CatalogResolutionService` ودمجه في `apply_event_processor.py` وفق **`Option 1A`** وتمرير `menu_item_id` إلى بوابات `T2` الحالية مع احترام كامل دلالات الحل (`§3.3` شاملةً التمييز بين تنفيذ الاستعلام وحفظ نتيجته، وقاعدة غياب `trusted_external_store_id`).
2. **الاعتماديات وترتيب التنفيذ:** يعتمد على `P3-BP-1` (`catalog_normalization.py`) ويُنفّذ بعد اعتماد وإغلاق `P3-BP-2`.
3. **الملفات المتوقع تعديلها/إنشاؤها:**
   - جديد: `backend/app/services/catalog_resolution_service.py`
   - تعديل: `backend/app/services/ingestion_pipeline_steps.py` (توسيع `_RESOLVE_BRANCH_SQL` لاختيار `bpm.external_store_id` وإضافته لـ `BranchResolutionResult` و`build_resolved_event()`)
   - تعديل: `backend/app/schemas/ingestion.py` (إضافة `trusted_external_store_id: Optional[str] = None` لـ `ResolvedEvent`)
   - تعديل: `backend/app/workers/apply_event_processor.py` (حفظ `NEEDS_REVIEW / UNMAPPED_STORE` عند فشل `resolve_branch()` بـ 0 استعلامات كتالوج؛ وبعد نجاحه استدعاء `resolve_order_items_catalog()` بعد الخطوة 6 وقبل `L1`/`SAVEPOINT` لكل `ORDER_UPSERT` يحمل `trusted_external_store_id` موثوقاً، مع التخطّي الآمن لغياب الحقل الاختياري بـ `menu_item_id = None` للبنود دون رفض الطلب أو البحث عبر متاجر أخرى)
   - تعديل: `backend/app/services/order_management_service.py` (تمرير `resolved_menu_item_ids: Optional[Mapping[int, Optional[uuid.UUID]]] = None` إلى `apply_event()` و`serialize_canonical_items_for_gateway()` بحيث لا تُكتب في `Order Core` إلا عند الإنشاء `CREATED` أو الاستبدال الفعلي `ARCHIVE_AND_REPLACE`، دون لمس `compute_order_content_hash_v1()`)
   - جديد + تعديل: `tests/test_phase3_bp3_apply_event_catalog_resolution.py` + `tests/conftest.py`.
4. **الأثر على قاعدة البيانات:** **صفر `Migration`.** قراءة مجمّعة (`Batched SELECT`) بدور `ordura_worker_apply` على `public.partner_menu_item_mappings` تحت `pmim_worker_apply_select_rls` (`Migration 005:L427-430,L470-472`)، وتمرير `menu_item_id` عبر `items_json` لبوابات `fn_t2_insert_new_order` و`fn_t2_archive_and_replace_order_content` القائمة.
5. **الأثر على الـ API:** **صفر تغيير في مسارات أو عقود API.** يبقى `OrderItemDTO` دون تغيير (`OAD-05`)، ويبقى `PARSE_RAW` بلا أي قراءة للكتالوج.
6. **اعتبارات الأمان و`RLS`:** تنفيذ `SELECT` المجمّع داخل `worker_rls_transaction` (`ordura_worker_apply`) بتصفية `(tenant_id, integration_id, trusted_external_store_id, is_active = true)` دون أي وصول مباشر لـ `Order Core` (`T45` مصون 100%)، وبصفر كائنات ORM معلّقة قبل `_assert_no_pending_orm_writes(session)` و`SAVEPOINT`. يبقى فشل `resolve_branch()` محكوماً بـ `NEEDS_REVIEW / UNMAPPED_STORE` دون كتالوج أو `Order Core`، وعند غياب `trusted_external_store_id` الاختياري بعد نجاح حل الفرع يتوقف البحث عن الكتالوج دون أي تسريب عبر متاجر أخرى ودون رفض الطلب.
7. **معايير القبول `Offline`:**
   - اختبار كل قاعدة من قواعد `Resolution Semantics` (`§3.3.ب`):
     - مطابقة `EXTERNAL_ID` (حفظ حالة الأحرف والأصفار البادئة والترقيم والمحارف الداخلية) + إثبات **عدم السقوط** إلى `NORMALIZED_NAME` عند وجود `external_item_id` غير مطابق.
     - **توافق الاستقبال الوارد مع تشديد سياسة معرّفات الكتالوج (`OAD-01`):** حدث وارد يحمل `external_item_id` غير `NULL` يقبله عقد الاستقبال القائم وترفضه سياسة معرّفات الكتالوج (مثل `ZWJ`/`ZWNJ`/`Bidi`/`Cc` غير `NUL`) يُعالج طبيعياً بعد نجاح حل الفرع، ويُتخطّى حل الكتالوج لذلك البند فقط (`menu_item_id = None`)، **بلا سقوط إلى `NORMALIZED_NAME`**، مع حفظ `external_item_id` الوارد في `Order Core` دون تعديل صامت.
     - مطابقة `NORMALIZED_NAME` عند `external_item_id is None` فقط.
     - `pmim.is_active = false` → `None` حتى لو `menu_items.is_active = true`.
     - `pmim.is_active = true` مع `menu_items.is_active = false` → يُحلّ بنجاح (فصل الأهلية عن توافر الكتالوج).
     - عدم التطابق أو فشل تطبيع الاسم (عند `external_item_id is None`) → `menu_item_id = None` والطلب يُقبل بنجاح.
     - **اختبار الحالة 1 — متجر غير مربوط أو ربط/فرع غير نشط (`resolve_branch()` fails):** إرجاع `NEEDS_REVIEW / UNMAPPED_STORE`، **0 استعلامات كتالوج**، و**0 كتابات في `Order Core`** دون أي تجاوز لتحقق الفرع أو استخدام معرّف متجر خام غير موثّق.
     - **اختبار الحالة 2 — نجاح حل الفرع مع غياب `trusted_external_store_id` الاختياري (`None` أو فارغ):** تخطّي حل الكتالوج بـ **0 استعلامات كتالوج** + `menu_item_id = None` لجميع البنود + استمرار المعالجة الطبيعية للطلب للفرع المحلول مسبقاً دون البحث في متاجر أخرى أو رفض الطلب.
     - **اختبار الحل الإنتاجي الناجح:** إثبات أن `trusted_external_store_id` مأخوذ حصراً من صف `branch_partner_mappings` النشط المطابق في قاعدة البيانات، وليس من قيمة خام غير موثّقة.
     - **عدم تعديل `order_items` في الحدث المكرر بعد تغيّر الروابط (`DUPLICATE_IGNORED` / `SAFE_BUMP`):** اختبار يثبت أنه عند وصول حدث `ORDER_UPSERT` مطابق في المحتوى (`content_hash v1` متطابق) بعد إنشاء أو تعديل روابط الكتالوج، **لا يُستدعى استبدال المحتوى ولا يتغيّر `order_items.menu_item_id` للطلب القائم — وذلك دون افتراض عدم تنفيذ استعلام الكتالوج قبل `L1`** (إذ يُنفّذ الاستعلام طبيعياً وفق `Option 1A` لكن نتيجته لا تُحفظ في `Order Core` إلا في `CREATED` و`ARCHIVE_AND_REPLACE`).
   - اختبار ترتيب `Option 1A` قبل `L1` و`SAVEPOINT`، و**0 استعلامات كتالوج** في `STATUS_CHANGE`، و**فحص AST لـ `PARSE_RAW`** لإثبات غياب أي قراءة للكتالوج.
   - اختبار ثبات `content_hash v1` حرفياً مع أو بدون `menu_item_id`، ومساري الإدراج والاستبدال (`insert_new_order` و`archive_and_replace_order_content`)، وبقاء `OrderItemDTO` دون تغيير، وعدم تعديل عقد الاستقبال الوارد القائم.
   - اجتياز `python -O -m pytest` وكامل انحدار Phase 1 & 2 وPre-Phase 3 و`P3-BP-1..2`.
8. **معايير القبول الحية المستقبلية على PostgreSQL:** تشغيل `execute_apply_event` حياً بدور `ordura_worker_apply` على `ordura_test:15432` لإثبات حفظ `order_items.menu_item_id` (المطابق و`NULL`) عند الإنشاء والاستبدال الفعلي، وعدم تعديل `order_items.menu_item_id` عند إعادة إرسال حدث مطابق في المحتوى بعد إنشاء ربط جديد (دون افتراض منع استعلام القراءة قبل `L1`)، والعزل عبر `FORCE RLS` و`fk_order_items_menu_item`، وحفظ `order_content_revision_items` كـ Append-Only بالقيمة القديمة عند الاستبدال، و`Idempotency` والتراجع النظيف للـ `SAVEPOINT`، وصفر `deadlocks` وصمود `T45` بـ 4 طبقات.
9. **المخاطر والقرارات المفتوحة:** حفظ التوافق العكسي مع اختبارات Phase 2 Slice 5 عبر `trusted_external_store_id: Optional[str] = None` مع سلوك التخطّي الآمن (دون استعلام ودون رفض الطلب) عند غيابه **بعد نجاح حل الفرع فقط**، بينما في المسار الإنتاجي تملؤه `resolve_branch()` دائماً من `bpm.external_store_id` (وتعيد `NEEDS_REVIEW / UNMAPPED_STORE` عند فشل الحل). وبسبب منع `DELETE` ووجود `ON DELETE RESTRICT` على `menu_items`، فإن أي `menu_item_id` مُسترجع قبل `L1` لا يمكن حذفه قبل إدراجه في `order_items`.
10. **العناصر المستبعدة صراحةً:** أي قراءة كتالوج في `PARSE_RAW`، أي تعديل في `content_hash v1` أو `order_content_revision_items` أو `OrderItemDTO` أو `Migrations 001–006`، أي `Backfill` أو تحديث تلقائي لطلبات قائمة عند تطابق المحتوى، الواجهة الأمامية، **وأي تعديل على الوثائق الوصفية وحالة المشروع (`PROJECT_STATUS.md`, `PROJECT_ROADMAP.md`, `PROJECT_BRIEF.md`, `open_decisions.md`)**.
11. **تعريف الإنجاز:** اجتياز كامل اختبارات `P3-BP-3` + `python -O` + فحص AST لـ `PARSE_RAW` + انحدار كامل + `git diff --check = 0` + سلامة SHA-256 للأصول المجمدة والوثائق الوصفية + اعتماد المعماري.
12. **بوابات الاعتماد المعماري:** اعتماد `P3-BP-2` وتفويض مستقل لفتح فرع `feat/phase3-bp3-apply-event-catalog-resolution`، ثم اعتماد `P3-BP-3` قبل الانتقال إلى بوابة التحقق الحية المستقلة.

---

### Slice `P3-BP-4` — Controlled Historical Backfill *(DEFERRED — خارج التسلسل الأساسي)*

- **الحالة:** **`Deferred`** (`OAD-04`) — **غير مصرح به ولا يُدرج في تسلسل `P3-BP-1..3`؛ يُمنع أي تعديل على البيانات التاريخية.**
- **إيضاح حدود الاسترداد المستقبلي:** حتى لو اعتُمدت مستقبلاً `Migration 007` لإضافة `orders.external_store_id`، فإن ذلك يوفّر نسب متجر دائماً للطلبات المكتوبة **بعد ذلك التغيير فقط**، **ولا يستعيد تلقائياً نسب المتجر المفقود للسجلات الأقدم**؛ كما أن الطلبات القائمة التي حُفظت بـ `menu_item_id = NULL` قبل إنشاء روابط الكتالوج لا تُحدّث تلقائياً بوصول أحداث مطابقة في المحتوى (`DUPLICATE_IGNORED` / `SAFE_BUMP`)، ويجب تقييم أي معالجة تاريخية لها بقرار وتفويض مستقل تماماً خصوصاً حيث يسمح `OD-02` بتعدد المتاجر الخارجية للفرع الواحد، مع حفظ `T45` وAppend-Only `order_content_revision_items` ومنع `ordura_app` من أي `UPDATE` مباشر على `Order Core`.

---

## 7. File Impact Matrix

| الملف | الشريحة / المرحلة | نوع التغيير وحوكمة التعديل | المبرر المصدري |
| :--- | :---: | :---: | :--- |
| `backend/app/services/catalog_normalization.py` | `P3-BP-1` | **جديد** | `normalize_catalog_item_name()` + `normalize_optional_external_item_id()` وفق `OAD-01`. |
| `backend/app/schemas/catalog.py` | `P3-BP-1`, `P3-BP-2` | **جديد ← تعديل** | DTOs الصارمة (`extra="forbid"`) لـ `items` ثم `stores` و`mappings`. |
| `backend/app/services/catalog_service.py` | `P3-BP-1` | **جديد** | خدمة `menu_items` (Core `insert`/`update` بالأعمدة الممنوحة فقط، بلا `DELETE`). |
| `backend/app/api/v1/catalog.py` | `P3-BP-1`, `P3-BP-2` | **جديد ← تعديل** | راوتر `/api/v1/catalog` لموارد `/items` ثم `/stores` و`/mappings` (دون `/unmapped-items`). |
| `backend/app/api/deps.py` | `P3-BP-1` | **تعديل** | إضافة `require_restaurant_admin_user` (`OAD-02`) وإصلاح `GAP-06` في `_extract_dashboard_token_claims`. |
| `backend/app/api/router.py` | `P3-BP-1` | **تعديل** | ربط `catalog.router` تحت `/catalog`. |
| `backend/app/schemas/__init__.py` | `P3-BP-1`, `P3-BP-2` | **تعديل** | تصدير مخططات الكتالوج. |
| `backend/app/services/partner_mapping_service.py` | `P3-BP-2` | **جديد** | اكتشاف `stores` وإدارة `partner_menu_item_mappings` بدورة `Option A` وعزل الفروع واشتراط نشاط المتجر والفرع الأب للإنشاء وإعادة التفعيل وتعديل `menu_item_id` (مع إبقاء التعطيل وحده والمراجعة متاحين دائماً). |
| `backend/app/services/catalog_resolution_service.py` | `P3-BP-3` | **جديد** | `resolve_order_items_catalog()` (`Batched SELECT` تحت `ordura_worker_apply` وRLS). |
| `backend/app/services/ingestion_pipeline_steps.py` | `P3-BP-3` | **تعديل** | اختيار وتمرير `bpm.external_store_id` الموثوق في `resolve_branch()` و`build_resolved_event()` دون تغيير سلوك `UNMAPPED_STORE` أو عقد الاستقبال. |
| `backend/app/schemas/ingestion.py` | `P3-BP-3` | **تعديل** | إضافة `trusted_external_store_id` الاختياري إلى `ResolvedEvent` (دون تعديل عقد `external_item_id` الوارد). |
| `backend/app/workers/apply_event_processor.py` | `P3-BP-3` | **تعديل** | حفظ `NEEDS_REVIEW / UNMAPPED_STORE` عند فشل `resolve_branch()`، وبعد نجاحه دمج استعلام حل الكتالوج في موضع `Option 1A` قبل `L1`/`SAVEPOINT` لكل `ORDER_UPSERT` يحمل `trusted_external_store_id` مع التخطّي الآمن عند غياب الحقل الاختياري. |
| `backend/app/services/order_management_service.py` | `P3-BP-3` | **تعديل** | تمرير `resolved_menu_item_ids` إلى `serialize_canonical_items_for_gateway()` لحفظها في `Order Core` عند الإنشاء والاستبدال الفعلي فقط (دون لمس `content_hash v1`). |
| `docs/api/phase2_backend_api_contract.md` | `P3-BP-1`, `P3-BP-2` | **تعديل (جرد تعاقدي آلي فقط)** | تحديث جرد المسارات الموحّد (`15` ثم `19` وظيفي) لاجتياز `scripts/check_api_inventory.py` (`OAD-06`). |
| `tests/test_phase3_bp1_catalog_normalization_and_items.py` | `P3-BP-1` | **جديد** | اختبارات Offline لـ `P3-BP-1` (شاملة كامل مصفوفة `OAD-01` وفصل سياسة معرّفات الكتالوج، ومصفوفة `OAD-02`). |
| `tests/test_phase3_bp2_stores_and_mappings.py` | `P3-BP-2` | **جديد** | اختبارات Offline لـ `P3-BP-2` (`stores`, `mappings`, `Option A`, أهلية المتجر والفرع الأب، `BRANCH_SUPERVISOR`). |
| `tests/test_phase3_bp3_apply_event_catalog_resolution.py` | `P3-BP-3` | **جديد** | اختبارات Offline لـ `P3-BP-3` (دلالات الحل، `UNMAPPED_STORE` مقابل غياب `trusted_external_store_id` الاختياري، توافق `external_item_id` الوارد، عدم تعديل `order_items` في الحدث المكرر دون افتراض منع الاستعلام، `Option 1A`، `PARSE_RAW` AST). |
| `tests/conftest.py` | `P3-BP-1..3` | **تعديل** | تسجيل دوال الاختبار Offline الجديدة صراحةً في `EXPLICIT_OFFLINE_TESTS_BY_PATH`. |
| **الوثائق الوصفية وحالة المشروع (4 ملفات موحدة):**<br>`docs/project/PROJECT_STATUS.md`<br>`docs/project/PROJECT_ROADMAP.md`<br>`docs/project/PROJECT_BRIEF.md`<br>`docs/decisions/open_decisions.md` | **مهمة مستقلة بعد بوابة التحقق فقط** | **مجمّدة طوال `P3-BP-1..3` — مؤهّلة للتعديل حصراً في مهمة `Documentation Alignment` منفصلة ومصرّح بها صراحةً بعد بوابة التحقق** | يُمنع تعديل أيٍّ من هذه الملفات الأربعة داخل شرائح التنفيذ `P3-BP-1`, `P3-BP-2`, `P3-BP-3`؛ وتُحدّث دفعةً واحدة بتفويض مستقل بعد إغلاق بوابة التحقق. |
| **الأصول المعمارية المجمدة دائماً:**<br>`Migrations 001–006`, `alembic/env.py`, `tests/db_guard.py`, `ADR-001..006`, `ERD`, `ORDURA Ingestion Pipeline v0.3.1.1`, `Canonical Order Model`, `ORDURA – Backend Architecture v0.1.2` *(وعقد `OrderItemDTO` خلال `P3-BP-1..3`)* | **جميع المراحل** | **مجمّدة دائماً (`PERMANENTLY FROZEN — NEVER MODIFIED`)** | التحقق ببصمات SHA-256 و`git diff` في كل شريحة وفي مهمة التوثيق اللاحقة. |

---

## 8. Offline and Live Verification Strategy

### 8.1 التحقق `Offline / ASGI` (إلزامي لكل شريحة قبل المراجعة — صفر اتصالات DB)

- **في `P3-BP-1`:** مصفوفة اختبارات `OAD-01` الكاملة (ترتيب الخطوات الـ 8 لأسماء الكتالوج، حفظ العربية و`ZWJ`/`ZWNJ`، رفض `Cc`/`Bidi`/`ZWSP`/`BOM`؛ وحفظ دلالة المعرّفات الصالحة ورفض المعرّفات غير الآمنة شاملةً `ZWJ`/`ZWNJ` في `normalize_optional_external_item_id()` لإعداد روابط الكتالوج دون مساس بعقد الاستقبال القائم)، ومصفوفة `OAD-02` (`401`/`403`/`200`/`201`/`404`/`409`/`422`)، وفحص SQL لحصر الأعمدة وغياب `DELETE`، و`check_api_inventory.py = 0`، و`python -O -m pytest`.
- **في `P3-BP-2`:** عزل الفروع لـ `BRANCH_SUPERVISOR` في `/stores` و`/mappings` ومنع `branch oracle`، ودورة حياة `Option A` الكاملة، وأهلية المتجر والفرع الأب (رفض الإنشاء وإعادة التفعيل وتعديل `menu_item_id` عند عدم نشاط `bpm` أو `branches` مع بقاء المراجعة والتعطيل وحده متاحين دائماً)، ورفض تعديل أعمدة الهوية في `PATCH`، وخلو DTOs من الأسرار، وتطابق OpenAPI و`check_api_inventory.py = 0`، و`python -O -m pytest`.
- **في `P3-BP-3`:** كامل قواعد `Resolution Semantics` (شاملةً `No Fallback`، وتوافق الاستقبال الوارد عند ورود `external_item_id` ترفضه سياسة الكتالوج دون رفض الطلب أو تعديل المعرّف أو السقوط لـ `NORMALIZED_NAME`، وفصل `pmim.is_active` عن `menu_items.is_active`، والتمييز الصريح بين الحالة 1 `UNMAPPED_STORE -> NEEDS_REVIEW` بـ 0 استعلامات كتالوج و0 كتابات `Order Core`، والحالة 2 التخطّي الآمن لغياب `trusted_external_store_id` الاختياري بعد نجاح حل الفرع فقط، ومصدر `bpm.external_store_id` الموثوق في الحل الإنتاجي، **واختبار صريح يثبت عدم تعديل `order_items.menu_item_id` في حالتي الحدث المكرر `DUPLICATE_IGNORED` و`SAFE_BUMP` بعد تغيّر الروابط دون افتراض عدم تنفيذ استعلام الكتالوج قبل `L1`**)، وترتيب `Option 1A` قبل `L1`/`SAVEPOINT`، وصفر استعلامات في `STATUS_CHANGE`، وفحص AST لـ `PARSE_RAW`، وثبات `content_hash v1` و`OrderItemDTO`، و`python -O -m pytest`.

### 8.2 التحقق الحي المستقبلي على `PostgreSQL 18.4` (`Future Authorization Only`)

يُنفّذ بعد اكتمال واعتماد `P3-BP-1..3` بتفويض مستقل وخطة منفصلة على `127.0.0.1:15432 / ordura_test` (معزولاً تماماً عن `ordura_dev:5432`)، ويشمل مسارين متكاملين:
1. **اختبارات الانحدار الحية القابلة للتكرار لجداول الكتالوج (`@pytest.mark.db_integration`):** صلاحيات الأعمدة لـ `ordura_app`، و`42501` عند `DELETE` أو تعديل أعمدة محظورة، وعزل `FORCE RLS` بين مستأجرين، وفهارس `Option A`، والمفاتيح المركبة `fk_pmim_*` و`fk_order_items_menu_item (ON DELETE RESTRICT)`.
2. **اختبارات `E2E` الحية لحل الكتالوج (`APPLY_EVENT → Order Core`):** عمل `ordura_worker_apply` حياً عبر `fn_t2_insert_new_order` و`fn_t2_archive_and_replace_order_content` لـ `EXTERNAL_ID` و`NORMALIZED_NAME` وغير المطابق (`NULL`)، وعدم تعديل `order_items.menu_item_id` في `Order Core` عند إعادة إرسال حدث مطابق في المحتوى بعد إنشاء ربط جديد (مع قبول تنفيذ استعلام القراءة قبل `L1` طبيعياً وفق `Option 1A`)، وثبات `order_content_revision_items` كـ Append-Only، و`Idempotency` والتراجع عند `L3 CAS = 0`، وتوازي `L1/L2` بصفر `deadlocks`، وصمود `T45` بـ 4 طبقات.

---

## 9. Risks and Remaining Open Items

| البند | النوع | التصنيف / المعالجة في `v1.0.3 Final Clarified` |
| :--- | :---: | :--- |
| **إرسال أعمدة محظورة من SQLAlchemy ORM تحت `ordura_app`** | خطر تقني (عالٍ) | مغلق تصميمياً عبر فرض Core `insert().values(...)` / `update().values(...)` بقائمة الأعمدة الممنوحة صراحةً في `Migration 005` + اختبار SQL + تحقق حي لاحق. |
| **تسرّب بيانات فرع غير مسند لـ `BRANCH_SUPERVISOR`** | خطر أمني (عالٍ) | مغلق عبر فرض `JOIN branch_partner_mappings` و`bpm.branch_id IN principal.assigned_branch_ids` و`403` موحّد (منع oracle). |
| **الخلط بين فشل حل الفرع (`UNMAPPED_STORE`) وغياب `trusted_external_store_id` الاختياري** | خطر سلوكي (متوسط) | مغلق صراحةً في `§3.3.أ`: فشل `resolve_branch()` (متجر غير مربوط أو ربط/فرع غير نشط) يُبقي `NEEDS_REVIEW / UNMAPPED_STORE` بـ 0 استعلامات كتالوج و0 كتابات `Order Core`؛ بينما التخطّي الآمن لغياب `trusted_external_store_id` الاختياري يسري فقط بعد نجاح حل الفرع رسمياً. |
| **الخلط بين تنفيذ استعلام الحل وحفظ النتيجة في `DUPLICATE_IGNORED` / `SAFE_BUMP`** | حدود منتج وتنفيذ موثّقة | موضّح صراحةً في `§3.3.ب (8)`: الاستعلام يُنفذ قبل `L1` لكل `ORDER_UPSERT` يحمل `trusted_external_store_id`، لكن الحفظ في `Order Core` يحدث فقط عند الإنشاء أو الاستبدال الفعلي؛ السجلات السابقة تتطلب قراراً وتفويضاً مستقلاً (`P3-BP-4`). |
| **حظر أعمى لأحرف `Cf` أو تشويه معرّف `external_item_id` أو كسر توافق الاستقبال** | خطر دلالي وتوافقي (متوسط) | مغلق كلياً في `§3.1`: أسماء الكتالوج العربية تحفظ `ZWJ`/`ZWNJ`؛ ومعرّفات روابط الكتالوج المبهمة تحفظ الدلالة (لا `casefold`/حذف أصفار/ترقيم/طيّ داخلي) وترفض `ZWJ`/`ZWNJ`/`Bidi`/`Cf`؛ بينما يبقى عقد الاستقبال الوارد دون تعديل ولا يُرفض الطلب السليم أو يُسقط لـ `NORMALIZED_NAME` عند عدم أهلية المعرّف للكتالوج. |
| **إنشاء أو إعادة تفعيل أو تعديل `menu_item_id` لرابط كتالوج يتبع متجراً أو فرعاً أباً غير نشط** | خطر تشغيلي (منخفض) | مغلق صراحةً في `P3-BP-2`: اشتراط `bpm.is_active = true` و`branches.is_active = true` للإنشاء وإعادة التفعيل وتعديل `menu_item_id`، مع إبقاء المراجعة والتعطيل وحده (`is_active = false` دون تغيير `menu_item_id`) متاحين دائماً. |
| **تقييم `unmapped-items` (`A2` أو `B`) و`Historical Backfill` (`P3-BP-4`)** | قرارات مستقبلية منفصلة | مؤجّلة رسمياً خارج التسلسل الأساسي (`OAD-07 A1` و`OAD-04`) ولا تُفتح إلا بقرار معماري مستقل. |
| **مهمة المواءمة التوثيقية المستقلة للوثائق الأربع:**<br>• `docs/project/PROJECT_STATUS.md`<br>• `docs/project/PROJECT_ROADMAP.md`<br>• `docs/project/PROJECT_BRIEF.md`<br>• `docs/decisions/open_decisions.md` | مهمة توثيقية مستقلة بعد بوابة التحقق | **مجمّدة بالكامل طوال تنفيذ `P3-BP-1` و`P3-BP-2` و`P3-BP-3`**؛ ومؤهّلة للتعديل حصراً في مهمة `Documentation Alignment` منفصلة ومصرّح بها صراحةً بعد إغلاق بوابة التحقق لـ `Phase 3 Backend Prep` دون المساس بالأصول المعمارية المجمدة دائماً. |

---

## 10. Detailed Recommended Execution Order

```text
[1. Architect Final Planning Approval — COMPLETED: 2026-12-17]
[2. Separate Explicit Implementation Authorization for P3-BP-1 — PENDING]
        │
        ▼
(1) P3-BP-1 — Catalog Normalization (OAD-01) + Menu Items CRUD + Admin RBAC + GAP-06
    Branch: feat/phase3-bp1-catalog-items
    Docs Scope: Machine-checked API inventory only (docs/api/phase2_backend_api_contract.md)
                [PROJECT_STATUS / PROJECT_ROADMAP / PROJECT_BRIEF / open_decisions FROZEN]
    Deliverable: Offline Tests + python -O + check_api_inventory (15 func / 17 OpenAPI)
        │  [Architect Review & Approval Gate → Separate Authorization for P3-BP-2]
        ▼
(2) P3-BP-2 — Trusted Stores + Partner Mappings (Option A; NO /unmapped-items)
    Branch: feat/phase3-bp2-stores-and-mappings
    Docs Scope: Machine-checked API inventory only (docs/api/phase2_backend_api_contract.md)
                [PROJECT_STATUS / PROJECT_ROADMAP / PROJECT_BRIEF / open_decisions FROZEN]
    Deliverable: Offline Tests + python -O + check_api_inventory (19 func / 21 OpenAPI)
        │  [Architect Review & Approval Gate → Separate Authorization for P3-BP-3]
        ▼
(3) P3-BP-3 — Trusted Store Propagation + APPLY_EVENT Catalog Resolution (Option 1A)
    Branch: feat/phase3-bp3-apply-event-catalog-resolution
    Docs Scope: ZERO documentation edits
                [PROJECT_STATUS / PROJECT_ROADMAP / PROJECT_BRIEF / open_decisions FROZEN]
    Deliverable: Offline Tests + Resolution Semantics (lookup vs. persistence & missing store skip)
                 + PARSE_RAW AST + content_hash Parity
        │  [Architect Review & Approval Gate]
        ▼
(4) Separately Authorized Live PostgreSQL Verification Gate (ordura_test:15432)
    Scope: Repeatable Catalog RLS/Column-GRANTs + Option A + APPLY_EVENT E2E + T45
        │  [Architect Gate Closure Authorization]
        ▼
(5) Separately Authorized Post-Gate Documentation Alignment Task (Docs-Only PR)
    Exact 4-File Scope:
      - docs/project/PROJECT_STATUS.md
      - docs/project/PROJECT_ROADMAP.md
      - docs/project/PROJECT_BRIEF.md
      - docs/decisions/open_decisions.md
    (Permanently Frozen Baselines remain untouched)
        │
        ▼
[Phase 3 Backend Prep CLOSED → Ready for Phase 3 Frontend (Arabic RTL SPA)]
    (Deferred: P3-BP-4 Historical Backfill & any future OAD-07 / Migration 007 ADR)
```

---

## 11. Final Readiness Assessment

- **الاعتماد الرسمي وجاهزية النشر (`v1.0.3 Final Clarified`):** خط أساس التخطيط `v1.0.3 (Final Clarified)` **معتمد رسمياً من المعماري في `2026-12-17`** (`§12`)، وبعد مواءمة ما قبل النشر هذه أصبحت الوثيقة متسقة داخلياً بالكامل وجاهزة للنشر دون تغيير أي من قرارات `OAD-01..07` أو تقسيم الشرائح أو حوكمة الوثائق.
- **حالة التغييرات المنفّذة فعلياً:** أُنشئت وثيقة التخطيط هذه والتُزم بها واعتمادها عمداً في مهمة التوثيق المستقلة على الفرع `docs/phase3-backend-prep-plan-v1.0.3`؛ **ولم يُعدَّل أي كود تطبيقي، ولم تُجرَ أي تغييرات أو ترحيلات على قاعدة البيانات، ولم تُشغَّل أي اختبارات تطبيقية، ولم يُنشأ أي فرع تنفيذ برمجي، ولم يُمنح أي تفويض لتنفيذ المرحلة الثالثة (`Phase 3`)**.
- **التفويض المعلّق الوحيد:** يبقى التفويض الوحيد المعلّق هو صدور **إذن تنفيذ مستقل وصريح (`Go-Ahead`) من المعماري لبدء `P3-BP-1` فقط** (على فرع `feat/phase3-bp1-catalog-items`)، ولا تتلقى أي شريحة لاحقة تفويضاً تلقائياً.

---

## 12. Formal Architectural Approval Record

**Approval Status:** `APPROVED — FINAL PLANNING BASELINE`

**Approved Document:** `ORDURA — Phase 3 Backend Prep: Final Architecture Decision & Execution Plan v1.0.3 (Final Clarified)`

**Approval Date:** `2026-12-17`

**Approving Authority:** `Project Architect`

### Approval Decision

The Project Architect formally approves version `v1.0.3 (Final Clarified)` as the authoritative and final planning baseline for ORDURA Phase 3 Backend Prep.

This approval adopts the architectural decisions `OAD-01` through `OAD-07`, the scope and boundaries of `P3-BP-1` through `P3-BP-3`, the deferred status of `P3-BP-4`, the verification strategy, and the documentation governance rules defined in this document.

This approved version supersedes earlier planning drafts for Phase 3 Backend Prep.

### Implementation Authorization Boundary

**This approval does not authorize implementation.**

The following restrictions remain in force:

1. `P3-BP-1` requires a separate, explicit implementation authorization from the Project Architect.
2. `P3-BP-2` cannot begin until `P3-BP-1` has been reviewed and formally accepted, followed by a separate authorization.
3. `P3-BP-3` cannot begin until `P3-BP-2` has been reviewed and formally accepted, followed by a separate authorization.
4. Live PostgreSQL verification requires separate authorization and its own execution plan.
5. `P3-BP-4` remains deferred and unauthorized.
6. No Migration 007 is authorized.
7. All permanently frozen architectural documents and migrations remain frozen.
8. The four project-status and descriptive documents remain frozen throughout the three implementation slices and may only be updated through the separately authorized post-verification documentation alignment task.

### Governance Rule

The Markdown file at:

`docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md`

is the authoritative planning reference for Phase 3 Backend Prep.

Any proposed change to its approved architectural decisions or execution scope requires explicit review and approval by the Project Architect. Do not silently modify this baseline during implementation.

---

This approval record formally establishes planning baseline approval as complete while preserving the strict boundary that no implementation authorization has been granted.
