# وثيقة الحالة الفعلية لمشروع ORDURA (Project Status)
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **تقرير الحالة الهندسية والتشغيلية المحدثة**\
> **تاريخ التحديث الأخير:** 2027-01-01. تصف الوثيقة ما هو مدمج في `main` فقط. لأحدث `Commit` راجع Git.

> [!NOTE]
> **كيف تُقرأ:** الحالة الراهنة في القسمين `1` و`5-F`. ما بينهما وما بعدهما (`1-A` إلى `5-E` و`7` و`8`) سجل تاريخي لكل مرحلة وقت إغلاقها، وأرقامه صحيحة لتاريخه فقط. الأدلة وأوامر إعادتها في [final_evidence.md](./final_evidence.md).

---

## 1. الحالة الراهنة

| المؤشر | القيمة |
| :--- | :--- |
| المنصة | منشورة وتعمل: API وعماله على Render، والواجهة على Vercel، وقاعدة PostgreSQL 17 على Supabase |
| تطبيقا التوصيل | وصّلي ولقمة، تطبيقان تجريبيان في مستودع `Ordura-Partners`، منشوران ومتصلان بالمنصة في الاتجاهين |
| عقد الـ API | الإصدار `2.4.0`: `operational=2`، `functional=84`، `openapi_total=86`، و152 مخططاً. [العقد](../api/phase2_backend_api_contract.md)، و[ملف OpenAPI](../../frontend/openapi/ordura_api_v2.4.0.json) |
| قاعدة البيانات | الترحيلات 001 إلى 017، آخرها `a3b45f661717`. 50 جدولاً تطبيقياً، كلها `ENABLE + FORCE RLS`. الترحيلات 001 إلى 006 وحدها مجمدة |
| القرارات المعمارية | `ADR-001` إلى `ADR-008` |
| الاختبارات الآلية | تعمل مع كل طلب دمج في المستودعين، وأعدادها في [final_evidence.md](./final_evidence.md) |
| سجل المبيعات | محاكاة لمدة 180 يوماً وليس مبيعات فعلية. موثق في الـ Backend، ومخفي في الواجهات بقرار صاحب المشروع. [التفاصيل](../development/sanaa_operations_simulation.md) |

---

## 1-A. بطاقة الحالة عند إغلاق تجهيز المرحلة 3 (سجل تاريخي حتى 2026-12-26)

