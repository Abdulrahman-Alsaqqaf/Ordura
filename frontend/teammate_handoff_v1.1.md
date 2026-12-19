# ORDURA — Frontend Foundation & Teammate Handoff Guide (`v1.1`)

> **حالة الوثيقة:** حزمة تسليم وتوثيق موفّقة للواجهة الأمامية (**Frontend Foundation — Reconciled Documentation Handoff v1.1** — لم يبدأ `Slice F0` بعد)\
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لتكامل بيانات الطلبات والتحليلات للمطاعم متعددة تطبيقات التوصيل\
> **العقد المرجعي المعتمد:** Backend API Contract **`v2.3.0`** ([`docs/api/phase2_backend_api_contract.md`](../docs/api/phase2_backend_api_contract.md)) + لقطة OpenAPI `3.1.0` الثابتة [`frontend/openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json) (محفوظة دون تعديل يدوي ومطابقة لـ `main`)\
> **أساس Backend المرجعي المدمج:** **`main @ 8066ca7082ac76cad6786e42a5d8c94ae658f836`** بعد دمج **PR #6** (`1745062` — مواءمة التوثيق)، و**PR #7** (`e51592c` — شرائح `P3-BP-1..3` + إصلاح توافق `HTTP 422` في `2db0447` + `17` اختباراً `Offline` + عقد API `v2.3.0`)، و**PR #8** (`9e347f8` — حزمة اختبارات PostgreSQL الحية الـ `13`)، و**PR #9** (`8066ca7` — توثيق ما بعد الدمج ودليل الاختبارات الحية [`docs/development/phase3_live_postgresql_test_runbook.md`](../docs/development/phase3_live_postgresql_test_runbook.md))\
> **فرع تنفيذ مطور الواجهة:** `feat/frontend-foundation` (يُنشأ مباشرةً من أحدث **`origin/main`** داخل **Clone مستقل ونظيف** بعد دمج حزمة `v1.1` في `main`؛ انظر §8)\
> **حالة التحقق ووضع التشغيل:** **`Mock Mode` أولاً** (`VITE_DATA_MODE=mock`) — **بوابة `Backend Prep Live Gate`: `CLOSED — PASS`** · **حالة `Frontend Live Mode`: غير متحقق منه بعد (`Not Verified`)**

---

## 1. ملخص المهمة والحدود الإلزامية (`Scope & Hard Boundaries`)

المطلوب بناء الأساس التأسيسي للواجهة الأمامية لمنصة **ORDURA** كتطبيق ويب أحادي الصفحة عربي أولاً (**Arabic-First RTL SPA**) باستخدام `React + TypeScript + Vite`، استناداً حرفياً إلى عقد الـ API المعتمد **`v2.3.0`** المدمج رسمياً في `main`.

### قواعد الحوكمة والعزل الإلزامية (غير قابلة للتجاوز)
1. **حصر التعديلات داخل `frontend/**` فقط:** كل ملف يُنشأ أو يُعدَّل يجب أن يقع حصراً تحت `frontend/**` (بما في ذلك إنشاء `frontend/.gitignore` مستقل في `Slice F0` لأن ملف `.gitignore` الجذري لا يشمل `node_modules/` أو `.vite/` أو `coverage/`).
2. **حظر لمس ما خارج `frontend/**` وحفظ لقطة OpenAPI:** يُمنع منعاً باتاً تعديل أو حذف أو إعادة تسمية أي ملف داخل `backend/**` أو `alembic/**` أو `tests/**` أو `scripts/**` أو `docs/**` أو ملفات جذر المستودع؛ كما يُمنع تعديل [`frontend/openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json) يدوياً.
3. **العمل من Clone مستقل ونظيف والتفرّع المباشر من `origin/main`:**
   - بعد دمج PR حزمة التسليم المحدّثة **`v1.1`** في `main`، ينشئ مطور الواجهة **Clone مستقلاً ونظيفاً** ويتفرّع منه مباشرةً إلى **`feat/frontend-foundation`** انطلاقاً من أحدث **`origin/main`** (حيث أصبحت شرائح `P3-BP-1..3` وإصلاح `2db0447` وملفات اختبارات PostgreSQL الحية مدمجة رسمياً في `main` عبر PR #7 وPR #8).
   - **لا يعمل المطور مباشرةً على `main`** ولا يلمس أو يتفرّع من فرع الأرشيف التاريخي `docs/frontend-foundation-handoff` (`v1.0`).
4. **بوابة المراجعة والدمج:** يُفتح Pull Request الخاص بالتنفيذ من فرع المطور **`feat/frontend-foundation`** نحو **`main`** بعد استيفاء جميع معايير القبول في §9، ولا يُدمج دون مراجعة واعتماد صريح من المعماري.
5. **فصل بوابة Backend الحية عن حدود `Frontend Live Mode`:** بوابة التحقق الحي لـ `Phase 3 Backend Prep` على PostgreSQL (`B0-Template → B2`، `13/13` في `B1`) **أُغلقت بـ `PASS` بالفعل** قبل PR #8، بينما يعتمد تطوير وتحقق الواجهة الأمامية حالياً على **`Mock Mode`** حصراً. يُحظر فتح أي اتصال بقاعدة البيانات أو ادعاء التحقق من **`Frontend Live Mode`** قبل تنفيذ اختبار تكامل حي مستقل ومصرّح به بين الواجهة الأمامية والخادم الخلفي.
6. **احترام حدود المنصة (`ADR-001`) والالتزام بالتوصيف الرسمي:**
   - تطبيقات التوصيل الخارجية هي المصدر الأساسي للحقيقة التشغيلية. واجهة ORDURA **لا تدير السائقين، ولا تعدّل حالة الطلب يدوياً (`origin = STAFF` خارج النطاق)، ولا تحتوي على اشتراكات أو فوترة أو خطط مدفوعة، ولا تستدعي مسارات استقبال Webhooks (`/api/v1/ingest/*`)**.
   - **حظر التسمية التجارية البديلة في ملفات Markdown:** يُستخدم التوصيف الرسمي **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** حصراً في جميع الوثائق؛ ويُحظر تماماً إدخال مصطلح البرمجيات كخدمة التجاري المحظور في أي ملف `*.md` داخل `frontend/**` لأن اختبار [`tests/test_pre_phase3_slice4_api_and_docs_readiness.py`](../tests/test_pre_phase3_slice4_api_and_docs_readiness.py) (`test_slice4_d`) يفحص كافة ملفات Markdown في المستودع وسيفشل عند وجوده.

---

## 2. العقد المرجعي المعتمد (`API v2.3.0` + لقطة `OpenAPI 3.1.0`)

يمثل عقد **`v2.3.0`** ([`docs/api/phase2_backend_api_contract.md`](../docs/api/phase2_backend_api_contract.md)) ولقطة **`frontend/openapi/ordura_api_v2.3.0.json`** المرجع الوحيد والثابت للواجهة الأمامية. *(التعديل الوحيد في `backend/` بعد `P3-BP-3` هو Commit `2db0447` على `backend/app/api/v1/catalog.py` لإضافة ثابت التوافق العكسي `HTTP_422_STATUS_CODE` داخل معالجات الاستثناءات، وهو لا يغيّر أي مسار أو مخطط أو مخرج `app.openapi()`.)*

### 2.1 تصنيف العمليات الـ `21` في OpenAPI `3.1.0`

| الفئة | العدد | المسارات | المصادقة و`Security Scheme` و`Origin` | استهلاك الواجهة (SPA) |
| :--- | :---: | :--- | :--- | :--- |
| **Operational Health Probes** | `2` | `GET /health`, `GET /api/v1/health` | عام (`None`) | اختياري لفحص الاتصال في `Live Mode` فقط |
| **Authentication & Sessions** | `4` | `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me` | `HTTPBearer` على `/me`؛ فحص HTTP `Origin` مقابل `CORS_ORIGINS` عند وجوده على `/login` (`403`)، وHTTP `Origin` إلزامي (`403`) + Host-Only Cookies + `X-CSRF-Token` على `/refresh` و`/logout` | **أساسي — مطلوب بالكامل** |
| **Restaurant Dashboard Read** | `5` | `GET /api/v1/branches`, `GET /api/v1/integrations/active`, `GET /api/v1/orders`, `GET /api/v1/orders/{order_id}`, `GET /api/v1/orders/{order_id}/history` | `HTTPBearer` (Bearer Access JWT) | **أساسي — مطلوب بالكامل** |
| **Canonical Catalog Management** | `8` | `GET /api/v1/catalog/items`, `GET /api/v1/catalog/items/{menu_item_id}`, `POST /api/v1/catalog/items`, `PATCH /api/v1/catalog/items/{menu_item_id}`, `GET /api/v1/catalog/stores`, `GET /api/v1/catalog/mappings`, `POST /api/v1/catalog/mappings`, `PATCH /api/v1/catalog/mappings/{mapping_id}` | `HTTPBearer` (Bearer Access JWT) | **أساسي — مطلوب بالكامل** |
| **Partner Webhook Ingestion** | `2` | `POST /api/v1/ingest/{source_code}`, `GET /api/v1/ingest/events/{raw_event_id}` | ترويسات `ORDURA-DEV-AUTH-v1` (غير معرّفة كـ `HTTPBearer`) | **مستبعد نهائياً من المتصفح (`M2M / CLI` فقط)** |

*(توجد إضافةً إلى ذلك `4` مسارات توثيق FastAPI منفصلة خارج مخطط الأعمال: `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, `/redoc`.)*

### 2.2 ملاحظات تدقيقية ملزمة حول لقطة `frontend/openapi/ordura_api_v2.3.0.json`
تُحفظ اللقطة حرفياً كما يُنتجها `backend.app.main:app.openapi()` دون أي تعديل يدوي، وتُراعى الملاحظات التالية عند توليد الأنواع وبناء عميل HTTP:
1. **`info.version` مقابل إصدار العقد:** قيمة `info.version` داخل ملف JSON هي `"0.1.0"` (إصدار تطبيق FastAPI في `backend/app/main.py`)، بينما إصدار العقد التعاقدي هو **`v2.3.0`**.
2. **`Security Schemes`:** يحتوي المخطط على مخطط أمني واحد هو `HTTPBearer` (`type: http`, `scheme: bearer`) مربوط بـ `14` عملية محمية. أما `POST /auth/login` فيخضع لفحص HTTP `Origin` عند إرساله من المتصفح (`403` إن كان خارج `CORS_ORIGINS`)، بينما تخضع `POST /auth/refresh` و`POST /auth/logout` لفحص HTTP `Origin` إلزامي (`403`) + Host-Only Cookies + `X-CSRF-Token` وفق §5.
3. **رموز HTTP في OpenAPI الخام مقابل سلوك التشغيل الفعلي على `/auth/*` و`/health`:**
   - جميع مسارات `/branches`, `/integrations/active`, `/orders*`, `/catalog/*` توثّق رموز الاستجابة الكاملة في OpenAPI (`200/201/401/403/404/409/422`).
   - مسارات `/api/v1/auth/*` في مخرج FastAPI الخام تسرد `200` (و`422` لـ `login`) فقط، بينما يُعيد الخادم فعلياً وفق [`phase2_backend_api_contract.md §3`](../docs/api/phase2_backend_api_contract.md):
     - `POST /api/v1/auth/login`: `200`, `401`, `403` (عند وجود ترويسة `Origin` غير مسموح بها في `CORS_ORIGINS`), `422`, `429` (+ ترويسة `Retry-After`).
     - `POST /api/v1/auth/refresh`: `200`, `401`, `403` (غياب/عدم سماح `Origin` أو فشل `Double-Submit CSRF` أو غياب refresh cookie), `429` (+ ترويسة `Retry-After`).
     - `POST /api/v1/auth/logout`: `200`, `401` (refresh cookie تالف التوقيع/المطالبات أو غير صالح), `403` (غياب/عدم سماح `Origin`، أو فشل `Double-Submit CSRF` عند وجود refresh cookie).
     - `GET /api/v1/auth/me`: `200`, `401`, `403` (حساب غير نشط).
   - مسارا `/health` و`/api/v1/health` يسردان `200` في OpenAPI، ويعيدان فعلياً `503` عند تعثّر قاعدة البيانات.
   - لذلك يجب أن يعالج عميل HTTP جميع هذه الرموز صراحةً حتى لو لم تُدرج ضمن استجابات OpenAPI الخام لمسارات `/auth/*`.
4. **معاملات الاستعلام وحقول `required` في طلبات `PATCH`:**
   - في `GET /api/v1/orders`: المعامل `status` معرَّف كمصفوفة `query` في OpenAPI 3.1؛ يجب تسلسله بتكرار المعامل (`?status=PREPARING&status=READY`) ويُرفض CSV (`?status=A,B`) بـ `422`.
   - في `MenuItemUpdateRequest` و`PartnerMappingUpdateRequest`: يحتوي المخططان على `additionalProperties: false` مع **غياب مفتاح `required` بالكامل** (مما يعني في JSON Schema / OpenAPI 3.1 أن جميع الحقول اختيارية عند التغافل، بينما يرفض الخادم وقت التشغيل الجسم الفارغ `{}` بـ `422`)، مع عدم قبول `null` على الحقول غير القابلة للتفريغ (`internal_sku`, `canonical_name_ar`, `is_active` في الأصناف؛ و`menu_item_id`, `is_active` في الروابط) وقبول `null` صراحةً لتفريغ `canonical_name_en` و`category` فقط.

### 2.3 جدول المخططات والحقول الدقيقة للواجهات المستهلكة في SPA (مطابقة `100%` لـ `OpenAPI 3.1.0`)

| المخطط (`Schema`) | عدد الحقول | القائمة الكاملة والدقيقة للحقول (`additionalProperties`) |
| :--- | :---: | :--- |
| **`LoginRequest`** | `2` | `email` (`email`, مطلوب), `password` (`minLength: 1`, مطلوب) |
| **`TokenResponse`** | `8` | `access_token`, `token_type` (`"bearer"`), `expires_in`, `user_id`, `email`, `full_name`, `role`, `tenant_id` (`uuid \| null`) · (`extra: forbid`) |
| **`LogoutResponse`** | `1` | `status` (`"logged_out"`) · (`extra: forbid`) |
| **`CurrentUserResponse`** | `8` | `id`, `email`, `full_name`, `role`, `tenant_id` (`uuid \| null`), `tenant_name` (`string \| null`), `is_active`, `assigned_branch_ids` (`uuid[]`) |
| **`BranchSummaryDTO`** | `6` | `id`, `code`, `name`, `city`, `district` (`string \| null`), `is_active` · (`extra: forbid`) |
| **`ActiveIntegrationSummaryDTO`** | `5` | `integration_id`, `source_id`, `source_code`, `source_name`, `is_active` · (`extra: forbid`) |
| **`OrderSummaryDTO`** | `17` | `id`, `external_order_id`, `source_id`, `source_code`, `source_name`, `branch_id`, `branch_code`, `branch_name`, `status`, `placed_at`, `status_event_time`, `updated_at`, `currency`, `total_amount` (`^\d{1,11}\.\d{3}$`), `items_count`, `has_quality_warning`, `status_conflict` · (`extra: forbid`) |
| **`OrderDetailDTO`** | `30` | جميع حقول `OrderSummaryDTO` الـ `17` + **`13` حقلاً إضافياً**: `received_at`, `source_status_raw` (`string \| null`), `status_received_at`, `status_origin` (`"SOURCE" \| "STAFF"`), `subtotal_amount` (`string \| null`), `discount_total` (`string \| null`), `delivery_fee` (`string \| null`), `tax_total` (`string \| null`), `source_version` (`int \| null`), `source_updated_at` (`date-time \| null`), `cancelled_at` (`date-time \| null`), `cancel_reason_raw` (`string \| null`), `items` (`OrderItemDTO[]`) · (`extra: forbid`) |
| **`OrderItemDTO`** | `9` | **`id`**, `line_no`, `external_item_id` (`string \| null`), `item_name`, `item_description` (`string \| null`), `unit_price` (`^\d{1,11}\.\d{3}$`), `quantity`, `line_total` (`^\d{1,11}\.\d{3}$`), `options` (`array \| null`) · (`extra: forbid`) |
| **`OrderStatusHistoryEntryDTO`** | `12` | `id`, `status`, `previous_status` (`enum \| null`), `origin` (`"SOURCE" \| "STAFF"`), `source_status_raw` (`string \| null`), `mapping_version` (`int \| null`), `event_time`, `received_at`, `clock_skew_ms` (`int`), `applied` (`bool`), `transition_kind` (`"NORMAL" \| "SKIPPED_STATES" \| null`), `ignored_reason` (`"TIME_ANOMALY" \| "SAME_STATUS" \| "ALREADY_FINAL" \| "CROSS_ORIGIN_FINAL_CONFLICT" \| "BACKWARD_TRANSITION" \| "OUT_OF_ORDER_EVENT" \| null`) · (`extra: forbid`) |
| **`MenuItemDTO`** | `8` | **`id`**, `internal_sku`, `canonical_name_ar`, `canonical_name_en` (`string \| null`), `category` (`string \| null`), `is_active`, `created_at`, `updated_at` · (`extra: forbid`) |
| **`MenuItemCreateRequest`** | `5` | `internal_sku` (`1..64`, مطلوب), `canonical_name_ar` (`1..255`, مطلوب), `canonical_name_en` (`<=255 \| null`), `category` (`<=100 \| null`), `is_active` (`bool`, افتراضي `true`) · (`extra: forbid`) |
| **`MenuItemUpdateRequest`** | `5` | `internal_sku` (`1..64`), `canonical_name_ar` (`1..255`), `canonical_name_en` (`1..255 \| null`), `category` (`1..100 \| null`), `is_active` (`bool`) · (مطلوب حقل واحد على الأقل وقت التشغيل، بلا مفتاح `required` في OpenAPI، `extra: forbid`) |
| **`TrustedStoreDTO`** | `12` | `id`, `integration_id`, `source_id`, `source_code`, `source_name`, `branch_id`, `branch_code`, `branch_name`, `external_store_id`, `is_active`, `branch_is_active`, `integration_is_active` · (`extra: forbid`) |
| **`PartnerMappingDTO`** | `19` | `id`, `integration_id`, `source_id`, `source_code`, `source_name`, `branch_id`, `branch_code`, `branch_name`, `external_store_id`, `match_method` (`"EXTERNAL_ID" \| "NORMALIZED_NAME"`), `external_item_id` (`string \| null`), `normalized_name_key` (`string \| null`), `menu_item_id`, `menu_item_sku`, `menu_item_name_ar`, `menu_item_is_active`, `is_active`, `created_at`, `updated_at` · (`extra: forbid`) |
| **`PartnerMappingCreateRequest`** | `7` | `integration_id` (مطلوب), `external_store_id` (`1..150`, مطلوب), `menu_item_id` (مطلوب), `match_method` (مطلوب), `external_item_id` (`1..128 \| null`), `raw_item_name` (`1..1024 \| null`), `is_active` (`bool`, افتراضي `true`) · (`extra: forbid`) |
| **`PartnerMappingUpdateRequest`** | `2` | `menu_item_id` (`uuid`, غير قابل لـ `null`), `is_active` (`bool`, غير قابل لـ `null`) · (مطلوب حقل واحد على الأقل وقت التشغيل، بلا مفتاح `required` في OpenAPI، `extra: forbid`) |
| **`PaginatedResponse<T>`** | `5` | `items` (`T[]`), `total`, `page`, `page_size`, `total_pages` · (`extra: forbid`) |

### 2.4 قيود ومسارات غير موجودة صراحةً في العقد (يُمنع افتراضها)
- **لا يوجد** أي مسار `DELETE` على `/api/v1/catalog/items` أو `/api/v1/catalog/mappings`.
- **لا يوجد** مسار `GET /api/v1/catalog/unmapped-items` (مؤجّل صراحةً وفق **`OAD-07 A1`**).
- **لا يوجد** حقل `menu_item_id` داخل `OrderItemDTO` (وفق `OAD-05`).
- **لا يوجد** أي مسار كتابة على `/api/v1/orders`, `/api/v1/branches`, أو `/api/v1/integrations`.
- **لا يوجد** معامل `tenant_id` في أي استعلام أو جسم طلب.
- **لا توجد** مسارات للتحليلات (`Analytics`) أو التنبؤ (`Forecasting`) أو تقييمات العملاء (`OD-05`) ضمن عقد `v2.3.0`.

> **تنبيه تمييز صريح بين `OAD-07` و`OD-07`:** وفق [`docs/decisions/open_decisions.md`](../docs/decisions/open_decisions.md)، فإن **`OAD-07`** يخص تأجيل مسار `GET /api/v1/catalog/unmapped-items` (`Alternative A1` — `Deferred`) ضمن تخطيط `Phase 3 Backend Prep`، بينما **`OD-07`** يخص بروتوكول توقيع الـ Webhook الإنتاجي المستقبلي (`HMAC` + `AES-256-GCM` + `integration_credentials` — `Future Work`). القراران منفصلان تماماً ولا يُخلَط بينهما.

---

## 3. الأدوار الرسمية الثلاثة ومصفوفة الصلاحيات (`RBAC`)

### 3.1 الأدوار الرسمية من المصدر الفعلي (`3` أدوار فقط)

وفقاً لقيد `ck_users_role` في `backend/app/models/user.py` وثابت `_KNOWN_USER_ROLES` في `backend/app/api/deps.py`، يقتصر النظام على **ثلاثة أدوار رسمية فقط (`3 Roles`)** ولا يوجد أي دور رابع:

| الدور الرسمي (`role`) | قيد `tenant_id` (`ck_users_tenant_role`) | نطاق الصلاحية |
| :--- | :---: | :--- |
| **`RESTAURANT_ADMIN`** | `NOT NULL` (`UUID`) | قراءة كاملة لفروع وطلبات وتكاملات مطعمه، وقراءة وكتابة (`GET`/`POST`/`PATCH`) لأصناف الكتالوج وروابط الشركاء داخل مطعمه. |
| **`BRANCH_SUPERVISOR`** | `NOT NULL` (`UUID`) | قراءة مقيدة بالفروع المسندة فقط (`assigned_branch_ids`) للفروع والطلبات والمتاجر الموثوقة والروابط، وقراءة فقط لأصناف الكتالوج. محظور من أي كتابة (`POST`/`PATCH` ← `403`). |
| **`PLATFORM_SUPER_ADMIN`** | `NULL` | يملك المصادقة و`GET /api/v1/auth/me` (`tenant_id: null`, `tenant_name: null`) و`POST /auth/logout` فقط؛ **جميع المسارات الـ `13` للوحة المطعم والكتالوج محظورة عليه (`403 Forbidden`)** وبوابته المركزية مصنّفة `Future Work`. |

### 3.2 مصفوفة الصلاحيات التفصيلية

| الشاشة / العملية | `RESTAURANT_ADMIN` | `BRANCH_SUPERVISOR` | `PLATFORM_SUPER_ADMIN` |
| :--- | :---: | :---: | :---: |
| `/login` · `POST /auth/login` · `/refresh` · `/logout` · `GET /auth/me` | مسموح (`tenant_name` معروض) | مسموح (`tenant_name` معروض) | مسموح (`tenant_name = null`) |
| إعادة التوجيه من المسار `/` | ← `/orders` | ← `/orders` | ← `/platform-unavailable` |
| `/orders` (`GET /orders`, `/branches`, `/integrations/active`) | جميع فروع المستأجر (قراءة فقط) | الفروع المسندة فقط (`[]` وحالة فراغ واضحة عند `assigned_branch_ids = []`) | محظور (`403` — يُمنع استدعاؤها) |
| `/orders/:orderId` (`GET /orders/{id}`, `/orders/{id}/history`) | جميع طلبات المستأجر (قراءة فقط) | طلبات الفروع المسندة فقط (`403` لفرع غير مسند، `404` لغير موجود/مستأجر آخر) | محظور (`403` — يُمنع استدعاؤها) |
| `/catalog/items` — عرض وتفاصيل (`GET /catalog/items*`) | مسموح | مسموح (قراءة فقط على نطاق المستأجر) | محظور (`403` — يُمنع استدعاؤها) |
| `/catalog/items` — إنشاء / تعديل / تفعيل-تعطيل (`POST`, `PATCH`) | **مسموح** | **محظور (`403`) — إخفاء أدوات الكتابة** | محظور (`403`) |
| `/catalog/mappings` — عرض المتاجر والروابط (`GET /stores`, `/mappings`) | جميع متاجر وروابط المستأجر (شاملة المعطّلة للمراجعة) | متاجر وروابط الفروع المسندة فقط (`403` لـ `branch_id` غير مسند) | محظور (`403` — يُمنع استدعاؤها) |
| `/catalog/mappings` — إنشاء / إعادة ربط / تفعيل-تعطيل (`POST`, `PATCH`) | **مسموح** (وفق قواعد الأهلية الفعلية و`Option A`) | **محظور (`403`) — إخفاء أدوات الكتابة** | محظور (`403`) |
| `/analytics` و`/forecasting` | شاشة «قريباً» (`Placeholder`) بلا أرقام وهمية | شاشة «قريباً» (`Placeholder`) بلا أرقام وهمية | إعادة توجيه إلى `/platform-unavailable` |

---

## 4. خريطة المسارات والشاشات وسلوك المسار `/`

### 4.1 سلوك المسار الجذري `/` والمسارات غير المعرّفة
- **`/` (المسار الجذري):**
  - غير مصادَق ← إعادة توجيه إلى **`/login`**.
  - `RESTAURANT_ADMIN` أو `BRANCH_SUPERVISOR` ← إعادة توجيه مباشرةً إلى **`/orders`** (المسار الافتراضي التشغيلي؛ **يُمنع إنشاء شاشة Dashboard بأرقام أو مؤشرات KPI غير مدعومة بعقد API `v2.3.0`**).
  - `PLATFORM_SUPER_ADMIN` ← إعادة توجيه مباشرةً إلى **`/platform-unavailable`**.
- **بعد نجاح تسجيل الدخول على `/login`:** يجب أولاً إتمام تسلسل ما بعد تسجيل الدخول المحدد في §5.2 (`POST /api/v1/auth/login` ← حفظ `access_token` في الذاكرة ← استدعاء `GET /api/v1/auth/me` للحصول على `tenant_name` و`assigned_branch_ids` لأن `TokenResponse` لا يتضمنهما)، ثم توجيه `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR` إلى المسار الداخلي المطلوب أصلاً (بعد التحقق من صلاحيته ومنع Open Redirect) أو الافتراضي **`/orders`**؛ وتوجيه `PLATFORM_SUPER_ADMIN` مباشرةً إلى **`/platform-unavailable`**.
- **المسارات غير المعرّفة (`*`):** للمستخدم غير المصادَق ← `/login`؛ وللمستخدم المصادَق ← صفحة `404` عربية مع زر عودة إلى `/orders` (أو `/platform-unavailable`).

### 4.2 مواصفات الشاشات

#### 1) شاشة تسجيل الدخول (`/login`)
- حقلا البريد الإلكتروني وكلمة المرور مع معالجة `401` (رسالة عامة غير كاشفة)، و`429` (قراءة `Retry-After`)، و`403` (Origin غير مسموح به في `CORS_ORIGINS`).
- **في `Mock Mode` فقط:** لوحة اختيار سريع للحسابات التجريبية الأربعة (تُزال وتُخفى تماماً في `Live Mode`).

#### 2) الإطار الرئيسي العربي (`RTL App Shell`)
- `<html lang="ar" dir="rtl">` مع عزل المعرّفات اللاتينية (`SKU`, `external_order_id`, `external_store_id`, `UUID`) عبر `dir="ltr"`.
- القائمة الجانبية (لأدوار المطعم فقط): **الطلبات** (`/orders`)، **أصناف الكتالوج** (`/catalog/items`)، **ربط أصناف الشركاء** (`/catalog/mappings`)، **التحليلات** (`/analytics` — وسم «قريباً»)، **التنبؤ والتوصيات** (`/forecasting` — وسم «قريباً»).
- الشريط العلوي: اسم المطعم (`tenant_name`)، اسم المستخدم، شارة الدور (`مدير مطعم` / `مشرف فرع`)، شارة وضع البيانات عند تشغيل `Mock Mode`، وزر تسجيل الخروج (`POST /api/v1/auth/logout`).

#### 3) شاشة مستكشف الطلبات الموحد (`/orders`)
- تستهلك `GET /api/v1/orders` + `GET /api/v1/branches` + `GET /api/v1/integrations/active`.
- تعرض حقول `OrderSummaryDTO` الـ `17` بجدول مرقّم مع الفلاتر الكاملة: `search` (<=128 على `external_order_id`)، `status` (متكرر `?status=...&status=...` — يمنع CSV)، `branch_id` (يشمل الفروع غير النشطة لبقاء التاريخ مقروءاً)، `source_code` (يُمنع جمعه مع `source_id`)، `placed_from` و`placed_to` (بإزاحة زمنية صريحة مع `placed_from <= placed_to`)، `has_quality_warning`، `status_conflict`، الفرز (`sort_by` في `{placed_at, updated_at, total_amount}` و`sort_order` في `{desc, asc}`)، والترقيم (`page`, `page_size`).
- عرض حالة فراغ واضحة لمشرف الفرع بلا فروع مسندة، ومعالجة `403` لفلتر `branch_id` غير المصرح به مع زر إعادة تعيين الفلاتر.

#### 4) شاشة تفاصيل الطلب والخط الزمني (`/orders/:orderId`)
- تستهلك `GET /api/v1/orders/{order_id}` + `GET /api/v1/orders/{order_id}/history`. **للقراءة فقط بالكامل (لا أزرار تغيير حالة أو تعديل).**
- تعرض:
  1. ملخص الطلب وحالته والطوابع الزمنية وحقول الإلغاء (`cancelled_at`, `cancel_reason_raw`) وشارات الجودة والتعارض.
  2. التفصيل المالي الدقيق بصيغة `NUMERIC(14, 3)` (`subtotal_amount`, `discount_total`, `delivery_fee`, `tax_total`, `total_amount` + `currency`)، مع عرض «غير متاح من المصدر» للقيم `null`.
  3. جدول بنود اللقطة (`OrderItemDTO` بـ `9` حقول: `id`, `line_no`, `external_item_id`, `item_name`, `item_description`, `unit_price`, `quantity`, `line_total`, `options`) مرتباً بـ `line_no ASC` — **بلا `menu_item_id`**.
  4. الخط الزمني التراكمي (`OrderStatusHistoryEntryDTO` بـ `12` حقلاً) مرتباً بـ `(event_time ASC, received_at ASC, id ASC)` مع التمييز البصري بين `applied: true` (`NORMAL` / `SKIPPED_STATES`) و`applied: false` مع توفير ترجمة عربية واضحة لجميع قيم `ignored_reason` الست (`TIME_ANOMALY`, `SAME_STATUS`, `ALREADY_FINAL`, `CROSS_ORIGIN_FINAL_CONFLICT`, `BACKWARD_TRANSITION`, `OUT_OF_ORDER_EVENT`)، وعرض `event_time` و`received_at` و`clock_skew_ms`.
- تمييز `404 Not Found` عن `403 Forbidden` (فرع غير مسند).

#### 5) شاشة أصناف الكتالوج الموحد (`/catalog/items`)
- تستهلك `GET /api/v1/catalog/items`, `GET /api/v1/catalog/items/{menu_item_id}`, `POST /api/v1/catalog/items`, `PATCH /api/v1/catalog/items/{menu_item_id}`.
- تعرض حقول `MenuItemDTO` الـ `8` (`id`, `internal_sku`, `canonical_name_ar`, `canonical_name_en`, `category`, `is_active`, `created_at`, `updated_at`) مع فلاتر `search`, `category`, `is_active` والترقيم.
- الإنشاء والتعديل والتفعيل/التعطيل حصراً لـ `RESTAURANT_ADMIN`:
  - إرسال الحقول المتغيّرة فقط في `PATCH` (يُمنع `{}` ← `422`)، عدم إرسال `null` على `internal_sku`/`canonical_name_ar`/`is_active`، وإرسال `null` صراحةً عند مسح `canonical_name_en` أو `category`.
  - معالجة `409 Conflict` لتكرار `internal_sku`. **لا يوجد زر حذف (`DELETE`).**

#### 6) شاشة روابط أصناف الشركاء (`/catalog/mappings`)
- تستهلك `GET /api/v1/catalog/stores`, `GET /api/v1/catalog/mappings`, `POST /api/v1/catalog/mappings`, `PATCH /api/v1/catalog/mappings/{mapping_id}`, `GET /api/v1/catalog/items`.
- **ربط `TrustedStoreDTO` بـ `PartnerMappingDTO`:** لأن `PartnerMappingDTO` (`19` حقلاً) لا يتضمن حالة نشاط المتجر أو الفرع أو التكامل، تفهرس الواجهة نتيجة `GET /api/v1/catalog/stores` (`12` حقلاً) بمفتاح `(integration_id, external_store_id)` لقراءة `is_active` (المتجر)، و`branch_is_active` (الفرع الأب)، و`integration_is_active` (التكامل).
- **شروط الأهلية كما ينفذها الـ Backend فعلياً (`backend/app/services/partner_mapping_service.py`):**
  1. **إنشاء ربط جديد (`POST /api/v1/catalog/mappings`):** يشترط الخادم فعلياً **`store.is_active === true` AND `store.branch_is_active === true`** (يرجع `409 Conflict` بخلاف ذلك). **لا يشترط الخادم `integration_is_active === true`** لمنع الإنشاء.
  2. **إعادة التفعيل (`PATCH` بـ `is_active: true`) أو تغيير `menu_item_id` فعلياً لقيمة جديدة مختلفة عن القيمة الحالية (سواء منفرداً أو مع `is_active`):** يشترط الخادم فعلياً **`store.is_active === true` AND `store.branch_is_active === true`** (يرجع `409 Conflict` بخلاف ذلك). **لا يشترط الخادم `integration_is_active === true`**.
  3. **التعطيل وحده (`PATCH {"is_active": false}` دون تغيير فعلي في `menu_item_id`) والتحديث غير المغيّر (`no-op` بإعادة إرسال نفس `menu_item_id` الحالي فقط):** مسموحان دائماً بغضّ النظر عن حالة نشاط المتجر أو الفرع الأب أو التكامل.
  4. **دور `integration_is_active` على الواجهة الأمامية:** عندما يكون `store.integration_is_active === false`، تعرض الواجهة **شارة تنبيه معلوماتية واضحة** («التكامل غير نشط حالياً — لن يعالج أحداث Webhooks جديدة حتى تفعيله») **دون منع `POST` أو `PATCH` اصطناعياً** ما دام المتجر والفرع الأب نشطَين.
  5. **فصل `menu_item_is_active` عن `mapping.is_active`:** يُسمح بربط نشط يشير إلى صنف كتالوج معطّل (`menu_item_is_active === false`)؛ تُعرض شارة تنبيه واضحة دون حجب الرابط.
- **قواعد `OAD-01` و`Option A` واحتياط معالجة `409 Conflict`:**
  - عند `EXTERNAL_ID`: إرسال `external_item_id` فقط (حفظ حالة الأحرف والأصفار البادئة والترقيم والمسافات الداخلية) ومنع إرسال `raw_item_name`.
  - عند `NORMALIZED_NAME`: إرسال `raw_item_name` فقط، ومنع إرسال `external_item_id` أو `normalized_name_key` (`extra="forbid"` ← `422`)، مع حظر أي تطبيع عربي تقريبي على الواجهة.
  - في `PATCH`: الحقول المسموحة حصراً `{menu_item_id?, is_active?}` (غير قابلة لـ `null`، ولا جسم فارغ `{}`، وحقول الهوية/النطاق للقراءة فقط).
  - **احتياط التمييز في `409 Conflict`:** يُعيد الخادم استجابة `409 Conflict` مع نص `detail` (دون حقل `reason_code` مهيكل) لكلٍ من **تكرار مفتاح النطاق (`Option A`)** و**عدم نشاط المتجر أو الفرع الأب**. لذا يجب ألا تعتمد الواجهة على مطابقة نصية هشة وحدها؛ بل تتحقق مسبقاً من حالة `TrustedStoreDTO` المحدَّثة (`store.is_active && store.branch_is_active`) لعرض رسالة عدم أهلية المتجر/الفرع بدقة، وعند كونهما نشطَين وتلقي `409` على `POST` تُوجّه المستخدم للبحث عن الرابط القائم (حتى لو كان معطّلاً) وتحديثه أو إعادة تفعيله في المكان عبر `PATCH`، مع إظهار تفاصيل الخطأ الآمنة للمستخدم. **لا يوجد زر حذف (`DELETE`).**

#### 7) شاشات الوظائف المستقبلية المحجوزة (`/analytics` و`/forecasting`)
- شاشات `Coming Soon / Placeholder` نظيفة توضّح أن **التحليلات وذكاء الأعمال** و**التنبؤ بالطلب والتوصيات الترويجية** وظائف مستقبلية مخططة غير مفعّلة ضمن عقد `v2.3.0`.
- **شرط صارم:** صفر أرقام أو رسوم بيانية وهمية، وتأجيل تثبيت `ECharts`.

#### 8) شاشة حارس دور مدير المنصة (`/platform-unavailable`)
- تُعرض لـ `PLATFORM_SUPER_ADMIN` لتوضيح أن بوابة الإدارة المركزية `Future Work`، مع زر تسجيل الخروج ودون استدعاء أي مسار مستأجر (`403`).

---

## 5. العقد الأمني للجلسات، `Session Bootstrap`، وضوابط `Single-Flight Refresh`

### 5.1 تخزين التوكن، الكوكيز، والتمييز الدقيق بين `Host` وHTTP `Origin`
1. **تخزين `access_token` في الذاكرة فقط:** يُحظر تماماً حفظ `access_token` في `localStorage` أو `sessionStorage` أو Cookies. ولا يظهر `refresh_token` أو `csrf_token` في أجسام JSON.
2. **الكوكيز وترويسة `X-CSRF-Token`:**
   - إرسال `credentials: "include"` مع جميع طلبات `/api/v1/*`.
   - قراءة قيمة كوكي `ordura_csrf_token` (`Path=/`, `HttpOnly=False`) من `document.cookie` وإرسالها في ترويسة `X-CSRF-Token` مع `POST /api/v1/auth/refresh` ومع `POST /api/v1/auth/logout` (عند وجود الكوكي).
   - `POST /api/v1/auth/refresh` يُرسل **بلا JSON body**.
3. **التحقق الموحّد من HTTP `Origin` عبر جميع مسارات المصادقة (`CORS_ORIGINS`):**
   - يتحقق الخادم في [`backend/app/core/rate_limit.py`](../backend/app/core/rate_limit.py) (`validate_request_origin`) من **ترويسة HTTP `Origin`** مقابل القائمة البيضاء الصريحة `CORS_ORIGINS` (`http://localhost:5173, http://127.0.0.1:5173` افتراضياً في التطوير المحلي):
     - **`POST /api/v1/auth/login`:** عند إرسال المتصفح لترويسة HTTP `Origin`، يجب أن تطابق `CORS_ORIGINS` وإلا يُعيد الخادم **`403 Forbidden`**.
     - **`POST /api/v1/auth/refresh` و`POST /api/v1/auth/logout`:** ترويسة HTTP `Origin` **إلزامية** ويجب أن تطابق `CORS_ORIGINS`، وإلا يُعيد الخادم **`403 Forbidden`**.
4. **إعداد `Vite Dev Proxy` والتمييز الدقيق بين ترويسة `Host` وترويسة HTTP `Origin`:**
   - يُضبط `vite.config.ts` على المنفذ `5173` مع Proxy لمسارات `/api` و`/health` نحو `http://127.0.0.1:8000` لضمان بقاء `ordura_refresh_token` و`ordura_csrf_token` ضمن نفس الأصل (`http://localhost:5173` أو `http://127.0.0.1:5173`) ومقروءةً لـ `document.cookie`.
   - **الفرق الدقيق بين `Host` وHTTP `Origin`:**
     - **ترويسة `Host`:** خيار `changeOrigin: true` في وكيل Vite (`http-proxy`) يعيد كتابة ترويسة **`Host`** فقط لتطابق عنوان الخادم الهدف (`127.0.0.1:8000`)؛ **ولا يُفترَض أن `changeOrigin: true` يعيد كتابة ترويسة HTTP `Origin`** في طلبات HTTP القياسية.
     - **ترويسة HTTP `Origin`:** يرسل المتصفح تلقائياً ترويسة `Origin` بأصل الصفحة المفتوحة (`http://localhost:5173` أو `http://127.0.0.1:5173`) مع طلبات `POST`، وهي الترويسة التي يفحصها Backend ORDURA مقابل `CORS_ORIGINS`. يجب ضمان عدم حذف أو استبدال HTTP `Origin` بأصل غير مدرج في `CORS_ORIGINS`، ومطابقة عنوان المتصفح الفعلي في التطوير مع `CORS_ORIGINS`.
     - **حظر استخدام `rewriteWsOrigin` كحل تلقائي:** خيار `rewriteWsOrigin` مخصّص لترقيات WebSocket فقط، ولا يُستخدم كحل تلقائي لطلبات HTTP `REST / Auth`.

### 5.2 تسلسل ما بعد تسجيل الدخول، `Session Bootstrap`، واحتياط `Logout`

#### أ. تسلسل ما بعد نجاح `POST /api/v1/auth/login`
لأن استجابة `TokenResponse` لا تتضمن جميع بيانات المستخدم اللازمة للواجهة (وعلى رأسها `tenant_name` و`assigned_branch_ids` الموجودان في `CurrentUserResponse`)، يجب اتباع التسلسل التالي حرفياً بعد نجاح تسجيل الدخول:
1. استلام `access_token` من `TokenResponse` وحفظه **في الذاكرة فقط** (`in-memory`).
2. استدعاء **`GET /api/v1/auth/me`** فوراً بترويسة `Authorization: Bearer <access_token>`.
3. الحصول على الملف الكامل (`CurrentUserResponse`) بما يشمل `tenant_name` و`assigned_branch_ids` و`role` الموثّق من قاعدة البيانات.
4. إكمال تحميل واجهة المطعم وتوجيه المستخدم وفق دوره (`RESTAURANT_ADMIN` أو `BRANCH_SUPERVISOR` ← المسار المطلوب أصلاً أو `/orders`؛ و`PLATFORM_SUPER_ADMIN` ← `/platform-unavailable`).

#### ب. تسلسل استعادة الجلسة عند إعادة تحميل الصفحة (`Session Bootstrap`)
عند إقلاع التطبيق أو إعادة تحميل الصفحة (`Page Reload`):
1. يكون `access_token` مفقوداً من الذاكرة (`null`).
2. تقرأ الواجهة كوكي **`ordura_csrf_token`** من `document.cookie`.
3. **عند غياب `ordura_csrf_token`:** يُعامَل المستخدم فوراً كـ **غير مصادَق عليه (`Unauthenticated`)** دون إرسال `POST /api/v1/auth/refresh` ودون استدعاء `GET /api/v1/auth/me` (تفادياً لطلبات Bootstrap غير ضرورية).
4. **عند وجود `ordura_csrf_token`:**
   - يُرسل **`POST /api/v1/auth/refresh`** **مرة واحدة فقط** (عبر قفل `Single-Flight Refresh`) مع `credentials: "include"` وترويسة `X-CSRF-Token: <ordura_csrf_token>` وبلا JSON body.
   - عند نجاح التجديد (`200 OK`): يُحفظ `access_token` في الذاكرة أولاً، ثم يُستدعى **`GET /api/v1/auth/me`** لجلب الملف الشخصي و`tenant_name` و`assigned_branch_ids`.
   - **قاعدة ترتيب إلزامية:** **يُمنع استدعاء `GET /api/v1/auth/me` (أو أي مسار محمي آخر) قبل اكتمال استعادة الجلسة وحفظ `access_token` في الذاكرة.**
   - عند فشل التجديد (`401`/`403`/`429`/خطأ شبكة): يُصفَّر `access_token`، ويُنفَّذ `queryClient.clear()`، ويُعامَل المستخدم كغير مصادَق عليه (توجيه إلى `/login`) دون إعادة محاولة تلقائية.

#### ج. احتياط تصفير الجلسة عند `POST /api/v1/auth/logout`
- قد يُعيد `POST /api/v1/auth/logout` رمز `401 Unauthorized` (عند تلف توقيع أو مطالبات refresh cookie) أو `403 Forbidden` (عند فشل `Origin` أو `CSRF`) أو خطأ شبكة، إضافةً إلى استجابته القياسية `200 OK`.
- **قاعدة أمان محلية إلزامية (`finally`):** يجب تنفيذ تصفير `access_token = null`، ومسح الكاش عبر `queryClient.clear()`، وإعادة تعيين حالة المصادقة والتوجيه إلى `/login` داخل كتلة **`finally`** في إجراء تسجيل الخروج دائماً — بحيث لا يبقى المستخدم عالقاً في جلسة محلية معلّقة مهما كانت استجابة الخادم، مع عدم إطلاق أي محاولة `refresh` تلقائية على `/logout`.

### 5.3 ضوابط `Single-Flight Refresh` (حمايةً من `TOKEN_REUSE_DETECTED` والحلقات اللانهائية)
1. **شرط التفعيل:** يُطلق التجديد التلقائي **حصراً** عند تلقي **`401 Unauthorized`** نتيجة انتهاء صلاحية `access_token` على طلبات API المحمية (`GET /auth/me`, `/branches`, `/integrations/active`, `/orders*`, `/catalog/*`)، إضافةً إلى مسار `Session Bootstrap` المحدّد في §5.2.
2. **المسارات المستثناة قاطعاً من التجديد التلقائي:** يُحظر استدعاء `POST /api/v1/auth/refresh` تلقائياً عند فشل أي من:
   - `POST /api/v1/auth/login` (`401` يعني خطأ بيانات دخول لا انتهاء صلاحية توكن).
   - `POST /api/v1/auth/refresh` (منعاً للتكرار اللانهائي وإبطال عائلة الجلسة).
   - `POST /api/v1/auth/logout` (يُنهي الحالة المحلية مباشرةً داخل `finally`).
3. **قفل التزامن الأحادي (`Single-Flight Mutex`):** الاحتفاظ بوعد مشترك واحد (`inFlightRefreshPromise`) بحيث إذا تلقت عدة طلبات متزامنة `401` في اللحظة نفسها، يُرسل طلب `POST /api/v1/auth/refresh` **واحد فقط**، وتنتظر بقية الطلبات نتيجته ثم يُحرَّر القفل في `finally`.
4. **منع التكرار اللانهائي (`Max 1 Retry per Request`):**
   - يُوسَم الطلب المُعاد إرساله بعد تجديد ناجح بعلم داخلي (`_retriedAfterRefresh = true`)؛ إذا عاد الطلب نفسه بـ `401` مرة ثانية بعد التجديد، **يُمنع إعادة تجديده مجدداً**.
   - إذا فشل `POST /api/v1/auth/refresh` نفسه أو عاد الطلب المُعاد بـ `401`، تُنهى الجلسة المحلية فوراً (`access_token = null`، واستدعاء `queryClient.clear()`، وإعادة التوجيه إلى `/login`) دون أي محاولة تلقائية إضافية.
5. **تصفير الذاكرة المؤقتة:** استدعاء `queryClient.clear()` إلزامياً عند `logout`، أو فشل الجلسة، أو تبديل الحساب في `Mock Mode`.

---

## 6. استراتيجية `Mock Mode` أولاً مقابل حدود `Frontend Live Mode`

### 6.1 متغيرات البيئة (داخل `frontend/.env.example`) وقواعد `frontend/.gitignore`
- `VITE_DATA_MODE=mock` *(القيمة الافتراضية المعتمدة؛ القيم المسموحة حصراً: `mock` | `live` مع فشل مغلق لأي قيمة أخرى)*
- `VITE_API_BASE_URL=` *(فارغ افتراضياً لاستخدام Vite Dev Proxy)*
- **قواعد `frontend/.gitignore` المعتمدة في `Slice F0`:** تتجاهل مخرجات البناء وملفات البيئة المحلية والأسرار (`.env`, `.env.*` مثل `.env.local`) مع **استثناء `!.env.example` صراحةً** حتى يظل قالب `frontend/.env.example` قابلاً للتتبع في Git:

```gitignore
node_modules/
dist/
.vite/
coverage/
*.tsbuildinfo
.env
.env.*
!.env.example
```

### 6.2 الحسابات التجريبية في `Mock Mode` (مطابقة `1:1` لـ `scripts/seed_dev_database.py`)
تُفصل بوضوح **الأدوار الرسمية الثلاثة (`3 Roles`)** عن **الحسابات التجريبية الأربعة (`4 Accounts`)** المبذورة فعلياً في [`scripts/seed_dev_database.py`](../scripts/seed_dev_database.py):

| # | الحساب التجريبي (`@ordura.example`) | الدور الرسمي (من الأدوار الـ `3` فقط) | المستأجر (`tenant_name`) | نطاق الفروع والغرض الاختباري |
| :---: | :--- | :--- | :--- | :--- |
| **1** | `dev.admin@ordura.example` | `RESTAURANT_ADMIN` | `Synthetic Restaurant Alpha` | جميع فروع `Alpha` (`ALP-RYD-01` نشط و`ALP-RYD-02`، مع تضمين حالة متجر/فرع غير نشط وحالة تكامل غير نشط لاختبار قواعد الأهلية الفعلية و`Option A`). |
| **2** | `dev.supervisor@ordura.example` | `BRANCH_SUPERVISOR` | `Synthetic Restaurant Alpha` | فرع واحد مسند (`ALP-RYD-01`) لاختبار تقييد الفروع ورفض كتابة الكتالوج (`403`) وعزل الطلبات (`403`/`404`). |
| **3** | `dev.beta.admin@ordura.example` | `RESTAURANT_ADMIN` | `Synthetic Restaurant Beta` | مستأجر ثانٍ (`BET-JED-01`) بنفس دور `RESTAURANT_ADMIN` لاختبار العزل بين المستأجرين و`queryClient.clear()`. |
| **4** | `dev.superadmin@ordura.example` | `PLATFORM_SUPER_ADMIN` | `null` | اختبار شاشة `/platform-unavailable` وعدم إطلاق أي طلب لـ `/orders*` أو `/catalog/*`. |

- **حالة الاختبار الحدية (مشرف بلا فروع مسندة `assigned_branch_ids: []`):** تُغطّى داخل اختبارات `Vitest` كـ **تجاوز بيانات اختباري (`Mock Fixture Override`)** لنفس دور `BRANCH_SUPERVISOR` (دون إضافة حساب خامس غير موجود في `seed_dev_database.py`).
- **ضوابط `T53`:** استخدام `mock_partner_a` و`mock_partner_b` ونطاق `@ordura.example` حصراً، ومنع أي أسماء شركات توصيل حقيقية أو بريد حقيقي.
- **شمولية سيناريوهات `Mock Mode`:** جميع الحالات السبع للطلبات، طلب ملغى، `has_quality_warning` و`status_conflict`، تاريخ حالات يحوي `SKIPPED_STATES` و`applied: false` (`BACKWARD_TRANSITION`)، مبالغ `NUMERIC(14, 3)` (`"95.500"`), تكرار SKU (`409`)، ربط `EXTERNAL_ID` (بأصفار بادئة) و`NORMALIZED_NAME` (بأسماء عربية متمايزة)، ربط معطّل لاختبار `409` (`Option A`)، ربط نشط لصنف معطّل (`menu_item_is_active: false`)، ومتجر/فرع غير نشط مقابل تكامل غير نشط.

### 6.3 قاعدة التصريح الصارمة حول `Frontend Live Mode`
- **بوابة `Backend Prep Live PostgreSQL Gate` مكتملة ومغلقة (`CLOSED — PASS`):** أُثبتت اختبارات PostgreSQL الحية الـ `13` (`B1` عبر `AUTH02`/`AUTH03` + `23/23` انحدار إلزامي، مع استعادة `B2` النظيفة) قبل دمج **PR #8**، وأصبحت حزمتها ودليلها في `main` (`PR #8` و`PR #9`).
- **لكن `Frontend Live Mode` (`VITE_DATA_MODE=live`) لا يزال غير متحقق منه (`Not Verified`):** يُكتب كود `Live Mode` على نفس واجهة `OrduraApiClient` والأنواع المولّدة من OpenAPI `v2.3.0`، لكنه يبقى مصنّفاً صراحةً **`Not Verified`** حتى تنفيذ **اختبار تكامل حي مستقل ومصرّح به بين الواجهة الأمامية والخادم الخلفي** (على قاعدة التطوير `ordura_dev @ 127.0.0.1:5432` وفق [`docs/development/ordura_dev_bootstrap_and_seed.md`](../docs/development/ordura_dev_bootstrap_and_seed.md)، وليس قاعدة الاختبار المعزولة `ordura_test:15432`).
- النص الإلزامي في أي تقرير أو وصف PR لتنفيذ الواجهة:
  > **Verification Scope:** Verified strictly in **Mock Mode** (`VITE_DATA_MODE=mock`). While the Phase 3 Backend Prep Live PostgreSQL verification gate (`B0-Template -> B2`) is **CLOSED — PASS**, **Frontend Live Mode** (`VITE_DATA_MODE=live`) remains **NOT verified** pending a separately authorized Frontend–Backend live integration test against the local development stack.

---

## 7. الحزمة التقنية، متطلبات `Node.js`/`npm`، معيار التسمية، وتقسيم الشرائح

### 7.1 الحزمة التقنية ومتطلبات `Node.js` و`npm`
- **الحزمة التقنية المعتمدة:** `React + TypeScript (strict) + Vite` · `Tailwind CSS + shadcn/ui` · `TanStack Query` · `React Router` · `openapi-typescript` (+ `openapi-fetch` أو عميل `fetch` مبني على الأنواع المولدة) · `Vitest + React Testing Library` · **مع تأجيل `ECharts`**.
- **متطلبات `Node.js` و`npm` وتسجيل الإصدار الفعلي:**
  - يذكر [`AGENTS.md`](../AGENTS.md) (`§3`) مواصفة بيئة تاريخية (`Node.js 24.18.0`)، لكن يجب عدم افتراض تطابق رقم الإصدار الفرعي تلقائياً؛ بل يجب على المطور فحص وتسجيل إصداري `Node.js` و`npm` الفعليين في بيئة التشغيل قبل تنفيذ `npm install` وإرفاقهما في تقرير التحقق:
  ```powershell
  node -v
  npm -v
  ```
  - يُشترط استخدام إصدار `Node.js` متوافق مع `Vite` و`Vitest` و`openapi-typescript` (سلسلة LTS حديثة أو `Node.js 24.x` وفق جهاز التطوير) مع الالتزام بتثبيت الاعتماديات داخل `frontend/` فقط عبر `package-lock.json`.

### 7.2 معيار التسمية الإلزامي واستثناءات أدوات البناء القياسية
- **إلزامي لجميع ملفات التطبيق ومكوناته واختباراته وأصوله (`frontend/src/**`):**
  - `lowercase_snake_case` لجميع ملفات `.ts`, `.tsx`, `.css` والأصول وملفات الاختبار (`*.test.ts`, `*.test.tsx`) بما فيها مكوّنات `frontend/src/components/ui/**` (مثل `order_list_table.tsx`, `status_badge.tsx`, `use_orders_query.ts`, `single_flight_refresh.test.ts`).
  - `PascalCase` لأسماء مكونات React داخل الكود (مثل `export function OrderListTable()` داخل `order_list_table.tsx`).
- **استثناءات ملفات أدوات البناء والإعداد القياسية فقط:**
  - إدارة الحزم: `package.json`, `package-lock.json`
  - إعداد TypeScript وVite وVitest: `tsconfig.json`, `tsconfig.app.json`, `tsconfig.node.json`, `vite.config.ts`, `vitest.config.ts`, `vite-env.d.ts`
  - إعداد واجهة المستخدم والأدوات: `components.json` (`shadcn/ui`), `tailwind.config.ts` / `tailwind.config.js`, `postcss.config.js` / `postcss.config.cjs`, `eslint.config.js` / `eslint.config.mjs`
  - ملفات جذر `frontend/` القياسية: `index.html`, `.gitignore`, `.env.example`, `README.md`

### 7.3 الشرائح التنفيذية التدريجية للمطور (`Slice F0..F5`)
1. **Slice F0:** تهيئة Vite/React/TS/Tailwind + `frontend/.gitignore` + توليد أنواع TypeScript من `frontend/openapi/ordura_api_v2.3.0.json` + بناء `http_client` (مع `Session Bootstrap`, `Single-Flight Refresh`, `credentials: "include"`, `X-CSRF-Token`, واحتياط `finally` في `logout`) + طبقة `Mock Mode`.
2. **Slice F1:** `/login`، سلوك `/`، الإطار العربي `RTL`، حارس الأدوار الـ 3، `/platform-unavailable`، و`logout` + `queryClient.clear()`.
3. **Slice F2:** `/orders` و`/orders/:orderId` (للقراءة فقط، فلاتر كاملة، بنود الـ 9 حقول، والخط الزمني بـ 12 حقلاً).
4. **Slice F3:** `/catalog/items` (حقول `MenuItemDTO` الـ 8، CRUD لمدير المطعم، قراءة فقط للمشرف، بلا `DELETE`).
5. **Slice F4:** `/catalog/mappings` + `/catalog/stores` (شروط الأهلية الفعلية، شارة `integration_is_active` المعلوماتية، `Option A`، احتياط `409 Conflict`، و`OAD-01`) + تبويبَي `/analytics` و`/forecasting` كـ Placeholders بلا أرقام وهمية.
6. **Slice F5:** اختبارات `Vitest + RTL` على `Mock Mode`، وفحص `tsc --noEmit` و`npm run build` و`git diff --check = 0`، والتحقق من حصر جميع التغييرات داخل `frontend/**`.

---

## 8. بروتوكول استلام الحزمة وإعداد Clone المستقل (`origin/main` → `feat/frontend-foundation`)

> **تنبيه حرج:**
> - **المرجع الرسمي للتفرّع (بعد دمج PR حزمة `v1.1` في `main`):** أحدث **`origin/main`** (المبني على `main @ 8066ca7082ac76cad6786e42a5d8c94ae658f836` بعد دمج PR #6–#9 وPR حزمة `v1.1`).
> - **العمل من Clone مستقل ونظيف:** ابدأ دائماً من Clone جديد ونظيف، وتفرّع إلى **`feat/frontend-foundation`** مباشرةً من `origin/main` دون العمل على `main` مباشرةً.
> - **فرع الأرشيف القديم (`v1.0`):** فرع `docs/frontend-foundation-handoff` مرجع أرشيفي تاريخي قديم (سابق لدمج PR #6–#9)؛ **لا تتفرّع منه ولا تعدّله**.

```powershell
# 1. استنساخ المستودع في مجلد مستقل نظيف
git clone https://github.com/Abdulrahman-Alsaqqaf/Ordura.git ordura-frontend-work
cd ordura-frontend-work

# 2. جلب أحدث origin/main والتحقق من المرجع
git fetch origin main
git rev-parse --verify origin/main

# 3. إنشاء فرع تنفيذ الواجهة مباشرةً من أحدث origin/main (دون العمل على main)
git checkout -b feat/frontend-foundation origin/main

# 4. التحقق من إصداري Node.js وnpm في بيئة التشغيل وتسجيلهما
node -v
npm -v

# 5. التأكد من وجود ملفات التسليم الثلاثة قبل بدء Slice F0:
#    frontend/README.md
#    frontend/teammate_handoff_v1.1.md
#    frontend/openapi/ordura_api_v2.3.0.json
```

**سياسة الـ Pull Request والدمج:** يُرفع Pull Request الخاص بالتنفيذ من **`feat/frontend-foundation`** نحو **`main`** بعد استيفاء معايير القبول والمراجعة المعمارية؛ ولا يُنفّذ أي `Merge` دون اعتماد صريح.

---

## 9. معايير القبول قبل طلب المراجعة (`Definition of Done — Mock Mode`)

- [ ] جميع التغييرات محصورة `100%` داخل `frontend/**` (`git diff --name-only origin/main...HEAD` لا يحوي أي مسار خارج `frontend/`).
- [ ] العمل نُفِّذ على فرع `feat/frontend-foundation` المتفرّع مباشرةً من أحدث `origin/main` دون تعديل `main` مباشرةً أو لمس `docs/frontend-foundation-handoff`.
- [ ] نجاح `git diff --check` (`exit code = 0`) بصفر مسافات لاحقة (`trailing whitespace`) وصفر أخطاء تنسيق.
- [ ] بقاء [`frontend/openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json) دون أي تعديل يدوي.
- [ ] وجود `frontend/.gitignore` يغطي `node_modules/`, `dist/`, `.vite/`, `coverage/`, `*.tsbuildinfo`, `.env`, `.env.*` مع استثناء `!.env.example` صراحةً (إثبات أن `frontend/.env.example` ليس ضمن الملفات المتجاهَلة وقابل للتتبع في Git، بينما تظل `.env` و`.env.local` وملفات الأسرار المحلية متجاهَلة).
- [ ] خلو جميع ملفات `*.md` داخل `frontend/**` من مصطلح البرمجيات كخدمة التجاري المحظور (لضمان اجتياز `test_slice4_d`)، والالتزام بالتوصيف الرسمي **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**.
- [ ] التزام تام بـ `lowercase_snake_case` لملفات التطبيق ومكوناته واختباراته و`PascalCase` لمكونات React (مع احترام استثناءات أدوات البناء القياسية في §7.2).
- [ ] تسجيل إصداري `node -v` و`npm -v` الفعليين، وتوليد أنواع TypeScript من `frontend/openapi/ordura_api_v2.3.0.json`، ونجاح `tsc --noEmit` و`npm run build` بصفر أخطاء.
- [ ] اجتياز اختبارات `Vitest + React Testing Library` في `Mock Mode`، شاملةً:
  - الأدوار الرسمية الثلاثة (الحسابات الأربعة + حالة `Vitest Override` لمشرف بلا فروع).
  - سلوك `/` (`/` ← `/orders` لأدوار المطعم، `/platform-unavailable` لمدير المنصة، `/login` لغير المصادَق).
  - تسلسل ما بعد `POST /api/v1/auth/login` (حفظ `access_token` في الذاكرة ← استدعاء `GET /api/v1/auth/me` لجلب `tenant_name` و`assigned_branch_ids` ← التوجيه وفق الدور)، وتسلسل `Session Bootstrap` (غياب `ordura_csrf_token` ← عدم إرسال `/refresh` أو `/me`؛ وجودها ← `/refresh` مرة واحدة ثم حفظ التوكن ثم `/me` دون استدعاء `/me` قبلها)، وتصفير الجلسة المحلية في `finally` عند `logout` حتى مع `401`/`403`.
  - ضوابط `Single-Flight Refresh` (تزامن `401` بطلب refresh واحد، استثناء `/login` و`/refresh` و`/logout`، وحد `Max 1 Retry` ومنع الحلقة اللانهائية).
  - فلاتر `/orders` (تكرار `status`، تواريخ بـ timezone، منع جمع `source_code` مع `source_id`) وعرض مبالغ `NUMERIC(14, 3)`.
  - قواعد الأهلية الفعلية للروابط (`store.is_active && branch_is_active` فقط كقيد منع، شارة `integration_is_active` معلوماتية، سماح التعطيل وحده، معالجة `409 Conflict` بتمييز `Option A` عن عدم نشاط المتجر/الفرع عبر `TrustedStoreDTO` و`detail`، غياب `DELETE` وتغيير حالة الطلب).
- [ ] صفر استدعاءات لـ `/api/v1/ingest/*` أو `/api/v1/catalog/unmapped-items`، وصفر أرقام/رسوم وهمية في `/analytics` و`/forecasting`.
- [ ] التصريح الصريح في وصف الـ PR (وفق قالب §6.3) بأن التحقق تم على **`Mock Mode` فقط** وأن **`Frontend Live Mode` غير متحقق منه بعد** رغم إغلاق بوابة `Backend Prep Live PostgreSQL Gate`.
