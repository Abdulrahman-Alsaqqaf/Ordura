# ORDURA — خارطة التطوير المتكاملة وخطة التنفيذ الموحّدة (`v1.1`)

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لإدارة الكتالوج والعروض مركزيًا ومزامنتها مع قنوات التوصيل وتكامل بيانات الطلبات والتحليلات التشغيلية للمطاعم متعددة تطبيقات التوصيل (السوق اليمني أولاً: `RTL`، `ar-YE-u-nu-latn`، `Asia/Aden`، `YER`).
> **الغرض من الوثيقة:** مرجع تنفيذي واحد وموحّد للانتقال من مرحلة التأسيس إلى تشغيل المسارات المتوازية السبعة — وفي قلبها المسار الجوهري **`Centralized Catalog, Promotions & Partner Synchronization`**، إلى جانب الهوية الأصلية، تطبيقي `Partner A` و`Partner B` وتكاملهما ثنائي الاتجاه، مسارات التحليل والذكاء الاصطناعي، التوسع وتحمّل الطلبات، الأمان، والنشر المجاني بميزانية `$0` — دون إعادة بناء الأساس أو تعديل الأصول المجمّدة بصمت.
> **سجل التحديث:** `v1.1` — إدماج المسار الأساسي **Centralized Catalog, Promotions & Partner Synchronization** ضمن البنية وخطة التنفيذ المتوازية والدفعة التنفيذية القادمة مع تحديد واضح لحدود الملكية وقرارات الاعتماد المطلوبة.
> **مرجع الحالة المدمجة في `main`:** تظل [`docs/project/PROJECT_STATUS.md`](../project/PROJECT_STATUS.md) المصدر الوحيد للحالة التشغيلية المدمجة في `main` (`Merged-Only SSOT` وفق [`AGENTS.md §11`](../../AGENTS.md)).
> **تنويه تكامل الشركاء:** `Partner A` و`Partner B` هما قناتان تجريبيتان/محاكيتان (`Simulated Delivery Partner Channels`) لبرهنة وتجربة التكامل ثنائي الاتجاه، ولا يدّعي المشروع وجود تكامل رسمي أو اتفاق مع أي شركة توصيل حقيقية قبل توفر API رسمي وتفعيل بروتوكول الإنتاج `OD-07`.

> [!IMPORTANT]
> **ملاحظة إيضاح حوكمية (`Governance Clarification — Requirements Baseline v1.1.1 / 2026-12-26`):**
> يُحفظ المحتوى الأصلي لهذه الوثيقة أدناه كما دُمج في **PR #14** بوصفه سجلاً تخطيطياً تاريخياً دون حذف أو إعادة كتابة؛ وتُحكم المتطلبات المعتمدة وحالات القرارات الراهنة بمرجع المتطلبات المحدّث [`docs/planning/ordura_requirements_baseline_v1_1.md`](./ordura_requirements_baseline_v1_1.md) (**`v1.1.1`**) ووثيقة الحالة [`docs/project/PROJECT_STATUS.md`](../project/PROJECT_STATUS.md) وفق الإيضاحات الإلزامية التالية:
> 1. **`CONF-01` (`Resolved — Separate Partner Repository`):** يُستضاف تطبيقا محاكاة `Partner A` و`Partner B` القائمان خارج مستودع ORDURA في **مستودع شركاء خارجي مستقل** (وليس داخل مجلد `partner_apps/` في مستودع ORDURA).
> 2. **`CONF-04` (`Resolved with Scope Clarification`):** يُستخدم `external_store_id` لتوجيه تحديثات الكتالوج/السعر/العروض/التوفر للمتجر المقابل لدى الشريك فقط، بينما يظل نموذج التسعير الداخلي في ORDURA محصوراً في `Base Price + Partner Override` مع بقاء `Branch-Specific Pricing` مؤجلاً خارج النطاق الحالي.
> 3. **`CONF-06B` (`Resolved — Step 4`) مقابل `CONF-06A` (`Unresolved`):** اعتُمدت الطباعة عند الطلب والتصدير بصيغة PDF من المتصفح ضمن `Step 4` بصورة مستقلة عن معمارية التحليلات، بينما تبقى آلية عزل قراءات التحليلات `OLTP vs OLAP` (`CONF-06A`) قراراً معمارياً غير محسوم.
> 4. **`GAP-01` و`GAP-02`:** دُمج تطبيق الواجهة الأمامية في `main` (`PR #14`, `PR #16`, `PR #17` — `203` اختبارات `Vitest`) وأُغلق `Step 1` بالحالة `CLOSED WITH DOCUMENTED EXCEPTION`، كما توجد توكنات التصميم المنفّذة حالياً في الكود (`currently implemented design tokens`: `#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316`) داخل `frontend/src/styles/tokens.css` (موثّقة كحالة الكود الحالية وليست هوية نهائية غير قابلة للتغيير).
> 5. **القرارات التي لا تزال غير محسومة (`Unresolved`):** تبقى مقترحات `DEC-01` (`CONF-02 / CONF-03` — آلة حالات دورة الطلب وإدارة الحالة الصادرة) و`DEC-05` (`CONF-05` — دور `CASHIER` المستقل و`Toggle Permissions`) و`SEQ-02` و`CONF-07 / DEC-GATE-08` غير محسومة بانتظار حوكمة `Step 3` و`Step 4`؛ وأي قرار معماري جديد يرد ترقيمه تاريخياً في هذه الوثيقة لم يُعيَّن رقمه رسمياً بعد، بل سيصدر كقرار معماري تسلسلي جديد يُرقَّم بعد التحقق من مجلد `docs/decisions/` عند إعداد طلب الدمج دون المساس بالأصول المجمدة الـ `21`.

---

## 1. لقطة الحالة التاريخية وقت إعداد الخارطة (`Historical State Snapshot — Pre-PR #14`)

### 1.1 التمييز الإلزامي بين `main` والعمل المحلي الجاري

> **تنويه لقطة تاريخية (`Historical Snapshot Notice — Governed by PROJECT_STATUS.md & Baseline v1.1.1`):**
> يعكس الجدول أدناه **لقطة تاريخية زمنية** لحالة المستودع وقت إعداد هذه الخارطة قبل دمج `PR #14` (ولذلك يظهر فيه وصف قديم يشير إلى أن الواجهة الأمامية `Not yet merged into main` ويقترح وضع تطبيقات الشركاء داخل `partner_apps/`). **الحالة التشغيلية والحدود المعتمدة حالياً تحكمها حصراً وثيقة [`docs/project/PROJECT_STATUS.md`](../project/PROJECT_STATUS.md) ومرجع المتطلبات [`docs/planning/ordura_requirements_baseline_v1_1.md`](./ordura_requirements_baseline_v1_1.md) (`v1.1.1`)**: حيث دُمج تطبيق الواجهة الأمامية `React 19 RTL SPA` وسير عمل `Frontend CI` فعلياً في `main` (`PR #14`, `PR #16`, `PR #17` — `203` اختبارات `Vitest`) وأُغلق `Step 1` بالحالة `CLOSED WITH DOCUMENTED EXCEPTION`، كما حُسم استضافة تطبيقي محاكاة `Partner A` و`Partner B` القائمين **خارج مستودع ORDURA** في مستودع شركاء خارجي مستقل (`CONF-01: Resolved — Separate Partner Repository`) مع حظر إنشاء مجلد `partner_apps/` داخل مستودع ORDURA.

| الطبقة / المسار | الحالة المدمجة في `main` | الحالة المحلية الفعلية (الفرع `feat/frontend-foundation`) | حالة التحقق الفعلي |
| :--- | :--- | :--- | :--- |
| **Backend Core & Canonical Catalog (`Python 3.13 / FastAPI`)** | مكتمل ومُدمج حتى `Phase 3 Backend Prep` (`21` عملية OpenAPI `3.1.0`: `2` صحة + `19` أعمال وظيفية + `4` مسارات توثيق FastAPI)؛ يشمل CRUD للكتالوج الأساسي (`menu_items`) وإدارة `partner_menu_item_mappings` و`GET /catalog/stores` | مطابقة لـ `main` (لا تعديلات غير مدمجة في `backend/`) | `Offline`: `200` دالة أساسية (`252` حالة `pytest`) + `Offline CI` · `Live PG 18.4`: مُغلق (`B0–B2 PASS`) |
| **Database Schema & Isolation (`PostgreSQL 18.4`)** | السلسلة الخطية المجمّدة `Migrations 001 → 006` (`REV_006 = b2c3d4e5f606`)، `24` جدولاً تطبيقياً (`23` نشطاً + `partner_api_credentials` مجمد)، `8` أدوار معزولة (`5 LOGIN` + `3 NOLOGIN`), `ENABLE + FORCE RLS`, حراس `F-08..F-14` | مطابقة لـ `main` | مُتحقق منها حياً على `ordura_test:15432` و`ordura_dev:5432` (بفصل بيئي صارم) |
| **Ingestion Pipeline & Standalone Worker (`ADR-006`)** | مكتمل ومُدمج: `POST /api/v1/ingest/{source_code}`, `GET /api/v1/ingest/events/{raw_event_id}`, طابور `processing_jobs` الدائم (`FOR UPDATE SKIP LOCKED`), العامل المستقل `python -m backend.app.workers` (`PARSE_RAW` + `APPLY_EVENT/T2` + `HeartbeatLoop` + `Reaper`/`Releaser`/`Sweeper` + `OAD-03 Option 1A`) | مطابقة لـ `main` | مُتحقق منه `Offline` و`Live` (`0` انتهاكات لـ `I1..I7` و`I10` و`T45`) |
| **Partner Adapters & Mock Senders** | `MockPartnerAAdapter` (`mock_partner_a v1.0.0`) و`MockPartnerBAdapter` (`mock_partner_b v1.0.0`) للاستقبال الوارد فقط (`Inbound Parse`) + دوال إرسال Python في `scripts/mock_partner_{a,b}_sender.py` | مطابقة لـ `main` | مُتحقق منها للاستقبال الوارد؛ **لا يوجد محوّل صادر (`Outbound Sync Adapter`) أو `Partner Capability Matrix` بعد** |
| **Centralized Catalog, Promotions & Partner Sync** | الأساس فقط موجود: `menu_items` (`internal_sku`, `canonical_name_ar/en`, `category`, `is_active` — بدون وصف أو سعر أو توفر بالقناة/الفرع) + `partner_menu_item_mappings` | واجهة إدارة `menu_items` و`partner_mappings` موجودة في `frontend/src/features/catalog/` | **لا توجد حقول السعر/الوصف، لا جداول توفر/تسعير بالقناة، لا محرك `Promotions`، ولا `Outbound Partner Sync` بعد** (تتطلب اعتماد `ADR-007` و`Migration 007`) |
| **Frontend SPA (`frontend/`)** | حزمة توثيق وتسليم فقط (`Handoff v1.1` + `ordura_api_v2.3.0.json`)؛ تنفيذ SPA **`Not yet merged into main`** | تطبيق `React 19 + TypeScript 5.9 + Vite 8 + Tailwind v4 + Radix + TanStack Query + Zod` مبني محلياً (`Untracked`) ويغطي `Login`, `ORDURA Restaurant`, `ORDURA Cashier` (قراءة فقط), `ORDURA Platform Admin` + شاشات حجز `/analytics` و`/forecasting` | `Vitest`: `200/200 PASS`, `TypeScript`: `0` أخطاء, `Playwright Visual QA`: `PASS`, `npm audit`: `0` ثغرات · **`Live Backend Integration = Not Verified`** · قيد استعادة الهوية الأصلية |
| **تطبيقات شركات التوصيل (`Partner Apps`)** | غير موجودة في `main` (`Not yet merged into main`) | قيد التأسيس في `partner_apps/` (Codebase مشترك لـ Partner A & Partner B + `Partner Simulator BFF`) | تبدأ في الدفعة التنفيذية الحالية (`Wave 1`) بمسارَي الطلب الوارد واستقبال مزامنة الكتالوج والعروض |
| **Analytics & AI (`Phases 4 & 5`)** | غير مدمجة (`Not Started`) — الفهارس التحليلية موجودة (`ADR-005`) | شاشات حجز (`ModulePlaceholderPage`) فقط في `/analytics` و`/forecasting` | لا توجد مسارات `/api/v1/analytics/*` أو `/api/v1/forecasting/*` ولا مكتبات `Pandas/StatsForecast/Scikit-learn` في `requirements.txt` |
| **Deployment & Cloud Runtime** | لا توجد ملفات تغليف أو نشر (`Dockerfile`, `docker-compose`, `_headers`, `_redirects`, Cloud CI) | غير موجودة | **`Production / Cloud Deployment = Not Verified`** |