| المؤشر | القيمة الفعلية | الحالة (Status) |
| :--- | :--- | :---: |
| **المرحلة الحالية** | **`Phase 3 Backend Prep`: `COMPLETED — APPROVED — VERIFIED & MERGED IN MAIN`** (**PR #7** @ `e51592c`، **PR #8** @ `9e347f8`، **PR #9** @ `8066ca7`) · **`Offline Reproducibility, Documentation Alignment & Offline CI`: `MERGED IN MAIN`** (**PR #11** @ `02546f2`، **PR #12** @ `b0d3396`) · **`Merged-Only SSOT Documentation Governance`: `MERGED IN MAIN`** (**PR #13** @ `b85c77a`) · **`Phase 3 Frontend Baseline — Arabic RTL SPA`: `MERGED IN MAIN`** عبر **PR #14** @ `6a46802` (تطبيق `React 19 + TypeScript + Vite`، وسير عمل `.github/workflows/frontend_ci.yml`، وتوكنات التصميم المنفّذة حالياً في الكود `currently implemented design tokens` في `frontend/src/styles/tokens.css`: `#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316` — موثّقة بوصفها الحالة المنفّذة حالياً في الشيفرة وليست هوية نهائية مجمدة)، ثم **PR #16** @ `dc7fcdd` (`DEF-TEST-01`)، و**PR #17** @ `ddc8539` (`Logout 401 Race`؛ إجمالي **`203` اختبارات `Vitest`** عبر `26` ملفاً) · **`Step 1 (Frontend Re-verification & Live Integration)`: `CLOSED WITH DOCUMENTED EXCEPTION`** (انظر القسم `5-D`) · **مرجع المتطلبات المعتمد والانتقال التخطيطي:** اعتماد [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) والدخول في نطاق **`Step 2 — Partner Simulator Contracts & Capability Verification`** (`P2-0A`, `S2-1`..`S2-4`) دون تعديل `backend/` أو `REV_006`. *لا تمنح الجاهزية التقنية أو دمج أي PR تفويضاً تلقائياً لبدء شريحة أو مرحلة لاحقة.* | `Backend Prep, Offline CI, SSOT Governance & Frontend SPA Merged · Step 1 Closed (With Exception) · Step 2 Scoped` |
| **المستودع الرسمي على GitHub (`origin/main`)** | `https://github.com/Abdulrahman-Alsaqqaf/Ordura.git` — **يُرجع إلى سجل `Git` و`GitHub` مباشرةً لمعرفة أحدث `Commit SHA` على `origin/main`** (دون تثبيت `SHA` متغيّر في الوثائق النشطة). سجل المعالم التاريخية المدمجة الموثّقة: **PR #17** (`ddc8539` — منع سباق `401` وإعادة الجلب عند تسجيل الخروج)، **PR #16** (`dc7fcdd` — استقرار اختبار `DEF-TEST-01`)، **PR #14** (`6a46802` — دمج `Frontend SPA` و`Frontend CI` ووثائق التخطيط)، **PR #13** (`b85c77a` — حوكمة `Merged-Only SSOT`)، **PR #12** (`b0d3396` — مواءمة الوثائق و`Offline CI` وقالب PR)، **PR #11** (`02546f2`)، **PR #10** (`658189f` — `Frontend Foundation Handoff v1.1`)، **PR #9** (`8066ca7`)، **PR #8** (`9e347f8`)، **PR #7** (`e51592c`)، **PR #6** (`1745062`)، **PR #5** (`d93f8bd`)، **PR #4** (`c5f71fd`)، **PR #3** (`802df15`)، **PR #2** (`e7278b9`)، و**PR #1** (`5c0cac87`) | `Merged-Only SSOT (See Git/GitHub for HEAD SHA)` |
| **ظهور المستودع (`Repository Visibility`)** | `Public — temporary administrative state; owner action pending to restore Private.` (شأن إداري مستقل لدى مالك المستودع لا يمنع إتمام وإغلاق تسليم المستودع) | `Public (Temporary Administrative State)` |
| **المرحلة السابقة** | **Phase 1 – Database Foundation** (تأسيس قاعدة البيانات والأدوار والعزل وحراس `F-08..F-14`) | `Completed (Approved)` |
| **حالة معايير القبول (`AC-DB-01 .. AC-DB-12`)** | جميع المعايير الاثني عشر ومعايير `F-14` مستوفاة ومثبتة بأدلة مصدرية واختبارية | `Implemented (Verified)` |
| **حزمة اختبارات `Offline` المعتمدة وCI (`PR #11` / `PR #12`)** | المشغّل الموحّد الوحيد المعتمد [`scripts/run_offline_tests.py`](../../scripts/run_offline_tests.py) (`python scripts/run_offline_tests.py`): **`200` دالة اختبار أساسية** (`EXPLICIT_OFFLINE_TESTS_BY_PATH`) تنتج **`252` حالة `pytest`** بسبب التوسيع المعلمي (`parametrization`)، بصفر اتصال PostgreSQL، ودون `.env`/DSNs، وببقاء `app_engine_initialized=False` مع فحص `21/21` بصمة `SHA-256` وحراس التوثيق. ويعمل آلياً مع `scripts/check_api_inventory.py` على كل PR ودفع إلى `main` عبر [`.github/workflows/offline_ci.yml`](../../.github/workflows/offline_ci.yml) (**PR #12**). *(اختبارات `Live` الـ `98` و`PoC` الـ `9` منفصلة تماماً ولا تدخل في Offline CI.)* | `Implemented & Verified (200 base / 252 cases + CI)` |
| **الواجهة الأمامية العربية SPA وFrontend CI (`PR #10`، `PR #14`، `PR #16`، `PR #17`)** | [`frontend/README.md`](../../frontend/README.md) · [`frontend/frontend_status_report.md`](../../frontend/frontend_status_report.md) · [`frontend/openapi/ordura_api_v2.3.0.json`](../../frontend/openapi/ordura_api_v2.3.0.json) · [`.github/workflows/frontend_ci.yml`](../../.github/workflows/frontend_ci.yml) — دُمج تطبيق `React 19 + TypeScript + Vite` العربي `RTL` بالكامل في `main` (**PR #14** @ `6a46802`، تلاه **PR #16** @ `dc7fcdd` و**PR #17** @ `ddc8539`) مع فحص `Frontend CI` الآلي (`npm ci` بتدقيقه التلقائي أثناء التثبيت + `TypeScript` + **`203` اختبارات `Vitest`** عبر `26` ملفاً + بناء الإنتاج `Live Mode` فقط؛ بينما حُقّق بناء `Mock` وحراس `Fail-Closed` محلياً)، وتوكنات التصميم المنفّذة حالياً في الكود (`currently implemented design tokens` في `frontend/src/styles/tokens.css`: `#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316`). وأُغلق **`Step 1 (Frontend Re-verification & Live Integration)`** بالحالة **`CLOSED WITH DOCUMENTED EXCEPTION`**: نجح التكامل الحي مقابل `ordura_dev:5432` عبر `Vite Proxy` لمسارات `Auth/CSRF/Refresh/Logout` و`RLS` عبر الـ API و`Orders` و`Catalog` دون تعديل بيانات القاعدة، باستثناء وحيد معتمد هو عدم تشغيل `alembic current` / الفحص المباشر لـ `alembic_version.version_num` على `ordura_dev:5432` لعدم توفر اعتماد صالح لـ `ordura_migrator`؛ بينما اجتازت البيئة المعزولة `15432 / ordura_step1_verify` بصورة مستقلة فحصَي `alembic current` و`alembic check` عند `b2c3d4e5f606 (head)` وعزل `RLS` متعدد المستأجرين والتحقق الحي للواجهة عبر Chrome المعزول. | `SPA & Frontend CI Merged (203 Vitest + Live Build) · Step 1 Closed With Exception` |
| **خادم الـ API ومسار اتصال التطبيق (`F-14`)** | الجرد الموحّد في [`docs/api/phase2_backend_api_contract.md`](../api/phase2_backend_api_contract.md) (`v2.3.0` بعد دمج **PR #7**): **`21` عملية OpenAPI `3.1.0`** (**`2`** مساري صحة تشغيلية `/health`, `/api/v1/health` + **`19`** مسار أعمال وظيفي تشمل `/api/v1/auth/{login,refresh,logout,me}` مع `tenant_name`، و`/api/v1/ingest/*`، و`/api/v1/branches`، و`/api/v1/integrations/active`، و`/api/v1/orders*`، ومسارات الكتالوج الثمانية `/api/v1/catalog/{items*,stores,mappings*}` دون `/unmapped-items` ودون `DELETE`) + **`4`** مسارات توثيق FastAPI منفصلة، محروسة بـ `APP_DATABASE_URL` المباشر (`ordura_app`) دون fallback ودون `SET LOCAL ROLE` ومُتحقق منها آلياً عبر `python scripts/check_api_inventory.py` | `Implemented & Merged (PR #7 · 21 OpenAPI)` |
| **قاعدة الاختبار المعزولة (`127.0.0.1:15432 / ordura_test`)** | في ختام `Phase 2 Slice 6` أُثبتت الحالة النظيفة `Final Clean Restore REV_004` (`9c0d1e2f3a04`، `20` جدولاً فارغاً) وإيقاف الخادم (`Stage 6-B-3 v2`)؛ ولاحقاً ضمن `Pre-Phase 3 Gate` يوثّق تقرير **Slice 2** الترقية الحية على `ordura_test @ 127.0.0.1:15432` من `REV_005` إلى `REV_006`، ونجاح `alembic current` و`alembic check`، بالإضافة إلى اختبارات التراجع وإعادة الترقية؛ **الحالة الراهنة بعد بوابة `Phase 3 B2` (2026-12-18):** أُعيد إنشاء `ordura_test` من القالب `ordura_test_rev006_template` وهي نظيفة على `REV_006` (`24` جدولاً تطبيقياً فارغاً)، القالب دون تغيير، PostgreSQL المعزول متوقف والمنفذ `15432` محرّر (انظر `5-C`) | `Verified (Clean REV_006 — B2 PASS)` |
| **الجداول المطبّقة على `ordura_test`** | خط أساس `Phase 2` الموثّق في `REV_004` ضمّ **`20` جدولاً تطبيقياً** (`18` من Phase 1 + `order_content_revisions` + `order_content_revision_items`) إضافةً إلى `alembic_version`، وتوسّع في `Pre-Phase 3 Gate` عبر `Migration 005` (`menu_items`, `partner_menu_item_mappings`) و`Migration 006` (`auth_sessions`, `auth_refresh_tokens`) وأصبح إجمالي الجداول التطبيقية على `REV_006` في `ordura_test` بعد بوابة `B2`: **`24`** جدولاً (`20` + `2` + `2`) | `Implemented (Migrated)` |
| **سياسات العزل (`RLS`) والأدوار** | `ENABLE + FORCE RLS` على الجداول التطبيقية، وتجميد `partner_api_credentials` (`0` سياسات، `GRANT = NONE`)، وتدقيق `65/65` سياسة RLS بالخصائص الخمس في `Stage 6-B-0` (`REV_004` بـ `7` أدوار)، ومع إضافة `ordura_definer_auth` في `Migration 006` أُثبتت الأدوار الثمانية (`8` أدوار) حياً على `ordura_dev @ 127.0.0.1:5432` ضمن ملحق التحقق الحي لـ **Slice 3** | `Implemented (Verified)` |
| **ترحيلات Alembic (Migrations)** | السلسلة الخطية المجمدة `001 (314d8a6057e6) → 002 (7a8b9c0d1e02) → 003 (8b9c0d1e2f03) → 004 (9c0d1e2f3a04) → 005 (a1b2c3d4e505) → 006 (b2c3d4e5f606)` بحارس `ordura_migrator` (`F-08`/`F-09`)؛ التحقق الحي لـ `001–004` موثّق سابقاً على `ordura_test`، والتحقق الحي لـ `005–006` موثّق ومكتمل على البيئتين بشكل منفصل: على `ordura_test @ 127.0.0.1:15432` (تقرير Slice 2: ترقية حية `REV_005 → REV_006` و`alembic current`/`alembic check` واختبارات التراجع وإعادة الترقية) وعلى `ordura_dev @ 127.0.0.1:5432` (ملحق Slice 3: Bootstrap حتى `REV_006`، التحقق من الأدوار الثمانية، و`alembic check`) | `001–006 Live Verified (Documented)` — مع التمييز: ملفات `005–006` في المصدر · مطبقة على القالب `REV_006` المعزول · `ordura_test` أُعيد إنشاؤها منه وهي `REV_006` (`B2`)؛ لا `Migration 007` في خط الأساس، ولا يُستنتج من أدلة `ordura_test:15432` أي تطبيق على `ordura_dev:5432` |
| **حالة Phase 2 (`Slice 1–6`)** | Slice 1: `0ca8f06` (`ef6fc84`) · Slice 2: `8106878` (`9c65b3f`) · Slice 3: `7346901` (`528908e`) · Slice 4: `cfd6283` (`cfa1bdd`) · Slice 5: `c223705` (`03b558d`) · Slice 6: `b1264fb` (`45a9902`) — مدموجة رسمياً في `origin/main @ 5c0cac87` (انظر القسم `5-A`) | `Completed & Integrated (PR #1)` |
| **اختبارات Slice 4** | Offline `184/184` (مصفوفة الانحدار الكاملة) · Live `6/6` · `I2 Live Rollback Probe` ناجح في `TP`/`TF`/`Reaper` · الثوابت `I1/I2/I3/I5` دون مخالفات | `Implemented (Passing)` |
| **اختبارات Slice 5** | Offline `202/202` (`150` دالة مسجلة، و`9/9` Slice 5، و`python -O`، و`F-14 G6`) · Live `4/4` (`Run 2`) · Extended Probes `5/5` (`Run 3`: `A..E`) · `Per-Tenant RLS` (`6/6` مستأجرين) و`I1..I7`/`I10` بالاتجاهين (`0` مخالفات) | `Implemented (Passing)` |
| **اختبارات Slice 6** | `Stage 6-A` Offline `208/208` (`6/6` Slice 6، و`python -O`، و`F-14 G6`) · إجمالي التحقق الحي المجمّع ضمن إغلاق Slice 6: **`70/70`** على `PostgreSQL 18.4 / REV_004` (`Stage 6-B-1 Run 5`: `4/4` بوابة Slice 6 الحية بما فيها السيناريوهات الـ `16` + `Stage 6-B-2 Run 3`: `66/66` مصفوفة انحدار حية متوافقة مع `REV_004` لـ `Phase 1 & Phase 2` عبر `11/11` حزمة، مع استبعاد موثق لـ `12` اختباراً تاريخياً قبل `REV_004` ونطاق `PoC`) · Commit `b1264fb` | `Implemented (Passing)` |
| **حالة نماذج المرحلة 1 (`SQLAlchemy 2.0`)** | بناء وتوحيد كافة النماذج الـ **`18`** في `backend/app/models/` (`8` أصلية + `10` جديدة لـ `Integration`, `Ingestion`, `Order Core`) | `Implemented (Tested)` |
| **تسلسل المراحل المتبقية وحدود التفويض** | أُغلقت **`Pre-Phase 3 Gate (Slices 1–4)`** (**PR #3**) و**`Phase 3 Backend Prep`** (**PR #7/#8**)، ودُمج تطبيق **`Phase 3 Frontend Baseline — Arabic RTL SPA`** و`Frontend CI` (**PR #14/#16/#17**)، وأُغلق **`Step 1`** بالحالة **`CLOSED WITH DOCUMENTED EXCEPTION`**، واعتُمد مرجع المتطلبات [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) للدخول في **`Step 2 — Partner Simulator Contracts & Capability Verification`** (`P2-0A`, `S2-1`..`S2-4`: تثبيت عقود محاكاة الشركاء الخارجية ومصفوفة القدرات مع تطبيقي `Partner A` و`Partner B` القائمين في مستودع الشركاء الخارجي المستقل دون تعديل `backend/` أو `REV_006`). **المسارات اللاحقة غير مدمجة في `main` بعد (`Not yet merged into main`):** `Steps 3–7` (آلة حالات دورة الطلب حتى `Handed Over`، الكاشير التشغيلي والطباعة/PDF في `Step 4`، الصلاحيات الديناميكية، الكتالوج الصادر عبر `Outbox/Retry` في `Step 5`، التسويات الأولية في `Step 6`، واختبار الحمل في `Step 7`) والمساران الموازيان `Analytics` و`AI / Forecasting` (أي فروع عمل موازية مثل `origin/feat/ws4-ai-pipeline-and-synthetic-data` غير مدمجة في `main` بعد). يتطلب بدء أي شريحة أو تعديل معماري تفويضاً صريحاً ومستقلاً وقراراً معمارياً تسلسلياً جديداً قبل المساس بـ `backend/` أو المخطط. | `Frontend SPA Merged & Step 1 Closed — Step 2 Active; Steps 3–7 & Parallel Tracks Not Yet Merged` |
| **شرائح `Phase 3 Backend Prep`** | `P3-BP-1` (`0ca6f6f`): `Catalog Normalization` + `Menu Items CRUD` + `Admin RBAC` + `GAP-06` · `P3-BP-2` (`4ec3e84`): `Trusted Stores & Partner Mapping Management (Option A)` · `P3-BP-3` (`6e375a3`): `Trusted Store Propagation & APPLY_EVENT Catalog Resolution (Option 1A)` + تصحيح توافق `HTTP 422` (`2db0447`) — **مدمجة في `main` عبر PR #7 (`e51592c`) مع حزم اختباراتها الـ `Offline` الـ `3` (`17` اختباراً)**. حزمة اختبارات PostgreSQL الحية الـ `13` **مدمجة في `main` عبر PR #8 (`9e347f8`)**. لا `Migration 007`؛ التسلسل المعتمد `001–006`؛ `P3-BP-4` و`/unmapped-items` لا يزالان `Deferred` | `Merged in main (PR #7 & PR #8)` |
| **بوابة التحقق الحي (`B0-Template → B2`) وأدلة التشغيل** | `B0-Template` PASS · `B0` PASS · `B1` PASS (`13/13` حياً عبر `AUTH02` و`AUTH03` + `23/23` انحدار إلزامي في `AUTH03` — حدثت **قبل PR #8** ولم يُعِد PR #8 أو PR #11 تشغيلها) · `B2` PASS — التفاصيل في القسم `5-C`، وأدلة الإعداد والتشغيل المستقلة في [`docs/development/ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md) (`PR #11`) و[`docs/development/phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md) (`PR #9 / PR #11`) | `Live Gate CLOSED — PASS (Runbooks Added)` |

---

## 2. مصفوفة تصنيف حالات النظام والقرارات

نعتمد تصنيفاً صريحاً خماسياً لتحديد وضع كل مكوّن أو قرار بدقة تامة:
* **`Implemented` (منفّذ):** كود مكتوب، موجود على القرص، ومجتاز للاختبارات الآلية.
* **`Approved` (معتمد):** قرار معماري أو تصميم أو بوابة مرحلة تم حسمها واعتمادها رسمياً.
* **`Proposed` (مقترح):** مقترح مدروس ومفصل قيد انتظار المراجعة والاعتماد.
* **`Pending` (معلّق):** مسألة تقنية مفتوحة للنقاش لم تُحسم بعد ومجدولة لمرحلة لاحقة.
* **`Not Started` (لم يبدأ):** مهمة أو ميزة مجدولة في خارطة الطريق لم يُكتب كودها بعد.

> **سياسة الحالة المدمجة فقط (`Merged-Only Status` — راجع [`AGENTS.md §11`](../../AGENTS.md)):** تُعد `PROJECT_STATUS.md` **المصدر الوحيد للحالة التشغيلية المدمجة في `main` (`SSOT`)**، ولا تسجّل تقدماً محلياً أو فروعاً غير مدمجة أو `Draft/Open PRs`. عند عدم وجود تنفيذ لمسار ما في `main`، يُستخدم الوصف الدقيق **`Not yet merged into main`** بدلاً من افتراض عدم بدء العمل محلياً أو على فرع موازٍ.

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

## 5-A. حالة المرحلة 2 (`Phase 2 – Backend Core & Order Processing: Completed & Integrated on GitHub main`)

- **المرجع:** خطة `docs/planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md` (`v1.7.0-draft`، مُثبتة محلياً بـ `0446829` ومدموجة بـ `07dc61b`) وقرارات `UD-P2-01..07` و`S4-D1..S4-D4` و`S5-D1..S5-D6` ومعالجتَي `R1`/`R2` وقرارات `S6-D1..S6-D6` المعتمدة.
- **حالة المستودع:** دُمجت جميع مراحل التطوير (`Phase 0.5` و`Phase 1` و`Phase 2 Slices 1–6` وتنظيم الوثائق) رسمياً في `main` على GitHub (`https://github.com/Abdulrahman-Alsaqqaf/Ordura.git`) عبر **PR #1** بالـ Merge Commit **`5c0cac87fa6c4e4c1cbaf9d2c4d26ee9584375a1`** (`2026-12-15T00:06:41Z`). *(بصمات الجدول أدناه توثّق Commits التطوير المحلية الأصلية قبل إعادة التشغيل المُنقَّاة فوق `origin/main @ 4279808`).*

| الشريحة | النطاق | Commit | الحالة |
| :--- | :--- | :--- | :---: |
| **Slice 1** | عقود النواة والمخططات (`exceptions`/`common`/`ingestion`)، حراس العمال، و`Migration 004` (`order_content_revisions` و`order_content_revision_items` وبوابة `T2` للاستبدال) | `0ca8f06` | `Closed (Approved)` |
| تحديث وثائقي لخطة Phase 2 | إضافة خطة Phase 2 `v1.7.0-draft` (تحديث وثائقي، **ليس Commit تنفيذ منفصلاً للشريحة**) | `0446829` | `Documentation` |
| **Slice 2** | محوّلات الشريكين A وB النقية وسجل المحوّلات المغلق عند الفشل | `8106878` | `Closed (Approved)` |
| **Slice 3** | واجهة الاستقبال `Intake API`، المرسلات الوهمية، وبذر البيانات الاصطناعية | `7346901` | `Closed (Approved)` |
| **Slice 4** | دورة حياة العامل الدائم ومعالجة `PARSE_RAW` (`lifecycle`/`parse_raw_processor`/`maintenance`/`dispatcher`/`runtime`) | `cfd62839df68504baa69d1e1a7f4a6f0730f4ba9` | `Closed (Approved)` |
| تحديث وثائقي لحالة المشروع (Slice 4) | توثيق إغلاق `Slice 4` في `PROJECT_STATUS.md` (تحديث وثائقي فقط) | `4fe30750ad1121ef17fcf78aad7418fb7a05dc5b` | `Documentation` |
| **Slice 5** | معالجة `T2 / APPLY_EVENT` و`Order Management` (`ingestion_pipeline_steps`/`order_management_service`/`apply_event_processor` وتكامل `dispatcher`/`runtime`/`lifecycle`)، مع `content_hash v1` و`Freshness Decision Tree` و`SAVEPOINT Option B` و`WR-5/WR-7` و`R1/R2` | `c22370533f336ed5c5536fa4e83490327716ec31` | `Closed (Approved)` |
| تحديث وثائقي لحالة المشروع (Slice 5) | توثيق إغلاق `Slice 5` في `PROJECT_STATUS.md` (تحديث وثائقي فقط) | `cb0e546e54f2fd17452147deb07bd38c68c52197` | `Documentation` |
| **Slice 6** | واجهات قراءة لوحة المطعم (`GET /api/v1/branches`, `/orders`, `/orders/{order_id}`, `/orders/{order_id}/history`)، حراس `deps.py` و`router.py`، وثيقة عقد OpenAPI `docs/api/phase2_backend_api_contract.md`، وحزمة بوابة الخروج الـ16 سيناريو (`S6-D1..S6-D6`) | `b1264fbefe3c66752b12844f101687f680e0d116` | `Closed (Approved)` |

### نتائج تحقق Slice 4

- **Offline:** `184/184` اختباراً فريداً مجتازاً (مصفوفة الانحدار الكاملة)، مع `F-14 G6` و`python -O`.
- **Live (PostgreSQL 18.4 المعزول على `127.0.0.1:15432 / ordura_test`):** `6/6` اختبارات حية (Stage 4-B Run 3).
- **`I2 Live Rollback Probe`:** ناجح في المسارات الثلاثة (`TP` و`TF` و`Reaper`).
- **الثوابت `I1/I2/I3/I5`:** دون مخالفات.
- **البيئة:** أُعيدت `ordura_test` إلى حالة `REV_004` النظيفة (`20` جدولاً فارغاً)، وأُوقف PostgreSQL المعزول، ولم يُلمس `5432` أو `ordura_dev`.
- **Stage 5:** Commit محلي معتمد دون `Push`.

### نتائج تحقق Slice 5

- **Stage 5-A (Implementation & Offline Verification — بعد `R1` و`R2`):**
  - **Slice 5 Offline Structural:** `9/9` (`python -O`: `9/9`).
  - **Slice 4 Offline Regression:** `13/13`.
  - **Full Registered Offline Regression (`150` دالة مسجلة):** `202/202` (`python -O`: `202/202`).
  - **`F-14 G6`:** `1/1`.
  - **المعالجتان المعتمدتان:** `R1` (حراسة الحقول الثابتة `branch_id`/`currency`/`placed_at` بدقة الميكروثانية UTC قبل `Step 0` في `order_management_service.py`) و`R2` (فصل المعامل المنطقي `:is_waiting` في `_CAS_TRANSITION_APPLY_JOB_SQL` لمعالجة `SQLSTATE 42P08` المكتشف في `Run 1`).
- **Stage 5-B (Live PostgreSQL 18.4 Verification على `127.0.0.1:15432 / ordura_test`):**
  - **`5B-0` (Baseline Readiness):** `PASS` (`REV_004`، 20 جدولاً فارغاً، 20 دالة بهويتها وتواقيعها وملكيتها وصلاحياتها، `Database ACL`، 7 أدوار و2 عضوية، `ENABLE+FORCE RLS`، `T45 = 0`، و4 أدوار تشغيلية مباشرة).
  - **`5B-1` (Slice 5 Live Tests — `Run 2` بعد `R2`):** **`4/4 PASS`** (`0 failed`, `0 stopped`).
  - **`5B-2` (Extended Live Probes — `Run 3`):** **`5/5 PASS`** (`Probes A..E`: Partner B `Asia/Riyadh`/`UPDATED_AT`/`FALLBACK_FINGERPRINT`/`IDM-2`، حارس `R1` بـ `123100` vs `123900`، فقدان `L3 CAS=0 / LK-2` وتراجع المعاملة الخارجية واستعادة `Reaper`، التوازي `L1/L2` بـ `deadlocks = 0`، و`WR-5`/`WR-7`/`AU-5`/`revision_no=2`/`FINAL_ORDER_MODIFIED`).
  - **تدقيق `Per-Tenant RLS` و`Bidirectional I10` (`Run 3`):** تدقيق جميع المستأجرين المزروعين (`6/6`) بدور `ordura_app` مع `ordura.is_platform_admin = false` و`SET LOCAL ordura.current_tenant_id` (فحص `5` طلبات، `5` بنود، `12` سجل حالة، `138` مهمة، `4` مهام `UPDATED`، و`4` مراجعات `order_content_revisions` خالية من `source_extras`)، مع **`0` انتهاكات في `I1..I7` وفحوص `I10` بالاتجاهين**.
  - **`5B-3` (Teardown):** إعادة `ordura_test` إلى `REV_004` النظيفة (`20` جدولاً فارغاً) وإيقاف مثيل PostgreSQL المعزول وتحرير المنفذ `15432`، دون لمس `5432` أو `ordura_dev`.
- **Stage 5 (Git Commit):** Commit محلي واحد معتمد **`c22370533f336ed5c5536fa4e83490327716ec31`** (`9` ملفات: `5` معدّلة + `4` جديدة، `+6,495 / -24`، Parent `4fe30750ad1121ef17fcf78aad7418fb7a05dc5b`، Working Tree نظيف، دون `Push`).

### نتائج تحقق Slice 6

- **Stage 6-A (Implementation & Offline Verification — منفصلة عن التحقق الحي):** `APPROVED`
  - **Slice 6 Offline:** `6/6` (`python -O`: `6/6`)؛ **Full Registered Offline Regression:** `208/208` (`python -O`: `208/208`)؛ **`F-14 G6`:** `1/1`.
  - **تدقيق OpenAPI `3.1.0` والـ AST:** جميع المسارات الـ `11` مسجّلة (شاملةً مسارات Slice 6 الأربعة) مع `0` تهيئة مبكرة لمحرك DB و`0` تعليمة `assert` في كود إنتاج Phase 2.
  - **حزمة أدلة Stage 6-A الأصلية:** `ORDURA_Phase2_Slice6_Stage6A_Offline_Review_Package.zip` (`SHA-256: 7D8727412223288D345199E2C19A9E706EA585FD5223776B9D93C2D1FF220EE7`).

### Pre-Live Test-Harness Remediations

1. **Test-Harness Remediation v2 (`APPROVED`):** تصحيحات عدة الاختبار الخمسة شاملةً التحقق من سياق المستأجر وRLS في `Scenario 6(a)` مع اجتياز اختبارات `Offline` و`python -O` (`ORDURA_Phase2_Slice6_Stage6B1_TestHarness_Remediation_v2_Review_Package.zip` — `SHA-256: 2E4032A663698743235D1206DE006A783A7AC91AC311F9FB40DA37561524E8A3`).
2. **Option A JWT (`APPROVED`):** توليد رموز JWT موقّعة عبر `create_access_token()` من صفوف `public.users` داخل `ordura_test` لتجاوز رفض Pydantic `EmailStr` للنطاق الاصطناعي `@ordura.synthetic.invalid` مع اجتياز اختبارات `Offline` و`python -O` (`ORDURA_Phase2_Slice6_Stage6B1_LoginHarness_OptionA_Review_Package.zip` — `SHA-256: 409DAEA38016019C560FDD0495C380892693470017F14CA45291A224DA9897A2`).
3. **AU-5 Assertion Fix (`APPROVED`):** تصحيح القيمة العقدية المتوقعة في اختبار `AU-5` إلى `INACTIVE_INTEGRATION` مع اجتياز اختبارات `Offline` و`python -O` وتثبيت البصمة النهائية لملف الاختبار (`ORDURA_Phase2_Slice6_Stage6B1_AU5_Assertion_Fix_Review_Package.zip` — `SHA-256: 9849B5C0C9624314DCB4D208A057A14FEF8EB85D69972852835228B7093BE047`).

- **Stage 6-B-0 (Clean Baseline & RLS Audit على `127.0.0.1:15432 / ordura_test`):** `APPROVED & CLOSED`
  - تهيئة خط أساس `REV_004` نظيف (`20` جدولاً فارغاً، `20` دالة، `FORCE RLS`, `Database ACL`, `7` أدوار وعضويتان)، وملحق `Read-Only Audit Supplement` أثبت تطابق **`65/65`** سياسة RLS عبر الخصائص الخمس (`permissive`/`roles`/`cmd`/`qual`/`with_check`) مقابل الترحيلات المجمدة `001–004` مع `7/7` اختبارات طفرة سلبية (`SHA-256: 4048F6FBA33C10CBA6DCF031C0E70FB612D1CEE10B458589672ABD2DDF22E1D1` و`97D99BD71296BAD2B3571F03EDEEF4EFCEE72CC9CFF2CDAB580E0799F8B7337C`).
- **Stage 6-B-1 (Slice 6 Live Exit Gate — Run 5 على `PostgreSQL 18.4 / REV_004`):** `APPROVED & CLOSED`
  - **`4/4` اختبارات حية معزولة PASS** (`0 failed`, `0 skipped`, `0 errors`) تغطي جميع السيناريوهات الـ `16` لـ Slice 6 شاملةً `Scenario 14(d)` (`S6-D6`: حارس تراجع `Migration 004` المغلق الفشل تحت `ordura_migrator`) وبصفر انتهاكات لثوابت `I1..I7` وفحص `Bidirectional I10` (`SHA-256: EC870D0CA48C7413F1D33F18D609F3D5FA7E1D28DD018ED2CD737E5E2E5E0C8D`).
- **Stage 6-B-2 (Full REV_004-Compatible Live Regression — Run 3 على `PostgreSQL 18.4 / REV_004`):** `APPROVED & CLOSED`
  - **`11/11` حزم / `66/66` اختباراً حياً فريداً PASS** (`0 failed`, `0 errors`, `0 skipped`، `0` أسطر `FATAL` في سجل PostgreSQL، عزل لكل اختبار فردي `Per-Test Isolation` مع `Exact Per-Test DSNs` للحزمتين `10` و`11`، ومطابقة `Invariant Profiles` للحزمتين `05` (`I1=6, I5=6`) و`06` (`I2=1`) وصفر انتهاكات لبقية الحزم الـ `9`)، واختُتمت بـ **`Final Clean Restore REV_004`** (`20` جدولاً فارغاً، `FORCE RLS`, `Database ACL`, القالب والأدوار دون تغيير) وإيقاف الخادم (`SHA-256: E3A8FE6FB0D8EA944A338D3CF033DB2CF21246A5067D287A8C3EED43DF8A442E`).
- **إجمالي التحقق الحي المجمّع ضمن إغلاق Slice 6 والاستثناءات الموثقة:**
  - إجمالي التحقق الحي المجمّع ضمن إغلاق Slice 6 على `PostgreSQL 18.4 / REV_004`: **`70/70` اختباراً حياً PASS**، ويتكون من:
    - **`4/4`:** بوابة Slice 6 الحية في `Stage 6-B-1 Run 5`، بما فيها السيناريوهات الستة عشر.
    - **`66/66`:** مصفوفة انحدار حية واسعة متوافقة مع `REV_004` في `Stage 6-B-2 Run 3` (`11/11` حزمة)، وتشمل اختبارات `Phase 1` و`Phase 2` ذات الصلة، وليست `66` اختباراً خاصاً بـ Slice 6 وحدها.
  - **الاستثناءات الصريحة الموثقة:** استُبعدت **`12` حالة اختبارية تاريخية قبل `REV_004`** (`tests/test_phase1_slice3_pre003_gate.py`: 3، `tests/test_phase1_slice4_migration_003.py`: 5، `tests/test_phase1_f08_f09_f10_guards.py`: 3، و`test_ac_db_01` في `tests/test_phase1_slice5_ac_security_and_rls.py`: 1)، إضافةً إلى **نطاق `PoC` المستقل** (`tests/poc/test_phase05_poc_gate.py` الموجّه إلى `ordura_poc_test` وفق `F-14`).
- **Stage 6-B-3 (Final Teardown & Master Evidence v2):** `APPROVED & CLOSED`
  - عملية إغلاق تشغيلي وتنظيف **على مستوى نظام التشغيل (`Option A`) دون تشغيل PostgreSQL أو فتح اتصالات بقاعدة البيانات أو إعادة فحص محتواها، ودون إعادة تشغيل `pytest` أو اختبارات `Offline`**؛ وتستند إلى أدلة `Final Clean Restore REV_004` الموروثة من `Stage 6-B-2 Run 3` وأدلة `Offline` الموروثة من `Stage 6-A`.
  - تحقّقت مباشرةً من توقف PostgreSQL المعزول (`pg_ctl: no server running`) وغياب `postmaster.pid` وتحرير المنفذ `127.0.0.1:15432` و`0` عمليات `postgres.exe` معزولة، وتنظيف المجلدات المؤقتة الـ `4` و`<REPO_ROOT>/.pytest_cache` بعد استيفاء الشروط السبعة، وحفظ `PGDATA`/`DPAPI` وأرشيفات الأدلة الـ `12` (`Master Evidence v2 SHA-256: 4A743E78BC41105A1554E40EAD51BB5ADD944DCA0BB539A43B287A9E28504061`).
- **Stage 5 (Git Commit):** `APPROVED & CLOSED`
  - Commit محلي واحد معتمد **`b1264fbefe3c66752b12844f101687f680e0d116`** (`b1264fb`) على فرع `feat/mvp-vertical-slice` (Parent `cb0e546e54f2fd17452147deb07bd38c68c52197`) يضم **9 ملفات بالضبط** (`3` معدّلة + `6` جديدة، `+5,915 / -0`)، بعد تصحيح `Option B` لأسطر Markdown الثلاثة (`L3–L5`) في `docs/api/phase2_backend_api_contract.md` (بصمته المعتمدة `D1850EF3B972510BA1FEC9D811AEA05AA3714ED32410F81D58F8073D2D022C66`) واجتياز `git diff --cached --check` بـ `rc=0`، مع بقاء `31/31` ملفاً مجمداً دون تغيير، و`Working Tree = CLEAN` و`Staging = <EMPTY>` و`0` تسربات أسرار، وحزمة `Stage 5 Git Evidence` (`SHA-256: 3826F8A1867217FF0BACD960508B70B6E636B6A6DAC9DD3C2D2E31848623BD0D`)، **ودون تنفيذ `git push`**.

### التكامل الرسمي مع GitHub ودمج PR #1 وإغلاق تسليم المستودع (Post-Slice 6 — Stages F, G, H, H8, H9, I, L, M)

- **التكامل الرسمي ودمج PR #1 (`MERGED`):**
  - **PR #1 (`Integrate ORDURA development through Phase 2 Slice 6`):** دُمج بنجاح ورسمياً في `refs/heads/main` بتاريخ `2026-12-15T00:06:41Z` بالـ Merge Commit **`5c0cac87fa6c4e4c1cbaf9d2c4d26ee9584375a1`** (`Merge: 4279808 2ad2241`).
  - **خط الأساس الموحد على `origin/main`:** الشجرة النهائية **`d6120d10cefb735c081cbd973c0b3fc4e4c3ade5`**، إجمالي **`129` ملفاً متتبعاً**، وإجمالي **`21` Commit** (`4` Commits أصلية على GitHub `28ba951..4279808` + `1` خط أساس اصطناعي مُنقَّى `8633d03b` + `15` Commit تطويرياً وتوثيقياً مُعاد تشغيلها بحفظ كامل للمؤلف وتاريخ التأليف والترتيب `c428ffb..2ad2241` + `1` Merge Commit `5c0cac87`)؛ نطاق الدمج: `89` ملفاً متغيراً (`+63,857 / -498`، `0` ملفات محذوفة).
  - **نطاق المراحل المدموجة رسمياً في `main`:** `Phase 0.5` و`Phase 1` و`Phase 2 (Slices 1–6)`.
- **توثيق التحقق الأمني وتنقية الخصوصية التاريخية (`Stages H, H8, H9` — `PASSED`):**
  - استبدال الروابط المحلية الـ `15` في `docs/architecture/ORDURA – Database Design & ERD v0.1.md` بروابط نسبية متحقق من حلّها عند خط الأساس المُنقَّى (`8633d03b`) وبقاء الشجرة النهائية مطابقة حرفياً (`d6120d10...`، فرق `0` بايت)، مع الحفاظ الكامل على تاريخ Git المُنقَّى (`Sanitized Git History`).
  - تغطية الفحص الأمني والخصوصي الكاملة: **`194/194` كائن `Blob`** قابل للوصول عبر كامل الـ `20` Commit (بما فيها جميع الـ **`121/121` Blob** في نطاق الدمج: `116` نصياً + `5` ملفات `.docx` مُستخرَجة XML) مع معاينة بصرية كاملة لـ **`22/22` صورة نقطية مضمّنة** (`0` أسرار مؤكدة، `0` مسارات مستخدمين محلية، `0` بيانات شخصية/إنتاجية).
  - توثيق قبول استثناءات `git diff --check` الشكلية الـ `36` (`35` فاصل سطر Markdown بمسافتين داخل `4` وثائق معمارية وتخطيطية مجمدة + `1` سطر فارغ ختامي في `tests/test_phase1_f08_f09_f10_guards.py:1130`، و`0` ملاحظات في كود الإنتاج).
- **النسخة الاحتياطية المستقلة (`Stage G v2` — Independently Verified):**
  - تظل حزمة `ordura_reconstructed_docs_sanitized_2ad2241_20261215.bundle` (`23,479,810` بايت، `SHA-256: 0E3E4AD593E191E1E7F6DD4C6E598C1C8D09A64350BF8469ADEDCF377D37E4C8`) متحقَّقاً منها بشكل مستقل عبر `git bundle verify` واستنساخ مستقل و`git fsck --full --strict` (`0` كائنات مفقودة أو تالفة)، ومحفوظة دون تعديل أو حذف.
- **حالة ظهور المستودع (`Repository Visibility`):**
  - الحالة الفعلية المتحقق منها: **`Public — temporary administrative state; owner action pending to restore Private.`**
  - يُعد إعداد ظهور المستودع (`private: false`) شأناً إدارياً يخص مالك المستودع (`Abdulrahman-Alsaqqaf`) ولا يمنع إتمام أو إغلاق تسليم المستودع الرسمي. ولم يُجرَ أي تغيير على إعدادات الظهور ولا يُدّعى أن المستودع `Private`.
- **إتمام تسليم المستودع (`Handover Completion` — Stages L & M):**
  - الاستنساخ المحلي الرسمي النظيف قائم ومربوط بـ `origin` ومستقل عن المستودع المحلي الأصلي (مع بقاء المستودع المحلي الأصلي وجميع حزم `Git Bundles` سليمة دون تعديل أو حذف).
  - دُمج **PR #1** بنجاح وحُذف فرع الدمج البعيد `integration/ordura-phase2-slice6` بعد التحقق من كونه سلفاً لـ `main` ودمج PR #1 وسلامة نسخة `Stage G v2`.
  - جرى الحفاظ على تاريخ Git المُنقَّى واجتياز التحقق من الخصوصية التاريخية وبقاء النسخة الاحتياطية `Stage G v2` متحقَّقاً منها بشكل مستقل.
  - **حالة التسليم النهائية:** يُعد تسليم المستودع الرسمي مكتملاً بالكامل (`Repository Handover Complete`)، مع بقاء التغيير الإداري لظهور المستودع لدى المالك كإجراء إداري مستقل معلّق فقط.

> **حدود الإثبات والفصل بين الحالات:** اكتمل تنفيذ واعتماد ودمج جميع مراحل **`Phase 0.5` و`Phase 1` و`Phase 2 (Slices 1–6)`** رسمياً في **`origin/main @ 5c0cac87fa6c4e4c1cbaf9d2c4d26ee9584375a1`** على GitHub. وتُفصّل شرائح **`Pre-Phase 3 Gate (Slices 1–4)`** المغلقة والمدمجة لاحقاً في `main` عبر **PR #3** (`802df158582d64a2899dd844da417a2332d1d0b3`) في القسم `5-B` أدناه.

---

## 5-B. حالة بوابة ما قبل المرحلة 3 (`Pre-Phase 3 Gate — Slices 1–4: Closed — Completed & Merged`)

- **الحالة الرسمية للبوابة:** **`Pre-Phase 3 Gate (Slices 1–4): Closed — Completed & Merged`**.
- **المرجع الحاكم:** `ORDURA_Decision_Freeze_Pre_Phase_3_v1.0.md` (مع الإبقاء التام على تجميد `Ingestion Pipeline v0.3.1.1`, `Canonical Order Model`, `Backend Architecture v0.1.2`, `ADR-001..006`, `ERD`, `Migrations 001–006`, `alembic/env.py`, و`tests/db_guard.py`).
- **دمج PR #3 وإغلاق البوابة (`merged = true`):** دُمجت الشرائح الأربع وCommit التصحيح التوثيقي رسمياً في `main` بتاريخ `2026-12-17T04:04:42+03:00` باستخدام `Create a merge commit` بالـ Merge Commit المعتمد: **`802df158582d64a2899dd844da417a2332d1d0b3`** (مع الاحتفاظ بفروع الشرائح الأربع دون حذف).
- **التحقق الحي لـ `Migrations 005–006` (موثّق ومكتمل مع التمييز الصريح بين البيئتين):**
  - **`ordura_test @ 127.0.0.1:15432`:** يوثّق تقرير **Slice 2** الترقية الحية من `REV_005` إلى `REV_006`، ونجاح `alembic current` و`alembic check`، بالإضافة إلى اختبارات التراجع وإعادة الترقية.
  - **`ordura_dev @ 127.0.0.1:5432`:** يوثّق ملحق التحقق الحي لـ **Slice 3** نجاح `Bootstrap` حتى `REV_006`، والتحقق من الأدوار الثمانية (`8` أدوار)، ونجاح `alembic check`.
- **نتائج اختبارات المشروع الموثّقة وفق نطاقها (دون دمج أعداد المجموعات):**
  - **`235 passed`** في مصفوفة اختبارات `Offline Regression` المعتمدة.
  - **`6/6 PASS`** في اختبار `Live RLS Smoke Test` الخاص بـ **Slice 4** (على `ordura_dev @ 127.0.0.1:5432`).
  - نجاح اختبارات **Slice 4** المركّزة (`4 passed` بالوضعين العادي و`python -O`) وفاحص انحراف جرد الـ API (`scripts/check_api_inventory.py`، `exit 0`) كما هو موثّق في **PR #3**.

| الشريحة | النطاق | Commit | الحالة |
| :--- | :--- | :--- | :---: |
| **Slice 1** | إصلاح `DEF-09` في `RawEvent` (`ix_raw_events_source_id`) وتصميم `Migration 005` (`menu_items`, `partner_menu_item_mappings`, مفاتيح مركبة و`RLS` و`T45`) | `2707dfa` | `Closed — Completed & Merged (PR #3)` |
| **Slice 2** | `DEF-01/MR-03`, `DEF-02` (`CORS_ORIGINS`), `DEF-03` (Argon2id غير حاجب، Rate Limit، عدم التعداد)، `HttpOnly` Refresh Cookie + Double-Submit CSRF + `POST /api/v1/auth/logout` + `Migration 006` (`auth_sessions`, `auth_refresh_tokens`, `ordura_definer_auth`) | `281a8eb` | `Closed — Completed & Merged (PR #3)` |
| **Slice 3** | `DEF-04` (واجهة CLI للعامل `python -m backend.app.workers` وعزل الاستثناءات والإيقاف اللطيف)، `DEF-05` (عدالة `Releaser` لتجاوز 200 مفتاح)، `DEF-06` (نطاقات البريد التطويري)، و`DEF-07` (`bootstrap_dev_database.py` و`seed_dev_database.py`) | `7ee43b0` | `Closed — Completed & Merged (PR #3)` |
| **Slice 4** | إضافة `tenant_name` إلى `GET /api/v1/auth/me` (مع `tenant_name: null` لـ `PLATFORM_SUPER_ADMIN` دون استعلام)، وبناء المسار الآمن `GET /api/v1/integrations/active` (`ActiveIntegrationSummaryDTO` دون أسرار)، وتوحيد جرد الـ API مع فاحص الانحراف `scripts/check_api_inventory.py`، ومواءمة البيانات الوصفية للوثائق الوصفية | `a5477b5` | `Closed — Completed & Merged (PR #3)` |
| **تحديث توثيقي قبل الدمج** | مواءمة حالة Slice 4 في `PROJECT_STATUS.md` و`README.md` قبل دمج PR #3 (`Docs-Only`) | `e3b2e88` | `Merged (PR #3)` |

---

## 5-C. حالة `Phase 3 Backend Prep` وحزم الدمج على `main` (`PR #6 .. PR #12`) وبوابة التحقق الحي

- **الحالة المدمجة في `main`:** `Phase 3 Backend Prep` = **`COMPLETED — APPROVED — VERIFIED & MERGED IN MAIN`**. وتلتها حزم **PR #9** (التوثيق ودليل الاختبارات الحية)، و**PR #10** (`Frontend Documentation Handoff v1.1` في حينه، قبل دمج تطبيق الواجهة الكامل لاحقاً في **PR #14/#16/#17** كما في القسم `5-D`)، و**PR #11** (قابلية إعادة تشغيل اختبارات `Offline` على Windows + `.gitattributes` + `scripts/run_offline_tests.py` + `docs/development/ordura_test_isolated_setup.md`)، و**PR #12** (مواءمة الوثائق النشطة + `.github/workflows/offline_ci.yml` + `.github/PULL_REQUEST_TEMPLATE.md`).
- **سجل حزم الدمج التاريخية الموثّقة في `main` (`PR #6 .. PR #12`؛ أحدث `HEAD SHA` مرجعه المباشر `Git`/`GitHub`):**

| رقم PR | النطاق | الفرع المصدري (`Head`) | Merge Commit SHA | تاريخ الدمج (`UTC` / `+03`) | الحالة |
| :---: | :--- | :--- | :--- | :---: | :---: |
| **PR #6** | مواءمة التوثيق بعد إغلاق البوابة (`Documentation Alignment` — 4 ملفات توثيقية) | `docs/phase3-post-gate-documentation-alignment` | `1745062d32d802d3b2d2d1529d73913ae4ef52c3` | `2026-12-18T22:42:24Z` | `Merged into main` |
| **PR #7** | دمج شرائح `Backend Prep` (`P3-BP-1 @ 0ca6f6f`, `P3-BP-2 @ 4ec3e84`, `P3-BP-3 @ 6e375a3`, وتصحيح توافق `HTTP 422 @ 2db0447`) + حزم اختبارات `Offline` الثلاث (`17` اختباراً) + عقد الـ API (`v2.3.0` / `21` OpenAPI) | `integration/phase3-backend-prep-candidate` | `e51592c5c2deb32550cdd681e6e75502dbb888d4` | `2026-12-19T00:07:19Z` | `Merged into main` |
| **PR #8** | إضافة ودمج حزمة اختبارات التحقق الحي الـ `13` على PostgreSQL (`tests/test_phase3_live_catalog_and_apply_event_gate.py` + تسجيلات `tests/conftest.py`؛ Commit `063e88a0474b5cb0e98f719b69be948b08456d8a`) | `test/phase3-backend-live-verification` | `9e347f8e1914eb2615ebda7a093299aee72a7298` | `2026-12-19T00:44:15Z` | `Merged into main` |
| **PR #9** | مواءمة الحالة بعد الدمج وإضافة دليل تشغيل الاختبارات الحية `docs/development/phase3_live_postgresql_test_runbook.md` | `docs/phase3-post-merge-status-and-live-test-runbook` | `8066ca7082ac76cad6786e42a5d8c94ae658f836` | `2026-12-19T05:34:04+03:00` | `Merged into main` |
| **PR #10** | إضافة حزمة تسليم وتوثيق الواجهة الأمامية **`Frontend Foundation Handoff v1.1`** (`frontend/README.md`, `frontend/teammate_handoff_v1.1.md`, `frontend/openapi/ordura_api_v2.3.0.json`) — توثيق فقط دون تنفيذ React/Vite | `docs/frontend-foundation-handoff-v1.1` | `658189ff60665b4d0950635f88633e4ffd9f3af4` | `2026-12-19T08:23:22+03:00` | `Merged into main` |
| **PR #11** | `fix(testing): make offline suite reproducible on clean Windows clone` — إضافة `.gitattributes` و`scripts/run_offline_tests.py` ودليل `docs/development/ordura_test_isolated_setup.md` وتحديث `config.py` و`conftest.py` و`.env.example` و`phase3_live_postgresql_test_runbook.md` | `fix/windows-offline-test-handover` | `02546f2f66f15ea548cd98da90f29ffab6659f39` | `2026-12-19T19:00:34+03:00` | `Merged into main` |
| **PR #12** | `docs: align project documentation and add offline CI` — إضافة `.github/workflows/offline_ci.yml` و`.github/PULL_REQUEST_TEMPLATE.md` ومواءمة 8 ملفات توثيقية نشطة وتوضيح سياسة `main` مقابل حماية GitHub | `docs/pr2-documentation-and-offline-ci` | `b0d3396413bedf033b0cd25c8a22387d66e1ce42` | `2026-12-19T21:42:51+03:00` | `Merged into main` |

- **ملخص ما هو موجود ومدمج رسمياً في `main`:**
  - شيفرة `P3-BP-1..3` كاملة (`Catalog Normalization`، `Menu Items CRUD`، `Trusted Stores`، `Partner Mappings Option A`، `APPLY_EVENT Catalog Resolution Option 1A`، وتصحيح توافق `HTTP 422`) + عقد `API v2.3.0` (`21` OpenAPI: `2` صحة + `19` وظيفية) عبر **PR #7**.
  - حزمة اختبارات PostgreSQL الحية الـ `13` (`tests/test_phase3_live_catalog_and_apply_event_gate.py`) عبر **PR #8**، ودليل تشغيلها المستقل [`docs/development/phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md) عبر **PR #9**.
  - حزمة تسليم وتوثيق الواجهة الأمامية **`Documentation Handoff v1.1`** عبر **PR #10** (`frontend/README.md`, `frontend/teammate_handoff_v1.1.md`, `frontend/openapi/ordura_api_v2.3.0.json`)؛ ثم دُمج تنفيذ تطبيق الواجهة الأمامية الكامل `React 19 + TypeScript + Vite` وسير عمل `Frontend CI` لاحقاً عبر **PR #14** و**PR #16** و**PR #17** وأُغلق التحقق الحي لـ `Step 1` كما هو مفصّل في القسم `5-D` أدناه.
  - المشغّل الموحّد الوحيد المعتمد لاختبارات `Offline` [`scripts/run_offline_tests.py`](../../scripts/run_offline_tests.py) (`200` دالة أساسية تنتج `252` حالة `pytest`)، و`.gitattributes` لفرض `LF`، ودليل [`docs/development/ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md) عبر **PR #11**.
  - سير عمل التحقق الآلي [`offline_ci.yml`](../../.github/workflows/offline_ci.yml) وقالب مراجعة الـ PR [`.github/PULL_REQUEST_TEMPLATE.md`](../../.github/PULL_REQUEST_TEMPLATE.md) ومواءمة الوثائق النشطة وتوضيح سياسة `main` مقابل حماية GitHub عبر **PR #12** (دون أي تعديل في الشيفرة البرمجية أو الترحيلات أو الأصول المجمدة).
  - **تمييز حدود التحقق في PR #11 وPR #12:** عالج **PR #11** قابلية إعادة تشغيل اختبارات `Offline` على Windows وأضاف دليل إعداد `ordura_test:15432`، وعالج **PR #12** مواءمة الوثائق وإضافة `Offline CI` وقالب PR؛ **ولم يتضمن أي منهما تنفيذ تهيئة Live DB أو تشغيل اختبارات `Live` أو `PoC`** (أما بوابة `B0-Template → B2` الموثقة أدناه فقد أُغلقت مسبقاً بتاريخ `2026-12-18` قبل PR #8).

| الشريحة | النطاق | Commit | الحالة |
| :--- | :--- | :--- | :---: |
| **`P3-BP-1`** | `Catalog Normalization` (`OAD-01`) + `Menu Items CRUD` + `Admin RBAC` (`OAD-02`) + `GAP-06` | `0ca6f6f` | `Merged (PR #7)` |
| **`P3-BP-2`** | `Trusted Stores & Partner Mapping Management (Option A)` (باستبعاد `/unmapped-items` وفق `OAD-07 A1`) | `4ec3e84` | `Merged (PR #7)` |
| **`P3-BP-3`** | `Trusted Store Propagation & APPLY_EVENT Catalog Resolution (Option 1A)` (`OAD-03`) | `6e375a3` | `Merged (PR #7)` |
| **توافق `HTTP 422`** | ثابت حالة `HTTP 422` المتوافق عكسياً في راوتر الكتالوج + اختباره في `P3-BP-1` | `2db0447` | `Merged (PR #7)` |
| **حزمة التحقق الحي (13 اختباراً)** | `tests/test_phase3_live_catalog_and_apply_event_gate.py` + `tests/conftest.py` (`PER_TEST_REQUIRED_DSNS`) | `063e88a` | `Merged (PR #8)` |

### مصفوفة نتائج بوابة التحقق الحي (`ordura_test @ 127.0.0.1:15432` المعزولة)

> **تمييز زمني إلزامي:** حدث اجتياز بوابة التحقق الحي `B1` (`13/13 PASS` عبر التفويضين `AUTH02` و`AUTH03`، بالإضافة إلى `23/23` انحدار إلزامي في `AUTH03`) بتاريخ `2026-12-18` **قبل دمج PR #8**؛ وقد دمج **PR #8** ملف الحزمة وتسجيلاتها في `main` **دون إعادة تشغيل الاختبارات الحية على PostgreSQL**.

| المرحلة | النتيجة | المخرج المتحقق منه |
| :--- | :---: | :--- |
| `B0-Template` | `PASS` | إنشاء القالب النظيف `ordura_test_rev006_template` على `REV_006` |
| `B0` | `PASS` | `Read-Only Preflight` والتحقق من هوية القاعدة والأدوار و`RLS` |
| `B1` | `PASS` | التحقق الوظيفي الحي واختبارات الانحدار الإلزامية (التفصيل أدناه — نُفِّذت قبل PR #8) |
| `B2` | `PASS` | `Final Clean Restore` لـ `ordura_test` من القالب وإيقاف PostgreSQL المعزول |

**نتائج `B1` (من تفويضَين وتشغيلَين منفصلَين — لا تُدمج كتشغيل واحد):**
- الاختبارات الحية `#1–#5`: **`5/5 PASS`** في `AUTH02`.
- الاختبار `#6` (`L1-05`): **`1/1 PASS`** في `AUTH03` بعد تصحيح توقعي `ON DELETE RESTRICT`.
- الاختبارات `#7–#13`: **`7/7 PASS`** في `AUTH03`.
- **إجمالي الاختبارات الحية:** **`13/13 PASS`** عبر `AUTH02` و`AUTH03`.
- **`Mandatory Regression`:** **`23/23 PASS`** في `AUTH03`.
- لم تُشغّل الاختبارات الاختيارية الـ `39`، ولا الاختبارات المستثناة الـ `32`.

**الحالة النهائية لقاعدة الاختبار (`B2` — حزمة الأدلة `v2`):**
- أُعيد إنشاء `ordura_test` من `ordura_test_rev006_template`؛ `alembic_version = b2c3d4e5f606` (`REV_006`)، `alembic current = REV_006 (head)`، `alembic check = No new upgrade operations detected.`
- الجداول التطبيقية الـ `24` فارغة تماماً (`0 rows` لكل جدول)؛ `24/24` `ENABLE + FORCE RLS`؛ ملكية `25/25` من عناصر الجداول المعنية (بما فيها `alembic_version`) صحيحة لـ `ordura_migrator`.
- الأدوار الثمانية والعضويات الثلاث سليمة؛ `Database ACL` أُعيد إحكامها وفق العقد المعتمد.
- القالب `ordura_test_rev006_template` بقي دون تغيير؛ PostgreSQL المعزول توقف بنجاح، والمنفذ `127.0.0.1:15432` محرّر، ولا توجد عملية PostgreSQL نشطة تخص `PGDATA` المعزول.

**حزمة أدلة `B2` النهائية المعتمدة:** `ORDURA_Phase3_StageB2_Final_Clean_Restore_Evidence_Package_v2.zip` (`SHA-256: 4994925E3C824E666963C94599EAE0B66F72D7F2F1363DE6D5F8AF9732614DB3`)، و`18_SHA256_Manifest.json` (`SHA-256: CD5D8EB7F2398132334E0830B5B93C0644B85C99FD1B99443DD7CA4D50A0FEB0`).

**فصل البيئات:** كل أدلة `B0-Template → B2` خاصة بـ `ordura_test @ 127.0.0.1:15432`، ولم يُفتح أي اتصال بـ `ordura_dev:5432` ولم تُنفذ عليها أي عملية خلال هذه البوابة. لا تُستخدم نتائج القاعدة المعزولة دليلاً على تعديل أو ترقية قاعدة التطوير أو أي بيئة إنتاجية. (أما `ordura_dev @ 5432` المذكورة في القسم `5-B` فمصدرها ملحق تحقق `Pre-Phase 3 Slice 3` التاريخي المستقل.)

**المؤجّل وغير المنفّذ:** `P3-BP-4 — Historical Backfill` (`OAD-04`)، و`GET /api/v1/catalog/unmapped-items` (`OAD-07 A1`)، وأي `Migration 007` مستقبلية (لم تُنشأ `Migration 007`؛ السلسلة المعتمدة تبقى `001–006`).

**حالة مواءمة الوثائق النشطة مقابل الأصول المجمدة:**
- تمت مواءمة الوثائق النشطة (`README.md`، `AGENTS.md`، `docs/README.md`، `docs/project/TEAM_WORKFLOW.md`، `docs/project/PROJECT_STATUS.md`، `docs/project/PROJECT_ROADMAP.md`، `docs/project/PROJECT_BRIEF.md`، `docs/decisions/open_decisions.md`، و`docs/architecture/system_design.md`) وتفعيل سياسة **`Documentation SSOT & Merged-Only Status`** في [`AGENTS.md §11`](../../AGENTS.md) بعد دمج **PR #12** (`Offline CI` وقالب PR)، دون تكرار الحالة التشغيلية خارج `PROJECT_STATUS.md` ودون تثبيت `SHAs` متغيرة كأحدث خط أساس.
- تظل جميع الأصول المعمارية المجمدة والمحمية ببصمات `SHA-256` (`13` ملف توثيق + `8` ملفات برمجية وترحيلات) دون أي تعديل؛ وتُعد المرجع التشغيلي المعتمد لـ `REV_006` والاختبارات الحية هو [`docs/development/ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md) و[`docs/development/phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md).

---

## 5-D. حوكمة التوثيق (`PR #13`)، ودمج الواجهة الأمامية العربية (`PR #14`, `PR #16`, `PR #17`)، وإغلاق الخطوة 1، واعتماد مرجع المتطلبات `v1.1.1`

### أ. سجل حزم الدمج اللاحقة على `main` (`PR #13` للحوكمة التوثيقية، و`PR #14 / #16 / #17` للواجهة الأمامية واستقرارها)

| رقم PR | النطاق | الفرع المصدري (`Head`) | Commit / Merge SHA | تاريخ الدمج (`+03`) | الحالة |
| :---: | :--- | :--- | :--- | :---: | :---: |
| **PR #13** | ترسيخ حوكمة `Merged-Only SSOT` وتنظيف حالات التتبع المتغيرة عبر الوثائق النشطة | `docs/ssot-merged-only-documentation-governance` | `b85c77afce3dbb502f367382068b1ce1a918c767` | `2026-12-21T04:04:21+03:00` | `Merged into main` |
| **PR #14** | `feat(frontend): add ORDURA SPA, brand assets, planning docs, and Frontend CI` — دمج تطبيق `React 19 + TypeScript + Vite` (`frontend/src/`)، وتوكنات التصميم المنفّذة حالياً في الكود، و`.github/workflows/frontend_ci.yml`، ووثائق التخطيط المساندة | `feat/ordura-integrated-development` | `6a468022fb1f08b261f8eb68058bb6f38074bcd0` | `2026-12-25T17:08:45+03:00` | `Merged into main` |
| **PR #16** | `test(frontend): stabilize DEF-TEST-01 lazy route timeout and dual DOM assertions` — استقرار اختبار المسارات الكسولة وفحوص DOM المزدوجة | `fix/def-test-01-orders-flakiness` | `dc7fcddfaa71fcb4145547e5dc55a22e298bba6a` | `2026-12-26T18:53:37+03:00` | `Merged into main` |
| **PR #17** | `fix(frontend): prevent protected query refetches and 401 race during logout` — منع إعادة الجلب للاستعلامات المحمية وسباق `401` عند تسجيل الخروج (`203` اختبارات `Vitest` عبر `26` ملفاً) | `fix/logout-401-race` | `ddc853914e68457f2dc048a7d438332b6b2b0745` | `2026-12-26T19:37:00+03:00` | `Merged into main` |

### ب. حالة الواجهة الأمامية المدمجة وتوكنات التصميم المنفّذة حالياً في الشيفرة
- **حزمة الواجهة المدمجة (`frontend/`):** تضم ثلاث تجارب مستقلة (`ORDURA Restaurant`, `ORDURA Cashier` للقراءة فقط مقابل عقد `v2.3.0`, و`ORDURA Platform Admin` المعزولة عن مسارات المستأجرين) مع شاشات حجز `/analytics` و`/forecasting`، واستضافة محلية لخطوط `IBM Plex` (`SIL OFL 1.1`), وحراسة بناء مغلقة الفشل (`VITE_DATA_MODE` + `VITE_ALLOW_DEMO_BUILD`)، وسير عمل [`.github/workflows/frontend_ci.yml`](../../.github/workflows/frontend_ci.yml) الذي يتحقق آلياً من `npm ci` (مع تقرير تدقيق الاعتماديات الافتراضي أثناء التثبيت)، و`TypeScript` (`npm run typecheck`)، و**`203` حالات اختبار `Vitest`** عبر `26` ملف اختبار، وبناء الإنتاج في وضع **`Live Mode` فقط** (`VITE_DATA_MODE=live`؛ بينما جرى التحقق من بناء `Mock` التجريبي محلياً).
- **التوصيف المحايد لتوكنات التصميم (`Currently Implemented Design Tokens`):** يطبّق ملف `frontend/src/styles/tokens.css` حالياً في الشيفرة منظومة التوكنات المنفّذة حالياً (`#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316` مع أسطح ونصوص `#F4F7F9`, `#FFFFFF`, `#E5E7EB`, `#64748B`). يُسجَّل هذا التوصيف لتوثيق الحالة البرمجية القائمة فعلياً في الكود بدلاً من الوصف المتقادم السابق (`Warm Gypsum / Espresso`)، دون ادعاء أنها هوية بصرية نهائية مجمدة أو غير قابلة للتغيير.

### ج. سجل إغلاق الخطوة 1 (`Step 1 — Frontend Re-verification & Live Integration: CLOSED WITH DOCUMENTED EXCEPTION`)
- **التكامل الحي مقابل `ordura_dev:5432`:** اكتمل اختبار التكامل الحي مع الـ Backend الفعلي على قاعدة `ordura_dev:5432` واجتاز بنجاح مسارات `Auth / CSRF / Refresh / Logout`، وعزل `RLS` عبر الـ API، واستعلامات `Orders`، و`Catalog` من خلال `Vite Proxy`، دون تعديل بيانات قاعدة البيانات.
- **الاستثناء التوثيقي الوحيد المعتمد على `ordura_dev:5432`:** لم يُنفَّذ أمر `alembic current` أو التحقق المباشر من `alembic_version.version_num` على `ordura_dev:5432` لعدم توفر بيانات اعتماد صالحة لدور `ordura_migrator` (ولا يُدّعى نجاح `alembic current` على `ordura_dev:5432`).
- **الإثبات المستقل على البيئة المعزولة (`15432 / ordura_step1_verify`):** اجتازت بيئة PostgreSQL المعزولة على المنفذ `15432` (`ordura_step1_verify`) بصورة مستقلة فحصَي `alembic current` و`alembic check` عند المراجعة `b2c3d4e5f606 (head)`، إلى جانب التحقق المباشر من عزل `RLS` متعدد المستأجرين والتحقق الحي للواجهة عبر متصفح Chrome المعزول.
- **الأثر الحوكمي:** تُعد `Step 1` مغلقة رسمياً بهذا الاستثناء الموثّق (ولا توصف بأنها غير منفذة أو محجوبة، ولا يُعاد تشغيل اختباراتها ضمن `Step 2`، وأُلغيت `P2-0B` كمهمة تنفيذ معلّقة).

### د. اعتماد مرجع المتطلبات `v1.1.1` وحدود الدخول في `Step 2`
- يعتمد المستودع وثيقة [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) مرجعاً موحّداً لمتطلبات المنتج المتسارعة وحدود التنفيذ:
  - **تنويه حوكمي بشأن صياغة `Pending Governance PR` داخل نص `v1.1.1` المحفوظ ببصمته المعتمدة:** حُفظ ملف [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) حرفياً دون تعديل للحفاظ على بصمته المرجعية المعتمدة (`SHA-256: 34C39D2F4947FF8F8F3191117CE4EE1115ECF260CAA685DCD1F232F3BDFB469E`). وعليه، فإن عبارة `Updated Requirements Baseline — Pending Governance PR` الواردة في جدول بياناته الوصفية (والإشارة المماثلة في خاتمته إلى انتظار طلب الدمج الحوكمي `P2-0A`) تصف حالة الوثيقة لحظة إصدارها في `2026-12-26` قبل دمج حزمة `P2-0A`، وليست حالتها التشغيلية الحالية بعد اعتمادها رسمياً ودمجها في `main` كما توثّقها `PROJECT_STATUS.md`.
  - **القرارات المحسومة في `v1.1.1`:** `CONF-01` (`Resolved — Separate Partner Repository`: تطبيقا `Partner A` و`Partner B` قائمان في مستودع شركاء خارجي مستقل خارج ORDURA)، فصل `DEC-GATE-02A` (نطاق عقود الشركاء الخارجية في `Step 2`) عن `DEC-GATE-02B` (دورة حياة الطلب الداخلية المؤجلة لـ `Step 3`)، `CONF-04` (`Resolved with Scope Clarification`: التوجيه عبر `external_store_id` مع حصر التسعير الداخلي في `Base Price + Partner Override` وتأجيل `Branch-Specific Pricing`)، و`CONF-06B` (`Resolved — Step 4`: الطباعة والتصدير PDF من المتصفح مفصولة عن معمارية التحليلات).
  - **القرارات التي تبقى مفتوحة صراحةً (`Unresolved`):** `CONF-02 / CONF-03` (آلة حالات دورة الطلب وإدارة الحالة الصادرة)، `CONF-05` (`CASHIER` و`Toggle Permissions`)، `CONF-06A` (آلية عزل قراءات `Analytics` `OLTP vs OLAP`)، `SEQ-02` (العقد الانتقالي لحالة `Handed Over` مع `Analytics/AI`)، و`CONF-07 / DEC-GATE-08` (عملة ومنطقة بذر التطوير `YER` مقابل `SAR`)، إلى جانب بند تنسيق حفظ ومزامنة ملفات `OpenAPI / JSON Schema` ضمن الشريحة `S2-1` — راجع [`docs/decisions/open_decisions.md`](../decisions/open_decisions.md).
  - **حدود `Step 2`:** تقتصر شرائح `Step 2` (`P2-0A`, `S2-1`..`S2-4`) على عقود التبادل الخارجية ومصفوفة القدرات ومراجعة/تطوير التطبيقيْن في المستودع الخارجي المستقل واختبارات التطابق الساكنة المعزولة عند تفويضها، دون تعديل `backend/` أو `Order Core` أو `OpenAPI v2.3.0` أو الترحيلات المجمدة `001–006` (`REV_006`).

---

## 5-E. إغلاق موجات الذكاء التنفيذي (`ORD-IE-REQ-001 v0.3`: `M0` ← `M3`) وحالة الإنتاج (`2026-12-30`)

أُغلقت جميع موجات وثيقة `ORD-IE-REQ-001 v0.3` (`M0` حتى `M3`) ودُمجت رسمياً في `main` وطُبّقت ترحيلاتها على قاعدة البيانات الإنتاجية `ordura-prod` (Supabase):

| رقم PR | الموجة / الشريحة | Merge Commit SHA (تاريخي) | تاريخ الدمج (`UTC`) | الملخص |
| :---: | :--- | :--- | :---: | :--- |
| **PR #41** | **`M0`** — توحيد العقد | `27d53edfc52c48167da9fff882e03de120185ba2` | `2026-12-29T17:54:56Z` | توحيد عقد `OpenAPI v2.4.0` الحتمي وفاحص الانحراف وإغلاق `CONF-07` (`YER` / `Asia/Aden`) |
| **PR #42** | **`M1`** — النواة | `7b09f99bc76aa3bc5da821b560f5ca8ebe07899c` | `2026-12-29T18:47:05Z` | دقة التوقعات (`MAE`/`WAPE`)، صحة ربط الكتالوج (`Mapping Health / OAD-07`)، وبطاقة أداء الشركاء وعمر المستحقات (`Partner Scorecard & Aging`) |
| **PR #43** | **`M1`** — استكمال | `84ede6aa497d69950105384ff0fa78df421231a8` | `2026-12-29T19:07:43Z` | توقع فترات العمل الخمس بتوقيت `Asia/Aden` (`SeasonalNaive(7)`) ومقارنة القنوات |
| **PR #44** | **`M1`** — نزاهة البيانات | `52c6cd03c03546a9ac7a70b441153fc167360edb` | `2026-12-29T23:29:20Z` | حارس حداثة التاريخ التدريبي ونطاق الفروع المربوطة وتوحيد فترات اليمن والفصل الزمني `Live+SIM` |
| **PR #45** | **`M2a` + `Migration 016`** | `e556f28793da7ef8836183dc8d72a92eeb4141d8` | `2026-12-30T08:29:02Z` | جداول اقتصاديات الوحدة، عمولات الشركاء، حماية الهامش، وبنية حالة القرار والتهدئة (`14..30` يوماً) |
| **PR #46** | **`M2b`** — مركز القرار | `7cab2f1565268f9daffa77990dd8d773462f74f4` | `2026-12-30T08:49:41Z` | شاشة `/actions`، موجز المالك اليومي (`4` أسطر عربية بلا LLM وبلا PII)، كشف الشذوذ والانقطاعات التشغيلية الـ `4`، والنفاد الصامت الاستشاري (`IE-CAT-002`) |
| **PR #47** | **`M3` + `Migration 017`** | `67aba27a3c2040f527f3cc41762c6e386ec1a654` | `2026-12-30T09:05:18Z` | حاجز الهامش التحفظي (`Decimal`)، مصفوفة قدرات الشركاء، توصيات `Rules-First v1` في `/actions`، وجدول اللقطة الأساسية المجمّدة (`promotion_baseline_snapshots`) وتبويب «أثر العروض» غير السببي |

### ملخص الحالة الإنتاجية المُدقّقة (`2026-12-30` — قراءة فقط)
- **قاعدة البيانات الإنتاجية (`ordura-prod` / `wkelgjokinaypkwumbyh`):**
  - `public.alembic_version = a3b45f661717 (head)` (`Migration 017`).
  - إجمالي الجداول في `public`: **`51`** (**`50` جدولاً تطبيقياً** + `alembic_version`)، مع **`0`** صفوف تجريبية في الجداول الستة الجديدة.
  - **`ENABLE + FORCE RLS`** على جميع الجداول الستة الجديدة مع سياسات `ordura_app` التي تحظر `ordura.is_platform_admin = 'true'`، وعزل كامل عن واجهة Data API (`PUBLIC/anon/authenticated = false`).
  - صلاحيات `ordura_app` الأقل امتيازاً: `SELECT, INSERT, UPDATE` (بلا `DELETE`) على الجداول الأربعة القابلة للتحديث، و`SELECT, INSERT` فقط على `decision_audit_events` و`promotion_baseline_snapshots` مع مشغّلَي `append-only` (`trg_dae_append_only`, `trg_pbs_append_only`) بدوال مضبوطة بـ **`SET search_path = pg_catalog, public`**.
  - **Supabase Security Advisors:** **`0 ERROR / 0 WARN`** (ملاحظة `INFO` متعمّدة وحيدة للجدول المعزول `partner_api_credentials`).
- **العقد في ذلك التاريخ (`frontend/openapi/ordura_api_v2.4.0.json`):** 77 عملية (2 صحة و75 وظيفية) و123 مخططاً، والأعداد الراهنة في القسم `1` (متحقق منها آلياً عبر `check_api_inventory.py` و`check_openapi_contract.py --check`).
- **دليل التشغيل والتهيئة قبل المناقشة وأول إقفال للتسويات (`2027-01-01`):** راجع [`docs/development/production_operations_runbook.md`](../development/production_operations_runbook.md).

---

## 5-F. المزايا والمراجعات اللاحقة (2026-12-30 إلى 2027-01-01)

### ما أُضيف بعد إغلاق `M3`

| الطلبات | الملخص |
| :--- | :--- |
| 48 إلى 52 | توثيق الإغلاق، وترتيب القائمة، وملخص الطلبات، وإصلاح أخطاء قائمة القرارات |
| 53 إلى 55 | سجل محاكاة 180 يوماً، ونموذج `YemenCalendarRidge`، وطلبات اليوم، ومجاميع صحيحة للفترة المختارة |
| 56 إلى 60 | إدارة المنصة، وشاشة الكاشير الجديدة، وتخطيط موحد للصفحات |
| 61 إلى 64 | شاشة الدخول، وطلب كلمة مرور جديدة |
| 65 و76 | شعارات المطاعم وصور الأصناف، ثم إزالة صفحة مصادر الصور من الواجهات |
| 66 إلى 75 | النظرة العامة، ومركز القرار، والتوقعات، والهدف الشهري، وتنبيه ابتعاد اليوم عن المتوقع، وصفحة التسويات، وإضافة الأصناف وربطها |
| 78 إلى 82 | المراجعات الخمس أدناه، ودُمجت معاً عبر الطلب 83 |

### نتائج المراجعات الخمس

لا ترحيل جديداً ولا مسار API جديداً في أي منها.

**دورة الطلب والكاشير** (81، وOrdura-Partners 23)
- الطلب الذي لم يُقبل خلال 5 دقائق ينبه الكاشير بصوت وشريط، ويعود التنبيه كل 5 دقائق حتى القبول أو الرفض. لا يُرفض أي طلب آلياً. يعمل التنبيه ما دامت شاشة الكاشير مفتوحة.
- يبقى الطلب الجديد 15 ثانية في تطبيق التوصيل، ويمكن للعميل إلغاؤه خلالها فقط. بعدها يصل إلى المنصة، والخادم هو من يمنع الإلغاء.
- يظهر تعارض الحالة عندما يختلف المطعم والتطبيق على نهاية الطلب، وعدد الطلبات المفتوحة يتبع قاعدة شاشة الكاشير نفسها.
- إعادة الضغط بالمفتاح نفسه تعيد النتيجة الأولى، واستخدام المفتاح لحالة أخرى يعيد `409`.

**التسويات والصلاحيات** (78)
- من يملك `users.manage` أو `permissions.manage` من الموظفين يدير موظفي فروعه فقط، ولا يمنح إلا ما يملك.
- سحب `orders.read` يغلق صفحات الطلبات فعلاً. لا يرى دور الكاشير التسويات مهما مُنح من صلاحيات.
- تُرفض مسودة التسوية عند الاعتماد إذا أُلغي أحد طلباتها أو تغير مبلغه. مفتاح دفعة مستخدم بمبلغ آخر يعيد `409`.

**موثوقية التكامل** (80، وOrdura-Partners 22)
- 20 محاولة إرسال خلال نصف ساعة تقريباً بدلاً من 5 خلال 70 ثانية.
- الصنف المرتبط لا يتكرر في التطبيق، والتحديث المرفوض يبقى مرفوضاً عند إعادته، وحالة الطلب لا تعود إلى الخلف، ويبلّغ التطبيق المنصة بالحالة الجديدة.
- تُفحص قدرات كل تطبيق قبل الإرسال. كلا التطبيقين يقبل العروض الأصلية والمجدولة.
- تظهر نتيجة `VERSION_AHEAD` عندما تكون نسخة التطبيق أحدث من نسخة المنصة.

**الأداء والأمان والعزل** (82)
- لم يُعثر على خلل في عزل بيانات المطاعم، ويُفحص العزل الآن في CI على PostgreSQL.
- كل طلب أكبر من 1 MiB يُرفض بالرمز `413`. الدخول محدود بثلاثين محاولة في الدقيقة لكل حساب (`AUTH_LOGIN_ACCOUNT_RATE_LIMIT_MAX_REQUESTS`).
- الحسابات الثقيلة لم تعد توقف بقية المستخدمين. [الأرقام والظروف](../development/load_and_isolation_testing.md).

**التوقعات والتوصيات** (79)
- لم يتغير نموذج التوقع، وأُعيد إنتاج كل أرقام دقته. أُصلحت التنبيهات الكاذبة وتوصيات العروض غير السليمة وقياس أثر العروض.

### الحدود المعروفة

- إيقاف ربط صنف لا يرسل شيئاً إلى التطبيق، فيستمر في بيعه بآخر سعر. لإيقاف البيع يُوقف توفر الصنف قبل فك الربط.
- طلبات المنصة إلى التطبيقين تستخدم المسار الأقدم، فلا تمر بالتحقق الأشد من المتجر والحقول. منع التكرار يعمل في المسارين.
- لا تلتزم المنصة آلياً بمعدل الإرسال وحجم الدفعة المعلنين لكل تطبيق.
- طلب سلّمه التطبيق ولم يغلقه الكاشير يبقى على شاشته، لأن التسوية تحسب ما سلّمه الكاشير فقط.
- طلب يُلغى بعد اعتماد تسويته يحتاج تعديلاً يدوياً في التسوية التالية. وطلب رسوم توصيله أكبر من إجماليه يوقف تسوية فرعه.
- الصلاحية `reports.read` معروضة في القائمة ولا يفحصها أي مسار.
- قواعد العروض لا تعرف الموسم، وتوصيات مركز القرار تقرأ الطلبات الحية وحدها.
- خطة الاستضافة المجانية تنام دون زيارات، فيتأخر الإقفال الآلي للتسويات حتى أول زيارة.

---

## 6. مصفوفة القرارات المعتمدة والمعلقة (Decisions Matrix)

### أ. القرارات المعمارية المعتمدة (Approved Decisions)
1. **`ADR-001` .. `ADR-005`:** نطاق المنصة (`Modular Monolith`), `Webhooks` أولاً، مفاتيح الشركاء ومطابقة الفروع، سجل الأحداث التراكمي وفصل الطوابع الزمنية، والاستعلامات التحليلية المفهرسة المباشرة. `[Approved]`
2. **`ADR-006` و`Backend Architecture & Project Structure v0.1.2`:** طابور PostgreSQL الدائم (`FOR UPDATE SKIP LOCKED`)، كيان `Integration` المؤسسي، بروتوكول المعاملات (`T1/T1r/T2`)، عزل الأدوار التشغيلي الرباعي، وضمان `T45`. `[Approved]`
3. **قرارات تأسيس قاعدة البيانات (`Phase 1`):** `B-1` (تجميد `partner_api_credentials`)، `B-2` (خلو `orders` من التقييمات)، `B-3` (`menu_item_id` اختياري بلا FK)، `D17` (بلا FK على `processing_jobs.order_id` و`order_status_history.{raw_event_id, job_id}`), المفاتيح الأجنبية المركّبة، `Composite PK/FK`, `Fail-Closed RLS`, السجلات التراكمية غير القابلة للتعديل، وحراس `F-01 .. F-14`. `[Approved & Implemented]`
4. **قرارات المرحلة 2:** `UD-P2-01 .. UD-P2-07` الواردة في خطة Phase 2 (`v1.7.0-draft`)، وقرارات Slice 4 (`S4-D1 .. S4-D4`: اشتقاق حالة `raw_events`، حصر المطالبة بـ `PARSE_RAW`، `IN-2`، وجدول الـ `Backoff` الثابت)، وقرارات Slice 5 (`S5-D1 .. S5-D6`: استعلامات `CAS`/إغلاق المحاولات المخصصة لـ `ordura_worker_apply`، جلب `raw_events.received_at` في `TC`، صيغة `FALLBACK_FINGERPRINT`، تحذيرات الحساب الدقيق بـ `Decimal`، توحيد `NFC`/trim وحفظ `item_description`/`options` ورموز `AU-5`، والاعتماد على `Releaser` الدوري بالخيار B) إضافةً إلى معالجتَي `R1` و`R2`، وقرارات Slice 6 (`S6-D1 .. S6-D6`: تقييد `GET /api/v1/branches` بسياق المستأجر والفروع المسندة، وعزل `404`/`403` لـ `GET /api/v1/orders*`، والترقيم والفرز الحتمي لقائمة الطلبات، وتمثيل المبالغ بـ `NUMERIC(14, 3)` واستبعاد `source_extras` من واجهات قراءة Slice 6، وحراسة المصادقة و`RBAC`/`RLS` عبر `ordura_app` المباشر وفق `UD-P2-04 Option A`، وعزل اختبار `Scenario 14(d)` لحارس التراجع المغلق الفشل لـ `Migration 004` تحت `ordura_migrator`). `[Approved & Implemented (Slices 1–6)]`

5. **قرارات `Phase 3 Backend Prep` (`OAD-01 .. OAD-07`):** تطبيع كتالوج حتمي مع حفظ `ZWJ`/`ZWNJ` (`OAD-01`)، `Catalog RBAC` (`OAD-02`)، `Option 1A` لحل الكتالوج قبل `L1` (`OAD-03`)، بقاء `OrderItemDTO` دون `menu_item_id` (`OAD-05`)، بادئة `/api/v1/catalog/` (`OAD-06`)، وتم تنفيذ ما يخص `P3-BP-1..3`. وقرارا التأجيل `OAD-04` (`P3-BP-4 Historical Backfill`) و`OAD-07` (`Alternative A1`: تأجيل `/unmapped-items`) **معتمدان كقرارين لكن غير منفّذين** (انظر `docs/decisions/open_decisions.md §1-A`). `[Approved]`

### ب. القرارات المفتوحة والعناصر المؤجلة للمراحل القادمة (Pending / Deferred)
1. **`OD-01` (`menu_items` / `B-3`):** الأسعار والعملة والتوفر على مستوى الفروع (`Branch-Level Pricing & Availability`) ورموز `SKU`. `[Pending]`
2. **`OD-02` (`branch_partner_mappings`):** علاقة تعدد المتاجر الخارجية للفرع الواحد داخل نفس الـ `Integration` (`1:N` مقابل `1:1`). `[Pending]`
3. **`OD-03` (`branch_partner_mappings` & `ADR-003`):** نطاق حظر إعادة استخدام `external_store_id` عند تعدد التكاملات لنفس المصدر (`integration_id` مقابل `source_id` عالمياً). `[Pending]`
4. **بروتوكول توقيع الـ Webhook الإنتاجي (`OD-07`):** منفّذ باسم `ORDURA-WEBHOOK-v1` (الطلبان 22 و24) ويعمل في الإنتاج بمفتاح مستقل لكل مطعم وشركة. تفاصيله في [render_supabase_deployment.md](../development/render_supabase_deployment.md). لم يُنفَّذ تشفير المفاتيح داخل القاعدة (`AES-256-GCM` وجدول `integration_credentials`)، وتُحفظ المفاتيح في إعدادات الخادم. (`OD-07` مختلف عن `OAD-07`.) `[Implemented; in-database key storage Deferred]`
5. **صيغ تصدير التقارير ومعمارية قراءات التحليلات (`CONF-06B` مقابل `CONF-06A`):** فُصل في `ordura_requirements_baseline_v1_1.md` (`v1.1.1`) بين **`CONF-06B — الطباعة عند الطلب والتصدير بصيغة PDF من المتصفح`** (`Resolved — Step 4`: معتمد للخطوة 4 وفق صلاحيات المستخدم لتفاصيل الطلبات والتقارير وكشوف التسويات، دون إدارة طابعات POS حرارية ودون تصدير/استيراد `Excel/CSV` المستبعدَين) وبين **`CONF-06A — معمارية عزل قراءات التحليلات (`OLTP vs OLAP`)`** (`Unresolved — Parallel Track A`: قيد الحسم المعماري قبل اعتماد أي طبقة تجميع مادية؛ راجع `docs/decisions/open_decisions.md`). `[CONF-06B: Resolved (Step 4) · CONF-06A & Excel/CSV: Unresolved / Deferred]`
6. **تطبيق `Path B` (كان مؤجلاً مع ترحيل `ordura_dev:5432` خارج نطاق إثبات المرحلة 1 المعزولة):** أُنجز لاحقاً `Bootstrap` لقاعدة التطوير `ordura_dev @ 127.0.0.1:5432` حتى `REV_006` والتحقق من الأدوار الثمانية و`alembic check` ضمن ملحق التحقق الحي لـ `Pre-Phase 3 Slice 3`، بينما يظل `Path B` مؤجلاً خارج النطاق الحالي. `[Path B: Deferred · ordura_dev REV_006: Completed in Slice 3]`

---

## 7. آخر نقطة توقف (سجل تاريخي حتى 2026-12-26)

- **الوضع التاريخي على `origin/main` (`2026-12-15`):** اكتمل دمج **PR #1** و**PR #2** (`Phase 0.5`, `Phase 1`, `Phase 2 Slices 1–6`) وإغلاق تسليم المستودع الرسمي مع بقاء تغيير ظهور المستودع (`Public — temporary administrative state; owner action pending to restore Private.`) إجراءً إدارياً مستقلاً لدى المالك.
- **الوضع المدمج المعتمد في `main` (`Merged-Only Status` — المعالم الموثّقة حتى PR #17 واعتماد `v1.1.1` وسياسة `Documentation SSOT`):**
  - أُغلقت `Phase 3 Backend Prep` ودُمجت رسمياً في `main` عبر **PR #6** (`1745062`)، و**PR #7** (`e51592c` — شرائح `P3-BP-1..3` وعقد الـ API `v2.3.0` بـ `21` عملية OpenAPI)، و**PR #8** (`9e347f8` — حزمة اختبارات PostgreSQL الحية الـ `13`)، تلاها **PR #9** (`8066ca7` — دليل الاختبارات الحية `phase3_live_postgresql_test_runbook.md`).
  - دُمج **PR #10** (`658189ff60665b4d0950635f88633e4ffd9f3af4`) مضيفاً حزمة **`Frontend Foundation Handoff v1.1`**.
  - دُمج **PR #11** (`02546f2` — `.gitattributes` و[`scripts/run_offline_tests.py`](../../scripts/run_offline_tests.py) ودليل [`ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md)) و**PR #12** (`b0d3396` — مواءمة الوثائق وإضافة [`.github/workflows/offline_ci.yml`](../../.github/workflows/offline_ci.yml) و[`.github/PULL_REQUEST_TEMPLATE.md`](../../.github/PULL_REQUEST_TEMPLATE.md)) ضمن مسار التوثيق وقابلية إعادة التشغيل و`Offline CI`.
  - دُمج **PR #13** (`b85c77a` — `docs/ssot-merged-only-documentation-governance`) كمعلم حوكمة توثيق مستقل لترسيخ سياسة **`Merged-Only SSOT Governance`** ومنع بصمات `SHA` العائمة في الوثائق النشطة.
  - دُمج تطبيق الواجهة الأمامية العربية **`Phase 3 Frontend Baseline — Arabic RTL SPA`** (`React 19 + TypeScript + Vite`) وسير عمل [`.github/workflows/frontend_ci.yml`](../../.github/workflows/frontend_ci.yml) عبر **PR #14** (`6a46802`), وتبعه إصلاح استقرار الاختبارات **PR #16** (`dc7fcdd` — `DEF-TEST-01`) وإصلاح سباق الخروج **PR #17** (`ddc8539` — `Logout 401 Race`؛ إجمالي **`203` اختبارات `Vitest`**)، وأُغلق **`Step 1`** رسمياً بالحالة **`CLOSED WITH DOCUMENTED EXCEPTION`** (القسم `5-D`).
  - اعتُمد مرجع المتطلبات [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) مرجعاً نشطاً لتحديد نطاق **`Step 2 — Partner Simulator Contracts & Capability Verification`** (`P2-0A`, `S2-1`..`S2-4`) وسجل القرارات المحسومة وغير المحسومة (`§13.1`) وحدود التنفيذ والدمج (`§14`).
  - اجتياز بوابة التحقق الحي `B0-Template → B0 → B1 → B2` (`13/13 PASS` في `B1` عبر `AUTH02` و`AUTH03` + `23/23` انحدار إلزامي، وحزمة أدلة `B2 v2` بـ `SHA-256: 4994925E3C824E666963C94599EAE0B66F72D7F2F1363DE6D5F8AF9732614DB3`) وقع **قبل دمج PR #8** بتاريخ `2026-12-18`، ولم تُعِد PR #8 أو PR #11 أو PR #12 تشغيل الاختبارات الحية.
  - حالة البيئة الموثّقة عند إغلاق `B2`: `ordura_test` نظيفة على `REV_006` (`24` جدولاً تطبيقياً فارغاً)، القالب `ordura_test_rev006_template` دون تغيير، PostgreSQL المعزول متوقف، المنفذ `15432` محرّر، و`ordura_dev:5432` منفصلة تماماً ولم تُفتح لها أي اتصالات في تلك البوابة. لم تُنشأ `Migration 007`، وما زال `P3-BP-4` و`/unmapped-items` (`OAD-07 A1`) مؤجّلَين (`Deferred`).
  - **قاعدة التفويض والانتقال بين المراحل (`Authorization Boundary`):** الجاهزية التقنية أو اكتمال مرحلة أو دمج PR لا يمنح تفويضاً تلقائياً لبدء مرحلة أو شريحة لاحقة. يتطلب التنفيذ تفويضاً صريحاً ومستقلاً من مالك المشروع. *(وتسجّل هذه الوثيقة الحالة المدمجة في `main` فقط، ولا تُعرض الفروع البعيدة غير المدمجة مثل `origin/feat/ws4-ai-pipeline-and-synthetic-data` باعتبارها جزءاً من `main`.)*
- **الوضع التاريخي على `main` (`2026-12-17` — إغلاق `Pre-Phase 3 Gate` عبر PR #3):**
  - دُمج **PR #3** رسمياً في `main` بحالة `merged = true` باستخدام `Create a merge commit` بالـ Merge Commit الكامل: **`802df158582d64a2899dd844da417a2332d1d0b3`** (`2026-12-17T04:04:42+03:00`)، دامجاً جميع شرائح `Pre-Phase 3 Gate` (`Slice 1 @ 2707dfa`, `Slice 2 @ 281a8eb`, `Slice 3 @ 7ee43b0`, `Slice 4 @ a5477b5`) وCommit التصحيح التوثيقي (`e3b2e88`).
  - أُغلقت بوابة **`Pre-Phase 3 Gate (Slices 1–4)`** رسمياً بحالة **`Closed — Completed & Merged`** استناداً إلى التحقق الحي الموثّق لـ `Migrations 005–006` على `ordura_test @ 127.0.0.1:15432` (تقرير Slice 2: ترقية حية `REV_005 → REV_006` و`alembic current`/`alembic check` واختبارات التراجع وإعادة الترقية) وعلى `ordura_dev @ 127.0.0.1:5432` (ملحق Slice 3: Bootstrap حتى `REV_006` والأدوار الثمانية و`alembic check`)، وإلى نتائج الاختبارات الموثّقة وفق نطاقها (`235 passed` في مصفوفة `Offline Regression` المعتمدة، و`6/6 PASS` في `Live RLS Smoke Test` لـ Slice 4، واجتياز اختبارات Slice 4 المركّزة و`API Inventory Drift Check`).
  - **حالة المرحلة التالية وقتها (`2026-12-17`):** لم يبدأ تنفيذ **`Phase 3`** آنذاك؛ وقد أُغلقت **`Phase 3 — Backend Prep`** لاحقاً كما في البند الأعلى.

---

## 8. تسلسل المراحل كما كان مخططاً (سجل تاريخي حتى 2026-12-26)

> نُفذت الخطوات 2 إلى 6 ومسارا التحليلات والتوقعات بعد كتابة هذا القسم، راجع `5-E` و`5-F`. المتبقي في [tasks/todo.md](../../tasks/todo.md).

- **الحالة (Status):** **`Phase 3 Backend Prep: COMPLETED — APPROVED — VERIFIED & MERGED IN MAIN (PR #7 @ e51592c & PR #8 @ 9e347f8)` · `Phase 3 Frontend Baseline (Arabic RTL SPA & Frontend CI): MERGED IN MAIN (PR #14 @ 6a46802, PR #16 @ dc7fcdd, PR #17 @ ddc8539 — 203 Vitest)` · `Step 1 (Frontend Re-verification & Live Integration): CLOSED WITH DOCUMENTED EXCEPTION` · `Requirements Baseline v1.1.1: Adopted` · `Step 2 (Partner Simulator Contracts & Capability Verification): Scoped (S2-1..S2-4)`** (يتطلب أي تنفيذ تفويضاً صريحاً ومستقلاً من مالك المشروع) *(الحالة التاريخية السابقة في `2026-12-17`: `Pre-Phase 3 Gate (Slices 1–4): Closed — Completed & Merged (PR #3 @ 802df158582d64a2899dd844da417a2332d1d0b3)`)*
- **المراحل والحزم المكتملة والمدموجة رسمياً في `main` (سجل تاريخي؛ أحدث `HEAD SHA` في `Git`/`GitHub`):** `Phase 0.5`، `Phase 1`، `Phase 2 (Slices 1–6)` (**PR #1** / **PR #2**)، **`Pre-Phase 3 Gate (Slices 1–4)`** (**PR #3** @ `802df158582d64a2899dd844da417a2332d1d0b3` / **PR #4** @ `c5f71fd`)، خطة `Phase 3 Backend Prep v1.0.3` (**PR #5** @ `d93f8bd`)، مواءمة التوثيق (**PR #6** @ `1745062`)، **`Phase 3 Backend Prep`** (**PR #7** @ `e51592c` و**PR #8** @ `9e347f8`)، دليل الاختبارات الحية (**PR #9** @ `8066ca7`)، حزمة التسليم التوثيقية للواجهة (**PR #10** @ `658189f`)، تثبيت اختبارات `Offline` على Windows ودليل `ordura_test_isolated_setup.md` (**PR #11** @ `02546f2`)، مواءمة الوثائق و`Offline CI` وقالب PR (**PR #12** @ `b0d3396`)، حوكمة `Merged-Only SSOT` (**PR #13** @ `b85c77a`)، ودمج تطبيق الواجهة الأمامية `React 19 SPA` و`Frontend CI` واستقرار الاختبارات والخروج (**PR #14** @ `6a46802`، **PR #16** @ `dc7fcdd`، **PR #17** @ `ddc8539`)، واعتماد مرجع المتطلبات [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`).
- **`Phase 3 — Backend Prep` (`COMPLETED — APPROVED — VERIFIED & MERGED IN MAIN`):**
  1. **`P3-BP-1`** — `Catalog Normalization` + `Menu Items CRUD` + `Admin RBAC` + `GAP-06` (`0ca6f6f`، مدمج في `main` عبر **PR #7**).
  2. **`P3-BP-2`** — `Trusted Stores & Partner Mapping Management (Option A)` (`4ec3e84`، مدمج في `main` عبر **PR #7**).
  3. **`P3-BP-3`** — `Trusted Store Propagation & APPLY_EVENT Catalog Resolution (Option 1A)` (`6e375a3` + توافق `HTTP 422` `2db0447`، مدمج في `main` عبر **PR #7**). وحزمة اختبارات PostgreSQL الحية الـ `13` مدمجة في `main` عبر **PR #8** (`063e88a` / `9e347f8`)، مع توثيق تشغيلها في [`docs/development/phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md)؛ وقد اجتازت بوابة التحقق الحي `B0-Template → B0 → B1 → B2` قبل PR #8 (القسم `5-C`).
- **التسلسل التنفيذي التالي وفق مرجع المتطلبات `v1.1.1` (خاضع لتفويض مستقل وبوابات القرار المعماري):**
  - **`Step 2 — Partner Simulator Contracts & Capability Verification` (`S2-1 .. S2-4`):** صياغة عقود الشريكين الثنائية ومصفوفة القدرات (`S2-1` داخل `docs/` في ORDURA شاملةً تنسيق حفظ ومزامنة ملفات `OpenAPI / JSON Schema`)، ومراجعة وتطوير تطبيقي `Partner A` و`Partner B` القائمين في مستودع الشركاء الخارجي المستقل (`S2-2` و`S2-3`)، واختبارات التطابق التعاقدي الساكنة المعزولة عند الحاجة وبشرط تفويض مستقل لأي تحديث في سجل الاختبارات (`S2-4`) — **دون لمس أي أصل مجمد من الـ `21` ودون تعديل `backend/` أو `OpenAPI v2.3.0` أو `REV_006`**.
  - **`Steps 3–7` والمساران الموازيان (`Analytics` و`AI / Forecasting`) — `Not yet merged into main`:** دورة حياة الطلب الداخلية حتى `Handed Over` (`Step 3` — تتطلب حسم `CONF-02 / CONF-03` وإصدار قرار معماري تسلسلي جديد يُحدَّد رقمه بعد التحقق من `docs/decisions/` عند إعداد طلب الدمج وترحيل `Migration 007` عند الحاجة)، وتجربة الكاشير التفاعلية والطباعة/التصدير PDF من المتصفح (`CONF-06B`) ودور `CASHIER` و`Toggle Permissions` (`Step 4` — يتطلب حسم `CONF-05`)، وتكامل الكتالوج الصادر عبر `Outbox/Retry` بنموذج `Base Price + Partner Override` (`Step 5` — `CONF-04`)، والتسويات الأولية (`Step 6`)، والمساران الموازيان `Analytics` (`CONF-06A`, `SEQ-02`) و`AI / Forecasting` (`SEQ-02`)، والاختبار الشامل واختبار الحمل `>= 10,000` طلب/يوم (`Step 7`).
- **التصنيف الصريح للمؤجلات والأعمال المستقبلية على خط الأساس الحالي (`REV_006`):**
  - **`Deferred`:** تأكيد التسليم النهائي للعميل، تتبع السائقين/`GPS`، صيغ العمولات والرسوم، جهة تحمل الخصم، تصدير/استيراد كشوف `Excel/CSV` الآلي، `Branch-Specific Pricing` (`OD-01` / `CONF-04`)، المرتجعات المعقدة بعد التسليم، `OD-05` (التقييمات)، `Partner C`، `P3-BP-4 — Historical Backfill` (`OAD-04`)، `GET /api/v1/catalog/unmapped-items` (`OAD-07 A1`)، وأي `Migration 007` قبل اعتماد قرارها المعماري في `Step 3+`.
  - **`Future Work`:** لوحة `PLATFORM_SUPER_ADMIN` الكاملة، أدوات `TM` (`replay`/`resolve_review`)، `Purger`، `OD-07`، `OD-08`، التكاملات التجارية الحقيقية، ومحددات المعدل الموزعة.
  - **`Current Frozen ADR-001 Baseline vs Step 3+ Expansion`:** تبقى قيود `ADR-001` نافذة على شيفرة `backend/` الحالية في `REV_006` حتى يصدر قرار معماري تسلسلي جديد معتمد في `Step 3+`؛ بينما يظل عدم وجود اشتراكات أو فوترة تجارية ثابتاً خارج النطاق دائماً.
- **إجراء إداري مستقل معلّق لدى المالك:**
  - تبقى حالة ظهور المستودع على GitHub مؤقتاً **`Public — temporary administrative state; owner action pending to restore Private.`** بانتظار إجراء مالك المستودع (`Abdulrahman-Alsaqqaf`).