### 1.2 ملخص جاهزية الأمن والعزل الحالية (نقاط القوة المثبتة)

- **المصادقة والجلسات (`Pre-Phase 3 Slice 2`):** `Argon2id` خارج حلقة الأحداث (`asyncio.to_thread`) مع توحيد زمن الفشل، JWT قصير العمر في الذاكرة فقط (`0` تخزين في `localStorage`/`sessionStorage`)، كوكي `ordura_refresh_token` (`HttpOnly`, Host-Only, `Path=/api/v1/auth`, `SameSite=Lax`) مع تدوير ذري وكشف إعادة الاستخدام (`fn_auth_rotate_refresh_session`)، و`Double-Submit CSRF` (`ordura_csrf_token` + `X-CSRF-Token`) + فحص `Origin` صريح ضد `CORS_ORIGINS`.
- **عزل المستأجرين و`RLS` (`F-14` / `T45`):** اتصال مباشر بالأدوار الأقل امتيازاً (`ordura_app`, `ordura_worker_*`) بدون `SET ROLE`، فحص حي على `connect` و`checkout` في Pool، حقن `SET LOCAL ordura.current_tenant_id` (`is_local=true`), قيود `Composite Foreign Keys` شاملة `tenant_id`، وبوابات `SECURITY DEFINER` ضيّقة لعزل أعمدة `Order Core`.
- **حماية الإنتاج المغلقة الفشل (`validate_production_fail_closed`):** عند `ENVIRONMENT="production"` يرفض التطبيق الإقلاع فوراً إذا كان `DEBUG=true` أو `ALLOW_DEV_MOCK_PARTNER_AUTH=true` أو الأسرار قصيرة/افتراضية (`< 32` محرفاً أو تحوي `REPLACE_WITH_*`) أو `CORS_ORIGINS` يحوي `http://`/`localhost`/`*` أو `Secure Cookie = false`.
- **أمان الواجهة الأمامية:** `0` استخدامات لـ `dangerouslySetInnerHTML`/`innerHTML`/`eval`، حظر صريح لمسار `/api/v1/ingest` في `http_client.ts` (مع حماية ضد الترميز المزدوج)، وحارسان مغلقا الفشل (`VITE_DATA_MODE` و`VITE_ALLOW_DEMO_BUILD=true`) لمنع تسرب كود `Mock` إلى حزم `Live`.

---

## 2. الفجوات الحقيقية فقط (`Real Gaps Only`)

| المعرّف | الفجوة الفعلية المرصودة في الكود | الأثر والأولوية | الدليل المصدري في المستودع |
| :---: | :--- | :---: | :--- |
| **`GAP-01`** | **الواجهة الأمامية غير مدمجة وغير مختبرة حياً (`Live Backend Integration`):** جميع ملفات SPA في `frontend/` محلية غير متتبعة ولم تُختبر ضد FastAPI + PostgreSQL (`ordura_dev`). | **حرج (P0)** | `git status` · `frontend/frontend_status_report.md §4` |
| **`GAP-02`** | **انحراف الهوية البصرية:** الواجهة تستخدم `Warm Gypsum / Espresso / Carnelian / Saffron / Cobalt` بدلاً من مرجع ORDURA الأصلي (`#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316`, `#F4F7F9`, `#FFFFFF`, `#E5E7EB`, `#64748B`). | **عالي (P1 — تنفيذ فوري)** | `frontend/src/styles/tokens.css` · `ordura_logo.tsx` · `public/brand/*.svg` · `theme_provider.tsx` |
| **`GAP-03`** | **غياب تطبيقات الشركاء وخادم الشريك المحاكى (`Partner Apps + BFF`):** لا يوجد تطبيق عملاء لـ Partner A/B ولا خادم وسيط يحفظ أسرار التوقيع ويدير دورة حياة الطلب ويستقبل تحديثات الكتالوج والعروض. | **حرج (P0 — تنفيذ فوري)** | وجود `scripts/mock_partner_{a,b}_sender.py` فقط دون تطبيقات |
| **`GAP-04`** | **حظر `ORDURA-DEV-AUTH-v1` في الإنتاج (`OD-07` غير منفّذ):** مسار `/api/v1/ingest/*` يتوقف قاطعاً عند `ENVIRONMENT="production"` لعدم وجود بروتوكول توقيع Webhook إنتاجي معتمد بعد. | **حرج للنشر (P0)** | `backend/app/core/config.py:862-875` · `docs/decisions/open_decisions.md §2.أ` |
| **`GAP-05`** | **تحديث حالة الطلب من المطعم وظهورها في تطبيق الشركة (`ADR-001`):** `ADR-001` يمنع `origin = STAFF` (لا يوجد مسار تعديل حالة طلب في ORDURA)، بينما تتطلب التجربة المتكاملة مزامنة الحالات بين المطعم والشريك. | **قرار معماري (P0)** | `docs/decisions/ADR-001` · `docs/api/phase2_backend_api_contract.md §2.4` |
| **`GAP-06`** | **تباين البذرة التطويرية عن الهوية اليمنية:** `frontend/src/mocks/seed_fixtures.ts` يمنية (`YER`, `Asia/Aden`, صنعاء/عدن/تعز)، بينما `scripts/seed_dev_database.py` تستخدم `SAR`, `Asia/Riyadh`, `Riyadh/Jeddah`. | **متوسط-عالي (P1)** | `scripts/seed_dev_database.py` · `scripts/seed_phase2_mvp_fixtures.py` |
| **`GAP-07`** | **عقود ومسارات Analytics وAI غير مبنية:** لا توجد خدمات قراءة تحليلية (`ADR-005`) أو مسارات `/api/v1/analytics/*` و`/api/v1/forecasting/*` أو مولّد 180 يوماً في `ordura_dev`. | **عالي (P1 — مسار موازٍ)** | `backend/app/api/router.py` · `requirements.txt` · `frontend/src/features/placeholders/` |
| **`GAP-08`** | **تعارض الكوكيز عبر النطاقات عند النشر (`Cross-Origin Cookies`):** Backend يصدر كوكيز `Host-Only` مع `SameSite=Lax`، مما يكسر تجديد الجلسة وCSRF إذا نُشر Frontend وBackend على نطاقين منفصلين دون Same-Origin Proxy. | **حرج للنشر (P0)** | `backend/app/api/v1/auth.py:164-200` · `frontend/.env.example` |
| **`GAP-09`** | **توافق `Neon PostgreSQL` (الأدوار الـ 8 + `Pooler` + `Auto-Suspend`):** `bootstrap_db_roles.py` يشترط `rolsuper=true` (Neon يمنح `neon_superuser`)؛ أحجام Pool ثابتة بلا `pool_recycle`؛ واستطلاع العامل كل `0.25s` يستنزف `100 CU-hours/شهر`. | **حرج للنشر (P0)** | `scripts/bootstrap_db_roles.py:164` · `backend/app/core/database.py:65-150` · `backend/app/workers/runtime.py:456` |
| **`GAP-10`** | **غياب Security Headers وحماية `/docs` وتفاصيل `/health` في الإنتاج:** لا توجد Security Headers في `main.py`؛ `/docs` و`/openapi.json` مفتوحة دائماً؛ `/health` يكشف رسائل `FAIL-CLOSED` الخام؛ والمستودع ما زال `Public` مؤقتاً. | **عالي للنشر (P1)** | `backend/app/main.py:30-55` · `backend/app/api/v1/health.py` · `backend/app/core/database.py:819` |
| **`GAP-11`** | **توازي العامل ومراقبة الطابور ومحدد المعدل الموزّع:** `WorkerRuntime.run_worker_forever()` ينفذ مهمة واحدة بالتسلسل داخل العملية الواحدة؛ لا مؤشرات لمراقبة تراكم الطابور؛ و`RateLimiter` محصور محلياً وعلى `/auth` و`/ingest` فقط. | **عالي للتوسع (P1)** | `backend/app/workers/runtime.py:556` · `backend/app/core/rate_limit.py` · `backend/app/services/intake_service.py` |
| **`GAP-12`** | **غياب تغليف الحاويات وCI للواجهة وتثبيت التبعيات:** لا يوجد `Dockerfile`/`docker-compose`، ولا `frontend` job أو `pip-audit`/`npm audit` في CI، و`requirements.txt` غير مقفل (`>=`). | **متوسط-عالي (P1)** | `.github/workflows/offline_ci.yml` · `requirements.txt` |
| **`GAP-13`** | **نقص طبقة إدارة الكتالوج المركزي والعروض والمزامنة الصادرة (`Core Product Gap`):** `menu_items` (`Migration 005`) يفتقر إلى `description_ar/en` و`base_price` و`currency` و`catalog_version`؛ ولا توجد جداول/عقود للتسعير والتوفر حسب الفرع والقناة، ولا محرك `Promotions` المستهدف حسب الشريك/الفرع/التاريخ، ولا `Partner Capability Matrix`، ولا `Transactional Outbox` / `Outbound Partner Sync Worker`؛ كما أن تعديل قوائم وأسعار الشركاء مقيد حالياً في `ADR-001` ويحتاج تعديلاً معمارياً صريحاً (`ADR-007`). | **جوهري (P0 — قرار `DEC-06`)** | `backend/app/models/menu_models.py` · `backend/app/services/catalog_service.py` · `docs/decisions/ADR-001` |

> **إيضاح حوكمي (`Baseline v1.1.1`) على جدول الفجوات التاريخي أعلاه:**
> - بخصوص **`GAP-01`** و**`GAP-02`**: دُمجت الواجهة الأمامية لاحقاً في `main` (`PR #14`, `PR #16`, `PR #17`) وأُغلق `Step 1` بالحالة `CLOSED WITH DOCUMENTED EXCEPTION`، وتحتوي `frontend/src/styles/tokens.css` فعلياً على توكنات التصميم المنفّذة حالياً في الكود (`currently implemented design tokens`: `#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316` — موثّقة بوصفها الحالة البرمجية القائمة حالياً وليست هوية نهائية مجمدة).
> - بخصوص **`GAP-06` (`CONF-07 / DEC-GATE-08`)**: لا تزال مواءمة عملة ومنطقة بيانات البذر الخلفية (`SAR` مقابل `YER`) قراراً مفتوحاً غير محسوم (`Unresolved`).

---

## 3. مسارات العمل المتوازية (`Parallel Workstreams`)

تُنظَّم خطة التنفيذ في **7 مسارات متوازية** مقسّمة إلى **دفعات تنفيذ كبيرة (`Execution Batches`)**، مع تمييز واضح بين **ما يبدأ فوراً دون قرار جديد** وما **ينتظر اعتماداً معمارياً صريحاً**:

| المسار | الاسم والنطاق | الدفعات التنفيذية الكبيرة (`Batches`) | حالة التفويض |
| :---: | :--- | :--- | :---: |
| **`WS-1`** | **استعادة الهوية الأصلية وإغلاق دمج Frontend (`Brand & Frontend Live`)** | **Batch 1A:** استعادة هوية ORDURA الأصلية (Tokens + Logo SVGs + Login + Shells + WCAG tests + Visual QA).<br>**Batch 1B:** تحقق `Live` الكامل ضد FastAPI + `ordura_dev` ودمج `frontend/` إلى `main` عبر PR نظيف. | **`1A` يبدأ فوراً** · `1B` بعد `1A` |
| **`WS-2`** | **تطبيقات شركات التوصيل والتكامل (`Partner A & B Apps + Simulator BFF`)** | **Batch 2A:** بناء `Partner Simulator BFF` (كتالوج/فروع يمنية، طلبات، توقيع `ORDURA-DEV-AUTH-v1` + Outbox/Retry/`IDM-5`، ومستقبلات مزامنة واردة `/sync/catalog` و`/sync/promotions` تدعم عروض Partner A المعزولة عن Partner B).<br>**Batch 2B:** بناء التطبيق المشترك `partner_apps/web/` (Codebase واحد بهويتين مستقلتين لـ Partner A وPartner B: قوائم، عروض موجهة، سلة، طلب، تتبع حي، لوحة عمليات شريك ومحاكاة التكرار والفشل).<br>**Batch 2C:** التكامل الشامل ثنائي الاتجاه مع ORDURA (توحيد البذرة اليمنية + ربط المعرّفات + تنفيذ `DEC-01`/`DEC-02`/`DEC-06`). | **`2A + 2B` تبدأ فوراً** · `2C` بعد `Wave 0` |
| **`WS-3`** | **Centralized Catalog, Promotions & Partner Synchronization *(مسار جوهري أساسي)*** | **Batch 3A (تصميم وعقود — قرار `DEC-06`):** اعتماد `ADR-007` (تعديل مضبوط على `ADR-001` لإدارة ونشر الكتالوج والعروض)، وتصميم `Migration 007` (`menu_items` extensions + `menu_item_channel_overrides` + `promotions` + `promotion_targets` + `partner_sync_outbox/jobs/attempts/entity_state` + `partner_capabilities` + دور `ordura_worker_sync`) وعقد OpenAPI `v2.4.0`.<br>**Batch 3B (Backend Engine & Sync Worker):** تنفيذ خدمات الكتالوج الموسّع، التسعير/التوفر حسب الفرع والقناة، محرك `Promotions` وحل السعر الفعّال، `Partner Capability Matrix`، `BaseOutboundPartnerAdapter` (لمحوّلَي `mock_partner_a` و`mock_partner_b`)، `Transactional Outbox`، عامل المزامنة الدائم `ordura_worker_sync` (Idempotency + Coalescing + Bulk Chunking + Promo Scheduler + Reconciliation).<br>**Batch 3C (ORDURA Dashboard UI & E2E Proof):** بناء شاشات إدارة المنتجات والأسعار والتوفر حسب الفرع/القناة، منشئ العروض الموجهة بالشريك/الفرع/الفترة، ولوحة متابعة حالة المزامنة وإعادة المحاولة لكل شريك، وإثبات المسارين الكاملين `Dashboard → ORDURA → Partner Sync → Partner App` و`Partner App → ORDURA → Dashboard`. | **ينتظر اعتماد `DEC-06` قبل تعديل DB/Backend** *(التصميم الكامل جاهز في القسم 7-ب، ومستقبلات الشركاء جاهزة في `WS-2A`)* |
| **`WS-4`** | **التحليلات وذكاء الأعمال والذكاء الاصطناعي (`Analytics & AI — Team Track`)** | **Batch 4A:** مولّد بيانات تاريخية يمنية لـ 180 يوماً + عقود قراءة Analytics APIs (`ADR-005`) + ربط شاشة `/analytics` في Frontend (`ECharts`).<br>**Batch 4B:** محرك التنبؤ `SeasonalNaive(7)` + تقييم `Expanding Rolling-Origin` + محرك التوصيات `Rules-First v1` المعزول + ربط شاشة `/forecasting` (مع فصل ترحيل مخرجات ML إن اعتُمد في `DEC-03`). | **`4A` (القراءة ومولّد البيانات) يبدأ بالتوازي** · `4B` جداول ML بعد `DEC-03` |
| **`WS-5`** | **الأمان وتحصين الإنتاج (`Security & Production Hardening`)** | **Batch 5A:** تحصين Backend للإنتاج (Security Headers middleware، تعطيل `/docs` في `production`، تعقيم `/health`، تفعيل `OD-07` بعد `DEC-02`، قفل التبعيات، توسيع CI بـ `pip-audit`/`npm audit` وFrontend/Partner checks، إعادة المستودع `Private`).<br>**Batch 5B:** تهيئة أمان الحافة (`Cloudflare _headers` + WAF/Rate Limiting Rules + `TRUSTED_PROXY_IPS`) واختبار عزل RLS والمصادقة على Staging. | يبدأ بعد `DEC-02`/`DEC-05` وتوفر بيئة Python للتحقق |
| **`WS-6`** | **التوسع وتحمّل زيادة الطلبات (`Scalability, Concurrency & Load Testing`)** | **Batch 6A:** ترقية قابلية تشغيل العمال وقاعدة البيانات (`--concurrency` لعمال الاستقبال والمزامنة، قابلية ضبط `DB_POOL_*` و`pool_recycle`، Adaptive Idle Poll، ومراقبة تراكم طابوري Ingestion وPartner Sync).<br>**Batch 6B:** حزمة اختبارات الحمل والإجهاد (`k6`/`Locust`) شاملةً عاصفة طلبات (`Inbound`) وتحديثات جماعية للكتالوج والعروض (`Bulk Outbound Sync`) وتوثيق القياسات الفعلية. | `6A` يوازي `WS-5A` · `6B` على Staging |
| **`WS-7`** | **النشر المجاني والبنية السحابية (`Zero-Budget Cloud Deployment`)** | **Batch 7A:** تغليف محايد للمزود (`Dockerfile.api`, `Dockerfile.worker`, `Dockerfile.sync_worker`, `Dockerfile.partner_sim`, `docker-compose.yml`) + Cloudflare Pages Same-Origin Proxy Functions.<br>**Batch 7B:** إعداد فرع `Neon PostgreSQL` (التحقق الميداني من الأدوار و`FORCE RLS` عبر `neon_superuser` والـ Direct/Pooler endpoint) ونشر **Staging** متكامل (ORDURA + Partner A + Partner B).<br>**Batch 7C:** الترقية المنضبطة إلى **Production** بعد استيفاء جميع بوابات DoD. | بعد `DEC-04` واجتياز التكامل المحلي |

---

## 4. توزيع المسؤوليات المقترح للفريق (`Team Ownership & Parallel Boundaries`)

| الدور / العضو المقترح | المسارات المملوكة | المجلدات المصرّح بتعديلها حصراً | حدود عدم التداخل (`Do Not Touch`) |
| :--- | :--- | :--- | :--- |
| **1. مهندس Backend والنواة والأمان (`Core Backend & Security Lead`)** | `WS-5` + `WS-6` + نواة `WS-3A/3B` (Schema/RLS/Outbox/Sync Worker) + البوابة العقدية (`OD-07`, OpenAPI) | `backend/app/core/`, `backend/app/models/`, `backend/app/api/`, `backend/app/services/`, `backend/app/workers/`, `backend/app/outbound_adapters/`, `alembic/`, `scripts/`, `tests/` | لا يعدّل `frontend/src/` أو `partner_apps/` أو حزمة `ml/`؛ يحمي الأصول المجمّدة (`21` ملفاً) ولا يخلط `Promotions`/`Partner Sync` داخل `Order Core` |
| **2. مهندس Frontend والهوية (`Frontend & Brand Lead`)** | `WS-1` (الهوية الأصلية + تحقق `Live` + PR) + واجهات `WS-3C` (الكتالوج الموسّع، العروض، لوحة المزامنة) + واجهات عرض `WS-4` | `frontend/**` | لا يعدّل `backend/**` أو `alembic/**` أو `docs/api/` دون اعتماد Core Backend Lead |
| **3. مهندس تطبيقات الشركاء (`Partner Apps & Integration Engineer`)** | `WS-2` (`Partner A & B` Shared Codebase + `Partner Simulator BFF` + مستقبلات Sync الواردة) | `partner_apps/**` | لا يلمس `backend/app/adapters/` (الواردة) أو `ingestion_pipeline`؛ لا يضع أسرار Webhook في المتصفح |
| **4. مهندسو التحليلات والذكاء الاصطناعي (`Analytics & AI Team`)** | `WS-4` (`Phase 4 Analytics` + `Phase 5 Forecasting & Rules-First v1`) | `backend/app/services/analytics_*`, `backend/app/api/v1/analytics.py`, `backend/app/ml/**`, `tests/test_analytics_*`, `tests/test_forecasting_*` | **حظر صارم** على استيراد أو تعديل `intake_service`, `workers/*`, `order_management_service`, `partner_sync_*` أو قراءة جداول `raw_events`/`processing_jobs`/`auth_*` |
| **5. مهندس DevOps وQA والأداء (`Cloud, CI & Load Testing Engineer`)** | `WS-7` (Docker + Cloudflare + Neon) + `WS-6B` (Load/Stress) + CI | `deploy/**`, `.github/workflows/**`, `tests/load/**`, `frontend/functions/**` | لا يدمج تغييرات أعمال مباشرة؛ ينفّذ بوابات الفحص والاستعادة ويفصل أسرار البيئات |

> **حوكمة التعاون (`AGENTS.md §9 & §11`):** يعمل كل مسار على فرعه المستقل (`feat/<track>-<batch>`)، ويُحظر الدفع المباشر لـ `main`. أي تغيير في عقد HTTP أو مخطط قاعدة البيانات يمر أولاً بمراجعة `Core Backend Lead` وموافقة صاحب المشروع قبل التنفيذ.

---

## 5. ترتيب التنفيذ والتبعيات بين المسارات (`Execution Order & Dependencies`)

```mermaid
flowchart LR
    NOW["الدفعة الجارية (بلا قرار معماري جديد)"]
    W1A["WS-1A: استعادة هوية ORDURA الأصلية"]
    W2AB["WS-2A/2B: Partner Simulator BFF وتطبيقا Partner A/B"]
    G0["Wave 0: اعتماد DEC-01..DEC-06 (يشمل ADR-007 وMigration 007)"]

    W1B["WS-1B: تحقق Frontend Live ودمجه في main"]
    W3B["WS-3A/3B: Backend Catalog + Promotions + Outbox + Sync Worker"]
    W3C["WS-3C: واجهة ORDURA للكتالوج والعروض ولوحة المزامنة"]
    W2C["WS-2C: تكامل ثنائي الاتجاه Partner Apps <-> ORDURA"]
    W4A["WS-4A/4B: Analytics (ADR-005) + AI Forecasting المعزول"]
    W5A["WS-5A & WS-6A: تحصين الأمان + OD-07 + Pools + Worker Concurrency"]
    W7B["WS-7A/7B: Docker + Neon + Staging على Cloudflare"]
    W6B["WS-6B: Load & Stress Testing (Inbound + Bulk Sync)"]
    W7C["WS-7C: بوابة Production Readiness"]

    NOW --> W1A
    NOW --> W2AB
    W1A --> W1B

    G0 --> W3B
    G0 --> W5A
    G0 --> W4A

    W3B --> W3C
    W1B --> W3C
    W3B --> W2C
    W2AB --> W2C
    W5A --> W2C

    W3C --> W7B
    W2C --> W7B
    W5A --> W7B
    W4A --> W7B

    W7B --> W6B
    W6B --> W7C
```

### جدول موجات التنفيذ (`Execution Waves`)

| الموجة | المسارات المتوازية | شرط البدء | المخرج الموحّد للموجة |
| :---: | :--- | :--- | :--- |
| **الدفعة الفورية (`Immediate Parallel Track`)** | `WS-1A` (استعادة الهوية الأصلية في `frontend/`) ∥ `WS-2A/2B` (تطبيقا `Partner A/B` + `Partner Simulator BFF` بمستقبلات مزامنة العروض والكتالوج) | **مفوّضة الآن (صفر قرارات معمارية جديدة)** | واجهة ORDURA بهويتها الأصلية + تطبيقا Partner A/B يعملان بعلامتين مختلفتين ويثبتان عرض Partner A المعزول عن Partner B وإرسال الطلبات بعقد ORDURA |
| **Wave 0 (بوابة الاعتماد المعماري)** | حسم `DEC-01..DEC-06` (اعتماد `ADR-007` وتصميم `Migration 007` و`OD-07` ومزود `$0` وإعادة المستودع `Private`) | مراجعة صاحب المشروع | عقود مجمدة ومعتمدة لـ `WS-3` و`WS-5` و`WS-7` |
| **Wave 1 (توسعة النواة والدمج الحي)** | `WS-1B` (Frontend Live + PR إلى `main`) ∥ `WS-3A/3B` (`Migration 007` + Catalog/Promotions/Outbox/Sync Worker) ∥ `WS-4A` (Analytics APIs + بيانات 180 يوماً) ∥ `WS-5A + WS-6A` (الأمان + `OD-07` + Pools + Worker Concurrency) | إغلاق `Wave 0` | نواة ORDURA تدعم الكتالوج الموسّع والعروض والمزامنة الصادرة الدائمة بالتوازي مع Analytics والأمان |
| **Wave 2 (التكامل الثنائي الكامل)** | `WS-3C` (واجهات إدارة المنتجات والعروض ولوحة المزامنة في ORDURA) ∥ `WS-2C` (الربط الحي الكامل لـ Partner A/B مع ORDURA بالبذرة اليمنية) ∥ `WS-4B` (Forecasting + Rules-First v1) | جاهزية `Wave 1` | إثبات المسارين الكاملين محلياً: `Dashboard → ORDURA → Sync → Partner App` و`Partner App → ORDURA → Dashboard` |
| **Wave 3 (Staging المجاني واختبارات الحمل)** | `WS-7A/7B` (Docker + Neon + Cloudflare Staging) → `WS-6B` (Load & Stress Testing للطلبات الواردة والمزامنة الجماعية) | اجتياز `Wave 2` | بيئة Staging عامة محمية بـ HTTPS بميزانية `$0` مع قياسات أداء موثّقة |
| **Wave 4 (Production)** | `WS-5B` (Edge WAF + تدقيق نهائي) → `WS-7C` (إطلاق Production منفصل عند توفر استضافة Always-On) | اجتياز `WS-6B` وجميع DoDs | تشغيل إنتاجي مستقر وقابل للانتقال لأي بنية سحابية أقوى دون إعادة كتابة |

---

## 6. خطة تطبيق الهوية البصرية الأصلية (`Original ORDURA Brand Restoration Plan`)

### 6.1 لماذا لا نعيد بناء `Frontend` من الصفر؟

تعتمد الواجهة الأمامية مسبقاً على معمارية توكنات من 3 طبقات (`Primitive → Semantic → Component`) في `frontend/src/styles/tokens.css` و`globals.css`، وتنحصر القيم الصلبة في 4 ملفات مصدرية فقط (`tokens.css`، `ordura_logo.tsx`، `login_page.tsx`، `theme_provider.tsx`) بالإضافة إلى `index.html` و8 ملفات SVG في `public/`. وعليه تُستعاد الهوية الأصلية عبر **تبديل طبقة التوكنات والأصول البصرية (`Surgical Theme Swap`)** مع الحفاظ التام على جميع الصفحات والنماذج والجداول والـ `200` اختبار.

### 6.2 خريطة التوكنات المرجعية ومعايرة التباين (`WCAG 2.1 AA`)

| الدور التصميمي | القيمة المرجعية المعتمدة | الاستخدام الدقيق في ORDURA | معايرة التباين (`WCAG 2.1 AA`) والوضع الداكن |
| :--- | :---: | :--- | :--- |
| **Navy (العمق الهيكلي)** | `#0B2E3B` | الأشرطة الهيكلية الداكنة (`Cashier Topbar`, `Platform Admin Rail`, لوحة العلامة في `Login`) والنص الأساسي في الوضع الفاتح | تباين `#0B2E3B` على `#FFFFFF` = `14.5:1`، وعلى `#F4F7F9` = `13.5:1`. في الوضع الداكن: Canvas `#071E27`، Surface `#0B2E3B`، Elevated `#103A4A`. |
| **Primary Teal (اللون الأساسي)** | `#0B6670` | الهوية الأساسية و**ORDURA Restaurant**: الأزرار الأساسية، العنصر النشط في القائمة الجانبية، حلقة التركيز، الشعار الرئيسي، `meta[name="theme-color"]` الفاتح | تباين `#FFFFFF` على `#0B6670` = `6.58:1` (`>= 4.5:1` ✓). درجة Hover: `#09525A`. |
| **Teal (اللون الثانوي المشرق)** | `#14B8A6` | المسار التفاعلي في الشعار، الإبراز النشط على الأسطح الداكنة (`#0B2E3B`)، والأزرار الأساسية في الوضع الداكن (بنص `#071E27`) | تباين `#14B8A6` على `#0B2E3B` = `6.1:1` ✓؛ ونص `#071E27` على `#14B8A6` = `7.8:1` ✓. |
| **Orange (لون التمييز والتشغيل)** | `#F97316` | الهوية المميزة لـ **ORDURA Cashier**، مؤشرات التنبيه السريع، والنقطة المحورية في الشعار | `#F97316` للحدود والأيقونات والشريط التمييزي وعلى الأسطح الداكنة (`#0B2E3B`: `5.1:1` ✓)، مع درجة مشتقة `#C2410C` لأزرار النص الأبيض في الفاتح (`5.18:1` ✓) و`#FB923C` بنص `#071E27` في الداكن. |
| **Background (خلفية الصفحة)** | `#F4F7F9` | `--color-bg-canvas` وخلفية المساحة العامة والـ Sidebar الخفيف | تباين هادئ ومقروئية عالية في جداول الطلبات والكتالوج. |
| **Surface (أسطح البطاقات)** | `#FFFFFF` | `--color-bg-surface`, `--color-bg-elevated`, البطاقات، الجداول، الحقول | تباين واضح مقابل `#F4F7F9` مع حدود `1px`. |
| **Border (الحدود الهيكلية)** | `#E5E7EB` | `--color-border-default` للبطاقات والجداول والفواصل | يُضبط `--color-border-control` لحواف المدخلات بدرجة متوافقة مع `Slate` (`#7A8A99` ≥ `3.0:1` على `#FFFFFF` و`#F4F7F9`) لاستيفاء `WCAG SC 1.4.11`. |
| **Text Secondary (النص الثانوي)** | `#64748B` | `--color-text-secondary` على الأسطح البيضاء `#FFFFFF` (`4.76:1` ✓) | فوق الأسطح الخفيفة (`#F4F7F9`, `bg-subtle`) تُستخدم درجة `#475569` لضمان اجتياز `>= 4.5:1` في جميع الحالات، مع إبقاء `#64748B` مرجعاً أساسياً في التوكنات. |

### 6.3 تمييز التجارب الثلاث وهوية `Partner Apps`

- **ORDURA Restaurant (`data-product="restaurant"`):** Canvas `#F4F7F9` + Surface `#FFFFFF` + تمييز **Primary Teal (`#0B6670`)** + تدرج ناعم `Teal-50`.
- **ORDURA Cashier (`data-product="cashier"`):** شريط أوامر أفقي **Navy (`#0B2E3B`)** بحد سفلي **Orange (`#F97316`)** وتبويبات نشطة برتقالية مشرقة، وشريط فصل صريح عن POS.
- **ORDURA Platform Admin (`data-product="admin"`):** شريط جانبي **Navy عميق (`#0B2E3B`)** مع عناصر نشطة **Teal (`#14B8A6`)** وعزل كامل عن Tenant APIs.
- **الثوابت المحفوظة:** شعار ORDURA الأصلي (**Converging Hub**)، خطوط `IBM Plex Sans Arabic / Sans / Mono` المحلية (`SIL OFL 1.1`)، اتجاه `RTL`، والتوطين اليمني (`ar-YE-u-nu-latn`, `Asia/Aden`, `YER`).
- **هوية تطبيقي Partner A وPartner B:** مستقلتان بصرياً عن ORDURA داخل Codebase التطبيقات المشترك (`Partner A — «وصّلي تجريبي»` بلوحة زمردية/مرجانية للمستهلك، و`Partner B — «سفرة عدن تجريبي»` بلوحة عنابية/ذهبية دافئة).

---

## 7. خطة Partner Apps والتكامل ثنائي الاتجاه (`Partner Apps & Bi-Directional Integration`)

> **إيضاح حوكمي (`CONF-01: Resolved — Separate Partner Repository` وفق `v1.1.1 §2.1`):** حُسم في المراجعة `v1.1.1` أن تطبيقي محاكاة `Partner A` و`Partner B` يُستضافان خارج مستودع ORDURA في **مستودع شركاء خارجي مستقل** (وهما قائمان فيه مسبقاً للمراجعة والمواءمة في `Step 2`)، و**يُحظر** إنشاء مجلد `partner_apps/` داخل مستودع ORDURA. يُحفظ التوصيف أدناه لسياقه التاريخي فقط.

### 7.1 المعمارية المعتمدة: `Single Codebase (2 Brands)` + `Partner Simulator BFF`

```mermaid
flowchart TB
    subgraph ORD["ORDURA Platform"]
        DASH["ORDURA Restaurant Dashboard (الكتالوج + العروض + الطلبات + المزامنة)"]
        CAT_API["Catalog & Promotions API (v2.4.0 — بعد DEC-06)"]
        OUTBOX[("Transactional Outbox: partner_sync_jobs")]
        SYNC_W["ordura_worker_sync (Outbound Sync + Capability Matrix)"]
        IN_API["ORDURA Intake API: POST /api/v1/ingest/{source_code}"]
        IN_Q[("Inbound Queue: raw_events + processing_jobs")]
        IN_W["ORDURA WorkerRuntime (PARSE_RAW + APPLY_EVENT/T2)"]
    end

    subgraph SIM["partner_apps/ (Codebase مشترك لـ Partner A & Partner B)"]
        BFF["Partner Simulator BFF (State + Outbox + Signer + Sync Receiver)"]
        PA["Partner A App — «وصّلي تجريبي»"]
        PB["Partner B App — «سفرة عدن تجريبي»"]
    end

    DASH -->|"1. حفظ منتج / سعر / توفر / عرض لـ Partner A فقط"| CAT_API
    CAT_API -->|"معاملة ذرية واحدة (غير حاجبة)"| OUTBOX
    OUTBOX --> SYNC_W
    SYNC_W -->|"2a. Sync Promo + Catalog (Partner A)"| BFF
    SYNC_W -.->|"2b. Catalog Only — سعر طبيعي (Partner B)"| BFF
    BFF --> PA
    BFF --> PB

    PA -->|"3. إنشاء طلب / تحديث حالة"| BFF
    PB -->|"3. إنشاء طلب / تحديث حالة"| BFF
    BFF -->|"4. Signed Webhook + X-Ordura-Delivery-Id (IDM-5)"| IN_API
    IN_API --> IN_Q
    IN_Q --> IN_W
    IN_W -->|"5. ظهور الطلب وحالته في لوحة المطعم"| DASH
```

### 7.2 نطاق Codebase تطبيقات الشركاء (`partner_apps/`)

1. **الواجهة المشتركة (`partner_apps/web/` — React + TypeScript + Vite RTL):**
   - Codebase واحد بهويتين مستقلتين (`partner_a` = «تطبيق وصّلي التجريبي» و`partner_b` = «سفرة عدن التجريبي») عبر `BrandConfig` (`nameAr`, `taglineAr`, `logoSvg`, `themeTokens`, `sourceCode`, `capabilities`, `currency="YER"`, `timezone="Asia/Aden"`).
   - شارة صريحة ودائمة بأن التطبيق محاكاة تكامل تجريبية ولا يدّعي وجود API أو شراكة رسمية مع أي شركة توصيل حقيقية.
   - تجربة العميل الكاملة: مطاعم وفروع يمنية مرتبطة بـ `external_store_id` الموثق (`STORE-ALP-A-01`, `STORE-ALP-B-01`, `STORE-BET-A-01`)، عرض الأسعار بـ `YER` مع التوفر والعروض الموجهة (السعر قبل الخصم + السعر بعد الخصم + شارة العرض وتاريخ الانتهاء)، سلة مشتريات دقيقة عشرياً + إضافات (`modifiers`/`addons`)، إنشاء طلب مع `client_request_id` لمنع التكرار، وتتبع حي للطلب عبر الحالات الـ 7.
   - لوحة «عمليات الشريك واختبار التكامل»: تحديث حالات الطلب الـ 7 (دفع `STATUS_CHANGE` إلى ORDURA)، محاكاة تكرار التسليم (`IDM-5`), محاكاة فشل الشبكة (`429`/`503`) وإعادة المحاولة الآمنة، وعرض مباشر لسجل تحديثات المزامنة الواردة (المنتجات، الأسعار، التوفر، العروض، وانتهاء العروض).
2. **خادم الشريك المحاكى (`partner_apps/bff/`):**
   - يحفظ أسرار التوقيع خادمياً فقط (صفر أسرار في المتصفح).
   - **مسار الطلب العكسي (`Partner App → ORDURA → Restaurant Dashboard`):** يبني الحمولات المطابقة 100% لـ `MockPartnerAAdapter` (هيكل متداخل + `UTC` + `revision_seq` + `event_id`) و`MockPartnerBAdapter` (هيكل مسطّح + توقيت محلي `Asia/Aden` + `notice_id` اختياري + `last_modified_local_time`)، ويوقّعها بـ `ORDURA-DEV-AUTH-v1` (مع فتحة محوّل جاهزة لـ `OD-07` لاحقاً)، ويدفعها عبر Outbox محلي مع `X-Ordura-Delivery-Id` ثابت و`Exponential Backoff + Retry-After` ويتحقق من الإيصال عبر `GET /api/v1/ingest/events/{raw_event_id}`.
   - **مسار استقبال المزامنة (`Restaurant Dashboard → ORDURA → Partner Sync → Partner App`):** يوفّر نقاط استقبال مزامنة موحّدة (`POST /api/sim/{partner}/sync/catalog`, `POST /api/sim/{partner}/sync/promotions`, `POST /api/sim/{partner}/sync/reconcile`) تدعم `idempotency_key` و`sync_version` التصاعدي وتحدّث قائمة المطعم وأسعاره وتوفره وعروضه وانتهاءها فورياً في تطبيق الشريك المستهدف فقط.

### 7.3 جرد الموجود في ORDURA مقابل المطلوب للربط الكامل

- **جاهز للاستخدام فوراً (`v2.3.0`):** `POST /api/v1/ingest/mock_partner_{a,b}`, `GET /api/v1/ingest/events/{id}`, `MockPartnerAAdapter`, `MockPartnerBAdapter`, `SourceStatusMappingVersion v1`, `APPLY_EVENT` Catalog Resolution (`OAD-03 Option 1A`), و`GET /api/v1/orders*`.
- **يحتاج تعديلاً أو قراراً معتمداً:** (1) توحيد بذرة التطوير اليمنية (`YER`, `Asia/Aden`, فروع صنعاء/عدن/تعز) دون كسر اختبارات `ordura_test`، (2) `OD-07` للتشغيل في `production` (`DEC-02`)، (3) مسار تحديث الحالة من لوحة المطعم (`DEC-01`)، و(4) تفعيل `WS-3` الكامل للمزامنة الصادرة من ORDURA (`DEC-06`).

---

## 7-ب. المعمارية التفصيلية لمسار `Centralized Catalog, Promotions & Partner Synchronization` (`WS-3` — جوهر ORDURA)

> يمثل هذا المسار الركيزة الثانية لـ ORDURA إلى جانب محرك استيعاب الطلبات: تحويل ORDURA إلى **مصدر الحقيقة المركزي للكتالوج والتسعير والتوفر والعروض للمطعم** مع مزامنة موثوقة وغير حاجبة إلى تطبيقات التوصيل، دون أي مساس باستقلالية `Order Core` أو `Ingestion Pipeline`.

### 7-ب.1 جرد إعادة الاستخدام مقابل المكونات الجديدة (مبني على فحص الكود الفعلي)

> **إيضاح حوكمي (`CONF-04: Resolved with Scope Clarification` وفق `v1.1.1 §4.1–4.2`):** حُسم في المراجعة `v1.1.1` أن `external_store_id` يُستخدم لتوجيه التحديثات للمتجر الصحيح لدى الشريك فقط، بينما يبقى نموذج التسعير الداخلي في ORDURA محصوراً في `Base Price` (على مستوى المطعم) + `Partner Override` (على مستوى الشريك) + `Apply to All` + `Force Override`، ويظل التسعير المخصص لكل فرع (`Branch-Specific Pricing`) **مؤجلاً خارج النطاق الحالي** (بخلاف مقترح التسعير لكل فرع وقناة في الجدول التاريخي أدناه).

| الطبقة / القدرة | ما يُعاد استخدامه مباشرة من الأساس الحالي | ما يحتاج إضافة عقود / Modules / جداول (بعد اعتماد `DEC-06`) |
| :--- | :--- | :--- |
| **Canonical Catalog (`menu_items`)** | جدول `menu_items` (`Migration 005`), فرادة `internal_sku` لكل مستأجر، `OAD-01` normalization، `CatalogService`، صلاحيات `OAD-02` (`RESTAURANT_ADMIN` كتابة / `BRANCH_SUPERVISOR` قراءة)، وواجهات `frontend/src/features/catalog/` | توسيع `menu_items` (في `Migration 007` بنمط `Expand-First` متوافق خلفياً) بحقول اختيارية: `description_ar`, `description_en`, `base_price` (`NUMERIC(14,3)`), `currency` (`CHAR(3)` default `'YER'`), `catalog_version` (`BIGINT` default `1`)، مع الإبقاء على `GET/POST/PATCH /api/v1/catalog/items*` متوافقة خلفياً |
| **Partner Product Mappings** | جدول `partner_menu_item_mappings` (`Migration 005`), `PartnerMappingService` (`Option A`), `GET /api/v1/catalog/stores`, و`CatalogResolutionService` (`APPLY_EVENT`) | إضافة بيانات الربط الصادر في جدول مكمّل `partner_catalog_bindings` (أو أعمدة اختيارية) لحفظ `partner_remote_item_id` المُرجَع من الشريك بعد النشر، وحالة المزامنة `last_synced_version` و`sync_state`، دون كسر فهارس `Option A` الحالية |
| **Channel-Specific Pricing & Availability** | `branches`, `integrations`, `branch_partner_mappings` (`Composite FKs` + `RLS`) | **جدول جديد:** `menu_item_channel_configs` بنطاق `(tenant_id, menu_item_id, branch_id, integration_id)` يشمل: `is_published` (نشر لكل الشركاء أو شركاء محددين)، `is_available` (تفعيل/إيقاف حسب الفرع والقناة)، `channel_price` (`NUMERIC(14,3)` nullable — عند `NULL` يرث `base_price`)، و`config_version` (`BIGINT`) |
| **Targeted Promotions Engine** | لا يوجد حالياً | **Module مستقل (`backend/app/services/promotions_service.py` — خارج `Order Core` تماماً):**<br>• `promotions`: (`id`, `tenant_id`, `name_ar`, `name_en`, `description_ar`, `discount_type` [`PERCENTAGE`\|`FIXED_AMOUNT`\|`FIXED_PRICE`], `discount_value` `NUMERIC(14,3)`, `currency`, `starts_at` `TIMESTAMPTZ`, `ends_at` `TIMESTAMPTZ`, `priority`, `is_active`, `lifecycle_state` [`DRAFT`\|`SCHEDULED`\|`ACTIVE`\|`PAUSED`\|`EXPIRED`], `promo_version` `BIGINT`).<br>• جداول استهداف بـ Composite FKs: `promotion_items` `(tenant_id, promotion_id, menu_item_id)`، `promotion_branches` `(tenant_id, promotion_id, branch_id)` (أو `apply_all_branches`), `promotion_integrations` `(tenant_id, promotion_id, integration_id)` (أو `apply_all_integrations`). |
| **Outbound Partner Synchronization** | نمط `ADR-006` المُثبت (`FOR UPDATE SKIP LOCKED`, `Lease/Heartbeat/Reaper`, `CAS fencing`, `ENABLE+FORCE RLS`, أدوار أقل امتيازاً) | **Module مستقل (`backend/app/services/partner_sync_service.py` + `backend/app/workers/sync_runtime.py` + `backend/app/outbound_adapters/`):** جداول `partner_sync_jobs` (Transactional Outbox + Durable Jobs)، `partner_sync_attempts`، `partner_sync_entity_states`، و`partner_sync_capabilities` مع دور PostgreSQL مخصص `ordura_worker_sync` (بلا أي وصول إلى `Order Core` أو `raw_events`!) |

### 7-ب.2 حدود الملكية الصارمة وعزل المخاطر (`Ownership & Zero-Coupling`)

1. **فصل تام عن `Order Core` و`Ingestion Pipeline`:**
   - وحدة **Catalog & Promotions** هي المالك الوحيد للكتابة (`Single Write Owner`) على `menu_items`, `menu_item_channel_configs`, `promotions`, `promotion_*`.
   - وحدة **Partner Sync** هي المالك الوحيد للكتابة على `partner_sync_jobs`, `partner_sync_attempts`, `partner_sync_entity_states`.
   - **لا تكتب أي منهما في جداول `Order Core` (`orders`, `order_items`, `order_status_history`, `order_content_revisions`) ولا في جداول `Ingestion` (`raw_events`, `processing_jobs`)!**
   - تظل الفواتير والطلبات الواردة محتفظة بـ **نمط اللقطة (`Item Snapshot Pattern` — `ADR-001`)**؛ ففشل مزامنة عرض أو تعطل شركة توصيل **لا يمنع ولا يبطئ** استقبال الطلبات أو معالجتها أو عرض لوحة المطعم أو التحليلات أو AI.
2. **عمليات المطعم غير حاجبة (`Non-Blocking Writes`):**
   - عندما يحفظ صاحب المطعم تعديلاً في السعر أو التوفر أو ينشئ عرضاً، يكتب Backend التغيير + صفوف **`Transactional Outbox` (`partner_sync_jobs`)** في **معاملة PostgreSQL ذرية واحدة** ويعيد `200/201` فوراً خلال أجزاء من الثانية؛ ثم يتولى `ordura_worker_sync` الدفع خارجياً بشكل غير متزامن. إذا كانت شركة التوصيل متوقفة، يُحفظ التغيير في ORDURA وتظهر حالة المزامنة `RETRYING / FAILED` لتلك الشركة فقط دون أي تعطيل للمطعم أو لبقية الشركاء.

### 7-ب.3 المثال الإلزامي: عزل العروض بين `Partner A` و`Partner B`

> **السيناريو:** ينشئ مطعم ريدان عرضاً بنسبة خصم `20%` (أو سعر ترويجي `4,400 ر.ي` بدلاً من `5,500 ر.ي`) على صنف `برمة لحم بلدي` (`SKU-BRG-001`) في `فرع حدة — صنعاء`، **موجّهاً حصراً إلى `Partner A`** من `2026-12-25T10:00:00+03:00` إلى `2026-12-27T23:59:59+03:00`.

1. **الحفظ والاستهداف:** يُنشأ سجل في `promotions` + ربط في `promotion_items` (`برمة لحم بلدي`) + `promotion_branches` (`فرع حدة`) + `promotion_integrations` (**`Partner A` فقط — لا يوجد صف لـ `Partner B`**).
2. **محرك حساب السعر الفعّال (`EffectivePriceResolver` — دالة نطاقية نقية):**
   - عند الحساب لـ `(فرع حدة, Partner A, برمة لحم بلدي)` داخل نافذة العرض → يطابق العرض ويُنتج: `original_price = "5500.000"`, `effective_price = "4400.000"`, `promotion_id = <uuid>`, `promo_badge = "خصم 20%"`.
   - عند الحساب لـ `(فرع حدة, Partner B, برمة لحم بلدي)` في نفس اللحظة → لا يوجد تطابق في `promotion_integrations` → يُنتج: `original_price = "5500.000"`, `effective_price = "5500.000"`, `promotion_id = null`.
3. **التوليد الانتقائي في الـ Outbox:** تُنشأ مهمة مزامنة `PROMOTION_UPSERT` (أو `PRICE_OVERRIDE_SYNC` حسب قدرات الشريك) لـ **`Partner A` فقط** برقم `sync_version` تصاعدي ومفتاح `idempotency_key`؛ ولا يُرسل أي تعديل سعري لـ `Partner B` (ويبقى سعره الطبيعي `5,500 ر.ي`).
4. **الانتهاء التلقائي (`Promotion Expiration`):** عند بلوغ `ends_at`، يرصد **`PromoLifecycleScheduler`** انتهاء العرض، وينقله ذرياً إلى `EXPIRED` مع إنشاء مهمة `PROMOTION_EXPIRE` لـ `Partner A` فيعود السعر في `Partner A` تلقائياً إلى `5,500 ر.ي` دون تدخل يدوي.

### 7-ب.4 مصفوفة قدرات الشركاء وعقد المحوّل الصادر (`Partner Capability Matrix & Outbound Adapter Contract`)

لا تفترض ORDURA أن جميع شركات التوصيل الحقيقية تملك نفس إمكانيات API؛ لذا تُفصَل القدرات صراحةً لكل شريك في **`PartnerCapabilityProfile`**:

| القدرة (`Capability Flag`) | القيم المدعومة | `Partner A (Sim)` | `Partner B (Sim)` | السلوك عند عدم دعم شركة حقيقية للقدرة |
| :--- | :--- | :---: | :---: | :--- |
| `catalog_sync_mode` | `ITEM_DELTA` \| `FULL_MENU_PUSH` \| `UNSUPPORTED` | `ITEM_DELTA` | `FULL_MENU_PUSH` | إذا `UNSUPPORTED`: يُسجّل `UNSUPPORTED_CAPABILITY` بوضوح في لوحة المزامنة دون فشل زائف أو Retry لا نهائي |
| `supports_price_update` | `bool` | `true` | `true` | إذا `false`: تُتخطى تحديثات السعر وتُظهر الواجهة شارة «تحديث السعر يدوي لدى هذا الشريك» |
| `supports_availability_toggle` | `bool` | `true` | `true` | إذا `false`: يعتمد على إعادة نشر القائمة الكاملة أو إشعار يدوي |
| `promotions_mode` | `NATIVE_PROMO_API` \| `PRICE_OVERRIDE_FALLBACK` \| `UNSUPPORTED` | `NATIVE_PROMO_API` | `PRICE_OVERRIDE_FALLBACK` | في `NATIVE_PROMO_API` يُرسل كائن العرض كاملاً؛ وفي `PRICE_OVERRIDE_FALLBACK` يرسل عامل ORDURA السعر المخفّض عند `starts_at` ويعيد السعر الطبيعي عند `ends_at`؛ وفي `UNSUPPORTED` يُظهر حالة `UNSUPPORTED_CAPABILITY` |
| `supports_scheduled_promos` | `bool` | `true` | `false` | إذا `false`: يتولى `PromoLifecycleScheduler` في ORDURA التنشيط والإنهاء في الموعد بدقة |
| `max_batch_size` | `int` (`1..500`) | `100` | `50` | يقطّع `ordura_worker_sync` التحديثات الجماعية تلقائياً وفق سقف كل شريك |
| `outbound_rate_limit_rpm` | `int` | `120` | `60` | تقييد سرعة الدفع الصادر لكل تكامل لتجنب `429` وحظر حساب المطعم لدى الشريك |
| `supports_reconciliation_pull` | `bool` | `true` | `true` | تفعيل فحص التطابق الدوري (`Reconciliation`) لاكتشاف أي انحراف (`Drift`) وإصلاحه |

**عقد المحوّل الصادر (`BaseOutboundPartnerAdapter` — منفصل تماماً عن `BasePartnerAdapter` الوارد):**
- `capabilities() -> PartnerCapabilityProfile`
- `sync_catalog_items(ctx, batch: list[OutboundCatalogItemDTO], idempotency_key: str) -> OutboundSyncAck`
- `sync_availability(ctx, updates: list[OutboundAvailabilityDTO], idempotency_key: str) -> OutboundSyncAck`
- `sync_promotion(ctx, promo: OutboundPromotionDTO, idempotency_key: str) -> OutboundSyncAck`
- `expire_promotion(ctx, promo_ref: OutboundPromotionExpiryDTO, idempotency_key: str) -> OutboundSyncAck`
- `fetch_remote_catalog_digest(ctx, external_store_id: str) -> RemoteCatalogDigest` *(للمطابقة `Reconciliation`)*

### 7-ب.5 الموثوقية، الترتيب، التحديثات الجماعية، والمطابقة (`Reliability & Scale Mechanics`)

1. **Transactional Outbox & Durable Jobs (`partner_sync_jobs`):** تُكتب المهام داخل نفس معاملة التحديث وتُسحب عبر `ordura_worker_sync` باستخدام `FOR UPDATE SKIP LOCKED` + `attempt_token` CAS fencing + `Heartbeat` + `Reaper` (نفس ثوابت `LK-8` المعتمدة في `ADR-006`).
2. **Idempotency & Safe Retries:** كل مهمة تحمل `idempotency_key` حتمي مشتق من `(tenant_id, integration_id, external_store_id, scope_type, entity_id, target_version)` يُرسل في ترويسة `X-Ordura-Sync-Idempotency-Key`. أخطاء الشبكة و`5xx`/`429` تُعاد بتراجع أسي مع Jitter واحترام `Retry-After` حتى `5` محاولات ثم `FAILED_PERMANENT`؛ أما أخطاء العقد `400`/`422` فتُسجَّل فوراً `FAILED_PERMANENT` دون إغراق الشريك.
3. **Versioning, Ordering & Coalescing:** لكل كيان وقناة عدّاد `sync_version` تصاعدي أحادي الاتجاه (`BIGINT`). يفرض المستقبِل (وتتحقق `partner_sync_entity_states`) عدم تطبيق نسخة قديمة فوق نسخة أحدث (`incoming_version <= last_acked_version` → تجاهل آمن). وعند تعديل نفس الصنف عدة مرات قبل سحب المهمة، تُدمج المهام المنتظرة (`Coalescing`) إلى أحدث `target_version` لتقليل الحمل ومنع السباقات.
4. **معالجة التحديثات الجماعية دون استنزاف قاعدة البيانات (`Bulk Updates Safety`):**
   - تحديث `500` منتج عبر `3` شركاء يُحفظ في معاملة Bulk مُقطَّعة (`Chunked Upsert`) وينشئ سجل دفعة واحد (`sync_batch_id`) مع تقسيم مهام Outbox إلى حزم بحجم `<= max_batch_size` لكل `(integration_id, external_store_id)`.
   - يعمل `ordura_worker_sync` بمحدد توازي (`--concurrency`) ومعدل إرسال لكل شريك (`Per-Integration Pacing`) ومجمع اتصالات منفصل صغير (`pool_size=2..4`) بحيث لا ينافس `ordura_app` أو عمال استيعاب الطلبات.
5. **Reconciliation & Sync Status Visibility:**
   - يحتفظ جدول `partner_sync_entity_states` بـ `(last_desired_version, last_acked_version, last_synced_at, sync_status, last_error_code, last_error_summary)` تحت `ENABLE + FORCE RLS`.
   - تعرض لوحة المطعم حالة المزامنة اللحظية لكل شريك ولكل منتج/عرض (`قيد المزامنة`، `متزامن`، `فشل مؤقت — جاري إعادة المحاولة`، `فشل دائم + سبب واضح + زر إعادة مزامنة`، `غير مدعوم لدى الشريك`)، مع مهمة `Reconciliation` دورية أو يدوية لمقارنة `last_desired_version` مع الحالة الفعلية لدى الشريك وسد أي فجوة.

---

## 8. حدود Analytics وAI لبقية الفريق (`Analytics & AI Integration Boundaries`)

> **إيضاح حوكمي (`CONF-06A` مقابل `CONF-06B` و`SEQ-02` وفق `v1.1.1 §5.2, §8.1–8.2, §13.1`):** فُصل قرار الطباعة والتصدير بصيغة PDF من المتصفح (`CONF-06B: Resolved — Step 4`) عن معمارية التحليلات؛ بينما تظل آلية عزل قراءات التحليلات `OLTP vs OLAP` (`CONF-06A`) والعقد الانتقالي لتمثيل حالة `Handed Over` لمسارَي `Analytics` و`AI` (`SEQ-02`) غير محسومَين (`Unresolved`).

### 8.1 القواعد المعمارية الملزمة لحماية النواة (`Non-Negotiable Boundaries`)

1. **عدم تعطيل مسار الطلبات أو المزامنة أبداً (`Zero Coupling`):** لا يُسمح بأي استدعاء من `intake_service`, `WorkerRuntime`, `order_management_service`, أو `partner_sync_service` إلى Analytics أو AI؛ فشل التحليلات أو AI لا يوقف قبول الطلبات ولا مزامنة الشركاء.
2. **منع الوصول العشوائي لجداول Modules أخرى (`Strict Data Access Contract`):**
   - **المسموح بقراءته (`READ ONLY` فقط):** `orders`, `order_items`, `order_status_history`, `menu_items`, `branches`, `delivery_partners`, `integrations` (ولاحقاً بعد `Migration 007`: قراءة `promotions` و`menu_item_channel_configs` لقياس أثر العروض على المبيعات).
   - **المحظور لمسه من Analytics/AI:** `raw_events`, `processing_jobs`, `job_attempt_history`, `partner_sync_jobs`, `partner_sync_attempts`, `auth_sessions`, `auth_refresh_tokens`, `partner_api_credentials`, `security_audit_logs`, `source_configs`.
3. **عزل المستأجرين الإلزامي (`Strict Multi-Tenant RLS`):** كل استعلام تحليلي وخط تدريب/تنبؤ ينفّذ حصراً تحت `ordura_app` مع `SET LOCAL ordura.is_platform_admin = 'false'` و`SET LOCAL ordura.current_tenant_id` واحترام `assigned_branch_ids` لـ `BRANCH_SUPERVISOR`؛ ويُحظر خلط بيانات المستأجرين في التدريب.
4. **عزل المهام الثقيلة عن المسار المتزامن (`Off-Path Heavy Compute`):**
   - **Analytics (`Phase 4`):** استعلامات SQL مباشرة مفهرسة (`ADR-005`) مع سقف نطاق زمني (`180–365` يوماً)، `statement_timeout <= 5000ms`، وإرجاع `null` عند غياب مراحل زمنية وسيطة.
   - **AI / Forecasting (`Phase 5`):** تنفيذ التدريب الثقيل (`StatsForecast`/`Scikit-learn`) في **Batch/ML Worker مستقل** بحزمة منفصلة عن صورة الـ API الخفيفة لحماية ذاكرة `512MB` في الاستضافة المجانية، مع تقييم `Expanding Rolling-Origin` والتمييز الصريح بين `Rules-First v1` ونماذج التعلّم الآلي.

### 8.2 عقود البيانات والواجهات المقترحة للتحليلات والتنبؤ (`Read Contracts`)

| النطاق | المسارات المقترحة (خاضعة لتسجيل OpenAPI و`check_api_inventory.py`) | الفلاتر الموحّدة الإلزامية | مصدر البيانات المعتمد |
| :--- | :--- | :--- | :--- |
| **ملخص الأداء التنفيذي** | `GET /api/v1/analytics/overview` | `date_from`, `date_to` (TZ-aware), `branch_id` (Anti-Oracle `403`), `source_code` | `orders` (`idx_orders_tenant_branch_placed`) |
| **مقارنة شركات التوصيل والتأخير** | `GET /api/v1/analytics/partners-performance` | نفس الفلاتر الموحّدة | `orders` + `order_status_history` (`idx_osh_order_event_time`) |
| **تحليل الإلغاءات والأسباب** | `GET /api/v1/analytics/cancellations` | نفس الفلاتر الموحّدة | `orders` (`status='CANCELLED'`, `cancelled_at`, `cancel_reason_raw`) |
| **تحليل الأصناف الموحّدة** | `GET /api/v1/analytics/top-items` | نفس الفلاتر + `include_unmapped: bool` | `order_items` + `menu_items` (`idx_order_items_tenant_menu_item`) |
| **التنبؤ والتوصيات (`Phase 5`)** | `GET /api/v1/forecasting/demand`<br>`GET /api/v1/recommendations/promotions` | `branch_id`, `horizon_days` (`7..30`), `menu_item_id` (اختياري) | مخرجات محسوبة مسبقاً (أو `SeasonalNaive(7)` و`Rules-First v1` بقيود زمنية) |

### 8.3 ما يُنفَّذ الآن مقابل ما يحتاج قراراً معمارياً لاحقاً

- **جاهز للتنفيذ الآن (بصفر تغييرات على جداول DB القائمة `001–006`):** مولّد 180 يوماً على `ordura_dev`، مسارات `Analytics` الأربعة (`ADR-005`)، ربط صفحة `/analytics` بـ `ECharts`، والنواة الحسابية لـ `SeasonalNaive(7)` و`Rules-First v1` في `backend/app/ml/`.
- **يحتاج قراراً معمارياً مستقلاً (`DEC-03`):** جداول مخرجات التنبؤ في `Migration 007+`، فصل صورة `ML Worker`، وأي `Materialized Views` (مؤجلة وفق `ADR-005`) أو `OD-05` أو `/unmapped-items`.

---

## 9. خطة النشر المجاني بميزانية `$0` (`Zero-Budget Cloud Deployment Plan`)

### 9.1 الطوبولوجيا العملية بميزانية `$0` (مع حل أزمة `Same-Origin Cookies`)

```mermaid
flowchart TB
    USR["متصفح المطعم / الكاشير / الأدمن"] -->|"HTTPS (Same Origin)"| CF_ORD["Cloudflare Pages: ORDURA SPA + Pages Functions Proxy (/api/*, /health)"]
    CUST["متصفح العميل (Partner A / Partner B)"] -->|"HTTPS"| CF_PRT["Cloudflare Pages: Partner A & Partner B SPAs"]

    CF_ORD -->|"HTTPS Proxy (الحفاظ على Origin + Cookies)"| BE_API["ORDURA FastAPI API Container"]
    CF_PRT -->|"HTTPS"| BFF["Partner Simulator BFF Container"]
    BFF -->|"Inbound Orders: POST /api/v1/ingest/*"| BE_API
    SYNC_W["ORDURA Sync Worker (ordura_worker_sync)"] -->|"Outbound Catalog/Promos Sync"| BFF

    BE_API -->|"Direct TLS (ordura_app)"| NEON[("Neon PostgreSQL — Staging / Prod Branches")]
    WRK["ORDURA Ingestion Worker"] -->|"Direct TLS + Adaptive Poll"| NEON
    SYNC_W -->|"Direct TLS + Adaptive Poll"| NEON
```

> **لماذا Cloudflare Pages Functions Proxy عنصر حاسم؟**
> لأن Backend `v2.3.0` يعتمد كوكي `ordura_refresh_token` (`HttpOnly`, `Host-Only`, `SameSite=Lax`, `Path=/api/v1/auth`) وكوكي `ordura_csrf_token` (`Host-Only`, `Path=/`). تمرير `/api/*` و`/health` عبر **Cloudflare Pages Functions** على نفس نطاق الواجهة (`VITE_API_BASE_URL=""`) يجعل المتصفح يتعامل مع الواجهة والـ API كـ **Same-Origin** فتعمل الجلسات وCSRF بنسبة 100% دون أي تنازل أمني.

### 9.2 تقييم خيارات الاستضافة المجانية وفق متطلبات ORDURA الفعلية

| المكوّن | الخيار المعتمد / المرشّح | التكلفة | الملاءمة الفعلية لمتطلبات ORDURA | القيود الحقيقية وكيفية التعامل معها |
| :--- | :--- | :---: | :--- | :--- |
| **Frontend (ORDURA + Partner A + Partner B)** | **Cloudflare Pages + Pages Functions** | `$0` | **ممتاز (معتمد):** باندويث غير محدود، HTTPS/TLS تلقائي، CDN قريب، Preview URLs لكل PR، وSame-Origin Proxy مجاني. | حد `100,000` طلب/يوم في الخطة المجانية لـ Pages Functions (كافٍ لـ Staging والانطلاقة الأولى؛ يُراقَب مع النمو). |
| **قاعدة البيانات (`PostgreSQL`)** | **Neon PostgreSQL Free** | `$0` | **مناسب مع ضوابط تقنية إلزامية:** يدعم PostgreSQL الحديث، `RLS`, TLS إجباري، وفروع (`Branching`) لفصل Staging وProd. | 1. `neon_superuser` ليس `rolsuper=true` → سكربت Cloud Provisioning مخصص واختبار ميداني للأدوار و`FORCE RLS` على فرع Neon.<br>2. `100 CU-hours/شهر` + `Auto-Suspend` → استخدام `Adaptive Idle Poll` في عمال الاستقبال والمزامنة.<br>3. `PgBouncer (-pooler)` مقابل `Direct Endpoint` → Direct للعمال (`pool_size=2`, `pool_recycle=240`) واختبار Pooler للـ API بـ `statement_cache_size=0`. |
| **Backend API + Workers + Partner BFF (الخيار الأفضل `$0`)** | **Oracle Cloud (OCI) Always Free VM** (`ARM Ampere A1` / `AMD Micro` + Docker Compose) | `$0` | **الأفضل تشغيلياً بـ `$0`:** دائم التشغيل `24/7` (لا ينام)، يشغّل API + Ingestion Worker + Sync Worker + Partner BFF دون تعارض وذاكرة كافية لـ `Argon2id (64 MiB)`. | يتطلب بطاقة بنكية للتحقق فقط (بلا رسوم)؛ توفر سعة ARM يتفاوت حسب المنطقة. |
| **Backend API + Worker (بديل فوري لـ Staging/Demo فقط)** | **Render Free** أو **Koyeb Free** | `$0` | **مقبول لـ Staging/Demo المؤقت فقط، غير صالح لـ Production:** `Render Free` ينام بعد 15 دقيقة خمول ولا يوفر Background Worker مجانياً؛ `Koyeb Free` حاوية واحدة `512 MB RAM`. | يُستخدم فقط لبيئة عرض مؤقتة مع تنويه صريح، دون تحميل مكتبات ML الثقيلة على نفس الحاوية. |

### 9.3 فصل البيئات، إدارة الأسرار، وحماية عدم نشر `Mock` وقابلية الانتقال

- **فصل البيئات الثلاث (`Local` / `Staging` / `Production`):** قواعد وبيانات وأسرار مستقلة تماماً؛ `Mock Mode` محظور نشره كنظام حقيقي (`VITE_DATA_MODE=live` إلزامي في الإنتاج، و`ALLOW_DEV_MOCK_PARTNER_AUTH=false` مفروض fail-closed في `config.py`).
- **الأسرار وHTTPS وCORS والترويسات:** جميع الـ DSNs و`SECRET_KEY` و`JWT_SECRET_KEY` و`PARTNER_KEY_PEPPER_V1` ومفاتيح الشركاء (`>= 32` محرفاً) في Secrets Vault فقط؛ `HTTPS Full (Strict)`؛ `CORS_ORIGINS` صريح بلا `*`؛ وترويسات `HSTS`, `CSP`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`.
- **قابلية الانتقال بلا إعادة كتابة:** صور Docker قياسية (`Dockerfile.api`, `Dockerfile.worker`, `Dockerfile.sync_worker`, `Dockerfile.partner_sim`) + PostgreSQL قياسية → الانتقال لاحقاً إلى VPS أو Managed Cloud يتم بتغيير DNS وEnv Vars فقط.

---

## 10. خطة التوسع والأمان والتوافق المستقبلي (`Scalability, Security & Future-Proofing`)

### 10.1 مراجعة قابلية التوسع وتحمّل زيادة الطلبات (`Inbound Orders + Outbound Partner Sync`)

| المحور | الحالة الحالية في التصميم | ما يلزم تحسينه لتحمّل زيادة الطلبات |
| :--- | :--- | :--- |
| **توازي الطلبات الواردة المستقلة** | `FOR UPDATE SKIP LOCKED` في `TC` + قفل `L1` على مستوى الطلب الواحد (`ordering_key`). الطلبات المختلفة لا تحجب بعضها. | دعم `--concurrency K` داخل العامل + تشغيل عدة عمليات Worker مع `--no-maintenance` للعمال الإضافيين. |
| **ترتيب `Parse`/`Apply` و`Outbound Sync`** | `Inbound`: مضمون عبر `TP → APPLY_EVENT`، `L1`، `WAITING_FOR_ORDER`، و`Freshness Tree`. `Outbound`: مُصمَّم عبر `sync_version` التصاعدي و`Coalescing`. | الحفاظ على `LK-8` دون تخفيف، وفرض فحص `incoming_version <= last_acked_version` في كل Partner Sync Receiver. |
| **Durable Jobs, Idempotency & Retries** | `Inbound`: `IDM-1..8` + Backoff ثابت `(60, 300, 1800, 7200)s`. `Outbound`: `Transactional Outbox` + `X-Ordura-Sync-Idempotency-Key` + Backoff + Jitter + احترام `Retry-After`. | إضافة أدوات/لوحة إعادة معالجة `NEEDS_REVIEW` و`FAILED_PERMANENT` وتنبيهات على تراكم الإخفاقات. |
| **Database Connection Pooling** | قيم ثابتة في `database.py` (حتى `81` اتصالاً لـ 1 API + 1 Worker) بلا `pool_recycle`. | جعل `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE_SECONDS`, `DB_POOL_TIMEOUT` مضبوطة بيئياً مع Pool صغير ومعزول لـ `ordura_worker_sync`. |
| **Queue Backlog Monitoring** | غير موجود حالياً. | مؤشرات مراقبة داخلية محمية لعمق وأعمار طابورَي `processing_jobs` (الوارد) و`partner_sync_jobs` (الصادر) وحالات `NEEDS_REVIEW`/`FAILED_PERMANENT`. |
| **التحديثات الجماعية وفصل أعباء AI/Analytics** | لم تُختبر بعد. | تقطيع التحديثات الجماعية (`Bulk Chunking` وفق `max_batch_size`) + `Per-Integration Rate Pacing`، وفصل تدريب AI في حاوية مستقلة و`statement_timeout <= 5s` للتحليلات. |
| **Load & Stress Testing** | لم يُجرَ اختبار حمل بعد؛ **لا يُدّعى أي رقم سعة (`RPS` / `Orders/min`) قبل القياس الفعلي.** | حزمة `k6`/`Locust` في `tests/load/` لقياس: (1) استيعاب دفعات Partner A/B، (2) `Duplicate Storm` (`0` تكرار)، (3) `Out-of-Order Storm`، (4) **تحديث جماعي لـ 500 منتج وعرض عبر قناتين بالتزامن مع استقبال الطلبات** (`0` Deadlocks، `0` حجب لـ Intake، `0` تسرب RLS). |

### 10.2 الفحص الأمني الموجّه للنشر (`Deployment-Focused Security Checklist`)

| المحور الأمني | الحالة الفعلية المرصودة | الإجراء المطلوب قبل النشر (`Staging / Prod`) |
| :--- | :--- | :--- |
| **API Keys & Secrets** | لا أسرار حقيقية في Git؛ `validate_production_secret` يرفض الافتراضيات والقصيرة (`< 32`). | أسرار مستقلة لكل بيئة؛ إبقاء `demo_accounts.local.md` خارج Git؛ إعادة المستودع إلى `Private`؛ وتشفير أسرار الشركاء الصادرة/الواردة بـ `AES-256-GCM` عند تفعيل `OD-07`. |
| **Authentication & Authorization** | `Argon2id` async، JWT بالذاكرة، `HttpOnly` Refresh rotation + reuse detection، `Double-Submit CSRF`، وDB-authoritative RBAC. | اختبار دورة الجلسة عبر Cloudflare Same-Origin Proxy؛ وقصر كتابة الكتالوج والعروض وإطلاق المزامنة على `RESTAURANT_ADMIN` (وقراءة فقط لـ `BRANCH_SUPERVISOR` مع حجب `PLATFORM_SUPER_ADMIN`). |
| **Tenant Isolation & RLS** | `ENABLE + FORCE RLS` على `24` جدولاً، `F-14` بلا `SET ROLE`، و`T45`. | التحقق الميداني على `Neon PostgreSQL` وتطبيق نفس صرامة `FORCE RLS` و`Composite FKs` على كل جداول `Migration 007` الجديدة ودور `ordura_worker_sync`. |
| **Rate Limiting** | محلي بالذاكرة على `/auth/login`, `/auth/refresh`, `/ingest/*` فقط. | تفعيل **Cloudflare WAF & Edge Rate Limiting** على `/api/*`؛ وضبط `TRUSTED_PROXY_IPS` بدقة. |
| **Input Validation & XSS** | Pydantic `extra="forbid"`، حدود حجم/عمق JSON، SQL مرقّم، و`0` منافذ XSS في Frontend. | فرض `CSP` صارمة في Cloudflare `_headers` والتحقق الصارم من مبالغ `NUMERIC(14,3)` ونطاقات التواريخ في العروض. |
| **CORS & Security Headers** | `CORS_ORIGINS` صارم بلا `*`؛ لكن Security Headers غائبة. | إضافة Security Headers Middleware في `main.py` و`frontend/public/_headers`. |
| **Production Configuration** | `/docs`/`/redoc`/`/openapi.json` مفتوحة و`/health` يكشف تفاصيل `FAIL-CLOSED`. | تعطيل التوثيق التفاعلي عند `ENVIRONMENT == "production"` فقط وتعقيم رد `/health` العام في الإنتاج. |
| **Dependencies & Git Hygiene** | `frontend`: `0` ثغرات (`npm audit`)؛ `backend`: `requirements.txt` غير مقفل وبلا `pip-audit` في CI؛ المستودع `Public` مؤقتاً. | قفل التبعيات، إضافة `pip-audit` و`npm audit` في CI، وإعادة المستودع لـ `Private`. |

### 10.3 آلية إضافة الميزات مستقبلاً بأمان (`Future-Proof Evolution Governance`)

1. **Backward Compatibility:** إضافات DTOs اختيارية (`Additive-Only`)؛ الحفاظ على `NUMERIC(14,3)` كنصوص ثابتة وتواريخ `UTC`؛ أي كسر عقدي ينتقل لإصدار مسار `/api/v2`.
2. **API Contract Governance:** تحديث `docs/api/phase2_backend_api_contract.md` → اجتياز `scripts/check_api_inventory.py` → تصدير `frontend/openapi/ordura_api_vX.Y.Z.json` → `npm run generate:types`.
3. **Database Migration Safety:** نمط `Expand → Backfill → Validate → Contract` خطي عبر `ordura_migrator` فقط مع `downgrade()` مختبرة، و`CREATE INDEX CONCURRENTLY` عند اللزوم، وحظر `alembic merge heads` غير المصرّح به.
4. **Feature Flags:** مفاتيح تفعيل مغلقة الفشل افتراضياً (`ENABLE_CATALOG_PARTNER_SYNC`, `ENABLE_PROMOTIONS_ENGINE`, `ENABLE_ANALYTICS_API`, `ENABLE_FORECASTING_API`).
5. **Regression & Contract Tests:** توسيع GitHub Actions CI ليشمل: `run_offline_tests.py` + `check_api_inventory.py` + `frontend` (`typecheck`, `vitest`, `live build fail-closed`) + `partner_apps` (`typecheck`, `vitest`, `build`) + `pip-audit`/`npm audit`، وبوابة `Live PostgreSQL` لأي ترحيل.
6. **Rollback Strategy:** استعادة ذرية فورية في Cloudflare Pages، وسوم صور Docker ثابتة (`git-sha`) للـ API والعمال، ترحيلات `Expand-First` متوافقة مع الإصدار السابق، ونقطة استعادة `Neon PITR` قبل كل ترحيل سحابي.

---

## 11. معايير الاكتمال لكل مسار (`Definition of Done — DoD`)

| المسار | معايير الاكتمال القابلة للتحقق (`Binary Exit Criteria`) |
| :---: | :--- |
| **`WS-1` الهوية وFrontend Live** | • تطبيق لوحة ORDURA الأصلية (`#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316`, `#F4F7F9`, `#FFFFFF`, `#E5E7EB`, `#64748B`) وشعار ORDURA الأصلي وخطوط IBM Plex المحلية.<br>• اجتياز `typecheck` + `Vitest (100% PASS)` شاملة اختبارات WCAG 2.1 AA (`Light/Dark`) + `Live Build` بصفر تسرب `Mock` + تحقق `Live Backend Integration` ودمج PR إلى `main`. |
| **`WS-2` Partner Apps والتكامل** | • تطبيقان يعملان من Codebase واحد بهويتين مستقلتين ومحتوى يمني (`YER`, `Asia/Aden`) مع تنويه المحاكاة.<br>• نجاح مسار الطلب العكسي `Partner App → BFF → ORDURA → Restaurant Dashboard` مع إثبات `IDM-5` للتكرار و`429/503` Retry و`WAITING_FOR_ORDER`.<br>• نجاح مستقبلات المزامنة الواردة في BFF مع إثبات أن عرضاً موجهاً لـ `Partner A` فقط يظهر بخصمه في `Partner A` بينما يحتفظ `Partner B` بسعره الطبيعي، ويعود السعر طبيعياً عند انتهاء العرض. |
| **`WS-3` Catalog, Promotions & Partner Sync** | • اعتماد `ADR-007` و`Migration 007` وعقد OpenAPI `v2.4.0` دون تعديل الأصول المجمّدة بصمت.<br>• قدرة صاحب المطعم من واجهة ORDURA على إدارة المنتجات والأسعار والأوصاف والتوفر حسب الفرع والقناة، والنشر لجميع الشركاء أو شركاء محددين، وإنشاء عروض موجهة بفترة زمنية.<br>• نجاح المسار الكامل `Restaurant Dashboard → ORDURA → Outbox/Sync Worker → Partner A/B App` مع إثبات: عزل عرض Partner A عن Partner B، انتهاء العرض تلقائياً، عدم حجب عمليات المطعم أو استقبال الطلبات عند تعطل شريك، `Idempotency` + `Versioning` + `Reconciliation`، وعرض حالة المزامنة لكل شريك. |
| **`WS-4` Analytics وAI** | • `0` تعديلات أو اعتماديات داخل مسار Ingestion أو Order Core أو Partner Sync؛ فشل Analytics/AI لا يوقف الطلبات أو المزامنة.<br>• اجتياز اختبارات عزل `RLS` لـ `Tenant A` vs `Tenant B` و`BRANCH_SUPERVISOR` + تشغيل `/analytics` و`/forecasting` مع تمييز صريح للبيانات الاصطناعية و`Rules-First v1`. |
| **`WS-5` الأمان والتحصين** | • تفعيل Security Headers، تعطيل `/docs` وتعقيم `/health` في الإنتاج، قفل تبعيات Python، `0` ثغرات حرجة/عالية في `pip-audit`/`npm audit`، إعادة المستودع لـ `Private`، وحسم `OD-07` قبل `Production`. |
| **`WS-6` التوسع والأداء** | • ضبط `DB_POOL_*` و`pool_recycle`، `--concurrency` و`Adaptive Idle Poll` لعمال الاستقبال والمزامنة، ومؤشرات مراقبة الطابورين.<br>• تقرير اختبارات `k6`/`Locust` بأرقام فعلية مقاسة لكل من عاصفة الطلبات الواردة والتحديث الجماعي للكتالوج والعروض (`0` Duplicates، `0` Deadlocks، `0` RLS Leaks). |
| **`WS-7` النشر المجاني** | • تشغيل `ORDURA SPA` و`Partner A/B` على Cloudflare Pages مع Same-Origin Proxy Functions، ونجاح Provisioning الأدوار و`FORCE RLS` على `Neon PostgreSQL` ضمن حصة `$0`، وفصل كامل للبيئات مع إثبات Rollback وE2E حي على الإنترنت. |

---

## 12. القرارات التي تحتاج موافقة صاحب المشروع فقط (`Owner Decisions Required`)

| الرمز | القرار المطلوب | الخيارات المطروحة والأثر | التوصية الهندسية |
| :---: | :--- | :--- | :--- |
| **`DEC-01`** | **آلية تحديث حالة الطلب بين المطعم وتطبيق الشركة (`ADR-001` vs تجربة تفاعلية)** | • **خيار 1 (بلا تعديل `ADR-001`):** التحديث من لوحة الشريك المحاكى فقط → Webhook إلى ORDURA.<br>• **خيار 2 (توسعة عقدية تحفظ `ADR-001`):** إضافة `Outbound Partner Action Bridge` يرسل طلب «قبول/تحضير/جاهز» من لوحة المطعم إلى الشريك المحاكى ليعيد التأكيد عبر Webhook (`origin = SOURCE`).<br>• **خيار 3:** تعديل `ADR-001` لتفعيل `origin = STAFF` مباشرة. | **خيار 2** (تجربة منتج كاملة مع الحفاظ التام على `ADR-001` ونزاهة خط الـ Ingestion). |
| **`DEC-02`** | **بروتوكول مصادقة Webhooks السحابي (`OD-07`)** | • **خيار 1 (شرط Production):** تصميم وتنفيذ `OD-07` (HMAC رسمي + تشفير `AES-256-GCM` في `integration_credentials` ضمن `Migration 007`).<br>• **خيار 2 (مؤقت لـ Staging فقط):** تشغيل Staging بـ `ENVIRONMENT="development"` مقفل بـ Cloudflare Access لتجربة المحاكيات حتى اكتمال `OD-07`. | **خيار 2** لـ `Staging` فوراً **بالتوازي** مع تنفيذ **خيار 1 (`OD-07`)** كشرط إلزامي لـ `Production`. |
| **`DEC-03`** | **جداول مخرجات AI/ML وفصل حاوية `ML Worker`** | اعتماد ضم جداول `demand_forecasts` / `ml_model_runs` في ترحيل لاحق (`Migration 008` أو ضمن `007`) وفصل مكتبات `Pandas/StatsForecast/Scikit-learn` في حاوية `ML Worker` مستقلة عن صورة API (`512MB`). | فصل حزمة وحاوية `ML Worker` إلزامياً، وإبقاء ترحيل جداول ML منفصلاً (`Migration 008`) بعد إغلاق `Phase 4 Analytics`. |
| **`DEC-04`** | **اختيار مزوّد استضافة Backend + Workers المجاني (`$0`)** | • **خيار 1:** تفعيل **Oracle Cloud Always Free VM** لتشغيل Docker Compose (`API + Ingestion Worker + Sync Worker + Partner BFF`) بشكل دائم `24/7`.<br>• **خيار 2:** **Koyeb / Render Free** لـ `Staging` المؤقت فقط (قيود الخمول والذاكرة `512 MB`). | **خيار 1 (`OCI Always Free`)** إذا توفّر التفعيل؛ وإلا **خيار 2 لـ `Staging`** مع جاهزية Docker للانتقال الفوري. |
| **`DEC-05`** | **خصوصية المستودع والتوسع التجاري اللاحق (`CASHIER` / إدارة المستأجرين)** | إعادة مستودع GitHub من `Public` إلى `Private` فوراً، وتأجيل دور `CASHIER` المستقل وبوابة `Platform Admin` الكاملة وأي فوترة/اشتراكات لما بعد إغلاق `Waves 1–3`. | إعادة المستودع إلى `Private` فوراً وإبقاء الحدود الحالية طوال `Waves 1–3`. |
| **`DEC-06`** | **اعتماد `ADR-007` وتصميم `Migration 007` وعقد OpenAPI `v2.4.0` لمسار `Centralized Catalog, Promotions & Partner Synchronization`** | يتطلب تنفيذ `WS-3` في Backend/DB ثلاثة اعتمادات صريحة:<br>1. **`ADR-007`:** تعديل مضبوط على `ADR-001` يجيز لـ ORDURA إدارة ونشر الكتالوج والأسعار والتوفر والعروض الموجهة إلى الشركاء (عبر `Partner Capability Matrix` و`Outbound Sync`) مع الإبقاء التام على حدود `Order Core` (لا إدارة سائقين/GPS ولا تعديل فواتير تاريخية).<br>2. **`Migration 007` (خطية عبر `ordura_migrator`):** توسيع `menu_items` (`description_ar/en`, `base_price`, `currency`, `catalog_version`) + إنشاء `menu_item_channel_configs` + `promotions` + `promotion_items/branches/integrations` + `partner_sync_jobs/attempts/entity_states/capabilities` + `integration_credentials` (مع `DEC-02`) + الدور الأقل امتيازاً `ordura_worker_sync` تحت `ENABLE + FORCE RLS`.<br>3. **توسعة OpenAPI `v2.3.0 → v2.4.0`:** إضافة مسارات إدارة التسعير/التوفر بالقناة، العروض الموجهة، حالة المزامنة وإعادة المحاولة، وتحديث `scripts/check_api_inventory.py`. | **الاعتماد الموحّد لـ `ADR-007` + تصميم `Migration 007` + OpenAPI `v2.4.0`** كحزمة معمارية واحدة قبل كتابة أي DDL أو تعديل `backend/` (في حين تبدأ `WS-1A` و`WS-2A/2B` فوراً الآن بلا انتظار). |

> **إيضاح حوكمي (`Baseline v1.1.1 §13.1`) على جدول القرارات التاريخي أعلاه:**
> - يظل كلٌّ من **`DEC-01` (`CONF-02 / CONF-03` — آلة حالات دورة الطلب وإدارة الحالة الصادرة)** و**`DEC-05` (`CONF-05` — دور `CASHIER` المستقل والصلاحيات الديناميكية `Toggle Permissions`)** **غير محسومَين (`Unresolved`)** بانتظار حوكمة `Step 3` و`Step 4` على التوالي؛ ولا تُعامَل التوصيات الهندسية التاريخية الواردة أعلاه على أنها قرارات نافذة.
> - أي قرار معماري جديد مشار إليه تاريخياً أعلاه سيصدر بوصفه **قراراً معمارياً تسلسلياً جديداً** يُحدَّد رقمه بعد التحقق من مجلد `docs/decisions/` عند إعداد طلب الدمج، مع بقاء جميع الأصول المجمدة الـ `21` دون أي مساس.
