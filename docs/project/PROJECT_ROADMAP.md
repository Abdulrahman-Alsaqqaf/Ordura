# خارطة طريق مشروع ORDURA (Project Roadmap)
> **مسار التنفيذ التراكمي من التأسيس حتى العرض السحابي التجريبي (Phases 0 to 6)**\
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **الإصدار:** `2.6.0` (مواءمة مع الحالة الفعلية المدمجة في `main` حتى `ADR-007` و`ADR-008` و`Migrations 001–015` و`65` عملية OpenAPI؛ مع حفظ السجل التاريخي أدناه دون `SHAs` متغيرة) | **تاريخ التحديث:** `2026-12-29` | **فلسفة التطوير:** شرائح رأسية رشيقة (`incremental-implementation` و`TDD`)\
> **حزمة التقنيات:** FastAPI + PostgreSQL 17/18 + React 19/TypeScript/Vite (Arabic-First RTL SPA) + Pandas + SeasonalNaive(7)/StatsForecast/Scikit-learn\
> **مرجع المتطلبات المعتمد والحالة التشغيلية:** لتفاصيل المتطلبات (`v1.1.1`) راجع [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md)؛ ولمعرفة الحالة التشغيلية الراهنة المدمجة في `main` راجع [`PROJECT_STATUS.md`](./PROJECT_STATUS.md). *(المتبقي حالياً يتعقّب في [`tasks/todo.md`](../../tasks/todo.md): تطبيق `Migration 015` على Supabase، مراقبة أول إقفال آلي لـ `settlement_automation` بعد `2026-12-31 21:00 UTC`، القيد العكسي للدفعات وصلاحية الطباعة، التحقق البصري على الجوال، قرار الاستضافة المستمرة، واختبار التحمل السحابي.)*

---

## 1. المخطط العام للمراحل والحالة الفعلية (Phase Dependency Graph)

```text
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 0 & 0.5: Local Foundation & Isolated PoC Gate                  │ [Implemented (Completed)]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 1: Database Foundation, 7 Isolated Roles & FORCE RLS (001–003) │ [Implemented (Completed & Approved)]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 2: Backend Core, Intake, PG Queue Worker & Read APIs (004)     │ [Implemented (Completed & Integrated)]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Pre-Phase 3 Gate: Stabilization & Readiness (Slices 1–4; 005–006)    │ [Closed — Completed & Merged (PR #3)]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 3 Backend Prep: P3-BP-1..3 + Live Suite (PR #7 & PR #8)        │ [CLOSED — VERIFIED & MERGED IN MAIN]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 3 Frontend Baseline: Arabic RTL SPA (PR #14/#16/#17; Step 1*)  │ [Merged in main — Step 1 Closed*]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Accelerated MVP Steps 2–7 & Parallel Tracks A/B (Baseline v1.1.1)    │ [Step 2 Scoped · Steps 3–7 Planned]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 4: 180-Day Synthetic Historical Data & Analytics / BI          │ [Parallel Track A — Not Yet Merged]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 5: Demand Forecasting & Rules-First v1 Recommendations         │ [Parallel Track B — Not Yet Merged]
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Phase 6: Cloud Demo Deployment (Docker + HTTPS) & Final Polish       │ [Planned — Not Yet Merged into main]
└──────────────────────────────────────────────────────────────────────┘
```

> **`*Step 1` (`Frontend Re-verification & Live Integration`):** أُغلق رسمياً بالحالة **`CLOSED WITH DOCUMENTED EXCEPTION`** (التفاصيل التشغيلية في [`PROJECT_STATUS.md`](./PROJECT_STATUS.md) و[`ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) `§12`). تظل القرارات المعمارية المجمدة `ADR-001`..`ADR-006` وسلسلة الترحيلات `001–006` (`REV_006`) قائمة دون تعديل إلى أن يُعتمد قرار معماري تسلسلي جديد في `Step 3+`.

---

## 2. تفصيل المراحل وحالتها الفعلية (Phase Specifications)

---

### المرحلة 0 و0.5: التأسيس والبنية التحتية المحلية وبوابة PoC (Foundation & PoC Gate)
* **الحالة:** `Implemented (Completed)`
* **المخرجات المحققة:**
  - بيئة بايثون `3.13.1` المحلية على العتاد المباشر مع `PostgreSQL 18.4`، ونواة `FastAPI`، ومساري فحص الصحة `/health` و`/api/v1/health`.
  - حارس العزل `tests/db_guard.py` (المنفذ المعزول `15432` وحظر `5432`/`ordura_dev`) وبوابة `Phase 0.5 PoC` ووثائق المعمارية وسجلات `ADR-001` إلى `ADR-006`.

---

### المرحلة 1: تأسيس قاعدة البيانات والأدوار المعزولة وعزل المستأجرين (Database Foundation)
* **الحالة:** `Implemented (Completed & Approved)`
* **المخرجات المحققة:**
  - `18` نموذجاً في `SQLAlchemy 2.0` وسلسلة الترحيلات المجمدة `001 → 002 → 003` (شاملة كيان `Integration` المؤسسي وفق `ADR-006` وعلاقة `1:N` في `branch_partner_mappings` وتجميد `partner_api_credentials`).
  - فصل `7` أدوار PostgreSQL بأقل الصلاحيات عبر `Bootstrap Path A` وتفعيل `ENABLE + FORCE RLS` مع حراس `F-08 .. F-14` (`ordura_app` المباشر بلا `SET ROLE`) واستيفاء معايير القبول `AC-DB-01 .. AC-DB-12`.

---

### المرحلة 2: نواة الـ Backend ومعالجة الطلبات (Backend Core & Order Processing — Slices 1–6)
* **الحالة:** `Implemented (Completed & Integrated on main)`
* **المخرجات المحققة:**
  - `Migration 004` (`order_content_revisions`, `order_content_revision_items` وبوابة `T2` للاستبدال).
  - محولات نقية مستقلة للشريكين `Partner A` و`Partner B` مع سجل محولات مغلق الفشل.
  - بوابة استقبال موحدة (`POST /api/v1/ingest/{source_code}`) وإيصال مقيّد النطاق (`GET /api/v1/ingest/events/{raw_event_id}`) بمصادقة محاكيات التطوير `ORDURA-DEV-AUTH-v1`.
  - طابور PostgreSQL الدائم (`processing_jobs`) وعامل `WorkerRuntime` (`PARSE_RAW`, `APPLY_EVENT`, `Reaper`, `Releaser`, `Sweeper`) مع `content_hash v1` و`Freshness Decision Tree` و`SAVEPOINT Option B`.
  - واجهات قراءة لوحة المطعم (`GET /api/v1/branches`, `/orders`, `/orders/{order_id}`, `/orders/{order_id}/history`) وتوثيق العقد في `docs/api/phase2_backend_api_contract.md`.

---

### بوابة ما قبل المرحلة 3: التثبيت والجاهزية المشتركة (`Pre-Phase 3 Gate — Slices 1–4`)
* **الحالة:** **`Closed — Completed & Merged (PR #3 @ 802df158582d64a2899dd844da417a2332d1d0b3)`** — أُغلقت البوابة رسمياً في `2026-12-17` بعد دمج الشرائح الأربع (`Slice 1 @ 2707dfa` و`Slice 2 @ 281a8eb` و`Slice 3 @ 7ee43b0` و`Slice 4 @ a5477b5` وCommit التصحيح التوثيقي `e3b2e88`) وتوثيق التحقق الحي لـ `Migrations 005–006` (انظر التمييز بين البيئات في `PROJECT_STATUS.md §5-B`).
* **المخرجات حسب الشرائح:**
  1. **Slice 1 — Canonical Catalog DB Foundation (`2707dfa`):** إصلاح `DEF-09` في `RawEvent` وتصميم `Migration 005` لجداول `menu_items` و`partner_menu_item_mappings` والقيود المركبة و`RLS` (متحقق منها Offline عند كتابتها؛ ووُثّق لاحقاً تطبيقها الحي ضمن إغلاق هذه البوابة، ثم على القالب `REV_006` ضمن بوابة التحقق الحي لـ `Phase 3 Backend Prep` — انظر القسم التالي).
  2. **Slice 2 — Auth & Security Stabilization (`281a8eb`):** `DEF-01 / MR-03`, `DEF-02` (`CORS_ORIGINS`), `DEF-03` (Argon2id خارج حلقة الأحداث، Rate Limiting محلي، منع التعداد، منع 500 على UUID غير صالح)، `HttpOnly` Refresh Cookie + Double-Submit CSRF + `POST /api/v1/auth/logout` + `Migration 006` (جلسات المصادقة والتدوير الذري وكشف إعادة الاستخدام).
  3. **Slice 3 — Worker & Developer Runtime (`7ee43b0`):** `DEF-04` (واجهة CLI للعامل `python -m backend.app.workers` وعزل الاستثناءات والإيقاف اللطيف)، `DEF-05` (عدالة `Releaser` لتجاوز 200 مفتاح دون تجويع)، `DEF-06` (نطاقات بريد تطويري مقبولة لـ `EmailStr`)، و`DEF-07` (`scripts/bootstrap_dev_database.py` و`scripts/seed_dev_database.py`).
  4. **Slice 4 — API Readiness & Documentation Alignment (`a5477b5` — `Closed — Completed & Merged (PR #3)`):** إضافة `tenant_name` إلى `GET /api/v1/auth/me`، وبناء المسار الآمن `GET /api/v1/integrations/active` (`ActiveIntegrationSummaryDTO` دون أي أسرار)، وتوحيد جرد الـ API مع فاحص الانحراف الآلي `scripts/check_api_inventory.py`، ومواءمة البيانات الوصفية للوثائق الوصفية.
* **شرط الانتقال إلى المرحلة 3 (`مُستوفى`):** أُغلقت مراجعة المعماري لـ Slice 4 ودُمج `PR #3` وأُغلقت البوابة؛ ثم نُفّذت `Phase 3 Backend Prep` واجتازت بوابة التحقق الحي المستقلة (انظر القسم التالي).

---

### المرحلة 3: لوحة تحكم المطعم العربية وتسلسل متطلبات `v1.1.1` (`Phase 3 — Arabic Restaurant Dashboard & Baseline v1.1.1`)
* **الحالة العامة:** `Phase 3 Backend Prep: CLOSED — APPROVED — VERIFIED & MERGED IN MAIN (PR #7 & PR #8)` · `Offline Reproducibility, Documentation Alignment & Offline CI: Merged (PR #11 & PR #12)` · `Merged-Only SSOT Documentation Governance: Merged (PR #13)` · `Phase 3 Frontend Baseline (React 19 RTL SPA + Frontend CI / 203 Vitest): MERGED IN MAIN (PR #14, PR #16, PR #17)` · `Step 1 (Frontend Re-verification & Live Integration): CLOSED WITH DOCUMENTED EXCEPTION` · `Step 2 (Partner Simulator Contracts & Capability Verification): Scoped (P2-0A, S2-1..S2-4)`.
* **التبعيات والانتقال:** دُمجت الواجهة الأمامية التأسيسية (`React 19 + TypeScript + Vite` مقابل عقد `API v2.3.0`) وأُغلق `Step 1` بالاستثناء الموثّق؛ ويوجه مرجع المتطلبات [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) خطوات التوسعة التشغيلية (`Steps 2–7` والمسارين الموازيين `A/B`). لا يمنح اكتمال أي مرحلة أو دمج أي PR تفويضاً تلقائياً لبدء الشريحة التالية. لمعرفة الحالة التشغيلية المدمجة وسجل الـ `PRs`، راجع [`PROJECT_STATUS.md`](./PROJECT_STATUS.md).

#### أ. `Phase 3 Backend Prep` — `CLOSED — APPROVED — VERIFIED & MERGED IN MAIN`

| الشريحة / الحزمة | النطاق | الدمج في `main` | الحالة |
| :--- | :--- | :--- | :---: |
| **`P3-BP-1`** (`0ca6f6f`) | `Catalog Normalization` (`OAD-01`) + `Menu Items CRUD` + `Admin RBAC` (`OAD-02`) + `GAP-06` + اختبارات `Offline` (`7`) | **PR #7** (`e51592c`) | `Merged in main` |
| **`P3-BP-2`** (`4ec3e84`) | `Trusted Stores & Partner Mapping Management` (`Option A`؛ `/unmapped-items` خارج النطاق وفق `OAD-07 A1`) + اختبارات `Offline` (`5`) | **PR #7** (`e51592c`) | `Merged in main` |
| **`P3-BP-3`** (`6e375a3` + `2db0447`) | `Trusted Store Propagation & APPLY_EVENT Catalog Resolution` (`Option 1A` — `OAD-03`) + توافق `HTTP 422` + اختبارات `Offline` (`5`) | **PR #7** (`e51592c`) | `Merged in main` |
| **حزمة التحقق الحي (`13` اختباراً)** (`063e88a`) | `tests/test_phase3_live_catalog_and_apply_event_gate.py` + تسجيلات `tests/conftest.py` (`PER_TEST_REQUIRED_DSNS`) | **PR #8** (`9e347f8`) | `Merged in main` |

* **سجل المعالم التاريخية المدمجة في `main` (التفاصيل الكاملة في [`PROJECT_STATUS.md`](./PROJECT_STATUS.md)):**
  - **PR #6** (`1745062d32d802d3b2d2d1529d73913ae4ef52c3`): مواءمة التوثيق بعد إغلاق البوابة (`Documentation Alignment`).
  - **PR #7** (`e51592c5c2deb32550cdd681e6e75502dbb888d4`): دمج `P3-BP-1..3` واختبارات `Offline` الخاصة بها وتحديث عقد الـ API (`v2.3.0` — `21` عملية OpenAPI: `2` صحة + `19` أعمال وظيفية).
  - **PR #8** (`9e347f8e1914eb2615ebda7a093299aee72a7298`): دمج حزمة اختبارات PostgreSQL الحية الـ `13` في `main`.
  - **PR #9** (`8066ca7082ac76cad6786e42a5d8c94ae658f836`): مواءمة الحالة بعد الدمج وإضافة دليل التشغيل [`docs/development/phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md).
  - **PR #10** (`658189ff60665b4d0950635f88633e4ffd9f3af4`): إضافة حزمة تسليم وتوثيق الواجهة الأمامية **`Documentation Handoff v1.1`** (`frontend/README.md`, `frontend/teammate_handoff_v1.1.md`, `frontend/openapi/ordura_api_v2.3.0.json`) — حزمة توثيق فقط في `main`.
  - **PR #11** (`02546f2f66f15ea548cd98da90f29ffab6659f39`): تثبيت قابلية إعادة تشغيل اختبارات `Offline` على Windows (`.gitattributes`, `scripts/run_offline_tests.py` لـ `200` دالة أساسية، ودليل [`docs/development/ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md)) دون تشغيل اختبارات `Live` أو تهيئة قاعدة حية ضمن PR #11.
  - **PR #12** (`b0d3396413bedf033b0cd25c8a22387d66e1ce42`): مواءمة الوثائق النشطة وإضافة `.github/workflows/offline_ci.yml` و`.github/PULL_REQUEST_TEMPLATE.md` وتوضيح سياسة `main` مقابل حماية GitHub دون أي تغيير برمجي أو معماري.
  - **PR #13** (`b85c77afce3dbb502f367382068b1ce1a918c767`): ترسيخ حوكمة `Merged-Only SSOT` في الوثائق النشطة.
  - **PR #14** (`6a468022fb1f08b261f8eb68058bb6f38074bcd0`)، **PR #16** (`dc7fcddfaa71fcb4145547e5dc55a22e298bba6a`)، و**PR #17** (`ddc853914e68457f2dc048a7d438332b6b2b0745`): دمج تطبيق `React 19 RTL SPA` وسير عمل `.github/workflows/frontend_ci.yml` واستقرار الاختبارات وتسجيل الخروج (`203` اختبارات `Vitest`).
* **بوابة التحقق الحي لـ PostgreSQL (`B0-Template → B0 → B1 → B2`) — `CLOSED — PASS` (نُفِّذت قبل PR #8):** `B0-Template` PASS (بناء القالب `ordura_test_rev006_template` على `REV_006`) → `B0` PASS (فحص قراءة فقط للهوية والأدوار و`RLS`) → `B1` PASS (`13/13` اختباراً حياً عبر `AUTH02` و`AUTH03` + `23/23` انحدار إلزامي في `AUTH03`) → `B2` PASS (`Final Clean Restore` وإيقاف PostgreSQL المعزول). حدث نجاح `B1` هذا **قبل دمج PR #8** ولم يُعِد PR #8 تشغيل الاختبارات الحية. التفاصيل في [`PROJECT_STATUS.md`](PROJECT_STATUS.md) (`§5-C`)، ودليل التشغيل المستقل في [`docs/development/phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md).
* **حدود النطاق:** هذا الإغلاق والدمج يخصان `Phase 3 Backend Prep` فقط، ولا يعنيان تنفيذ الواجهة الأمامية أو التحليلات أو `Historical Backfill`. لم تُنشأ `Migration 007`؛ تبقى `Migrations 001–006` (`REV_006 = b2c3d4e5f606`) السلسلة المعتمدة.
* **المؤجَّل بوضوح (غير منفّذ):** `P3-BP-4 — Historical Backfill` (`OAD-04`)، ومسار `GET /api/v1/catalog/unmapped-items` (`OAD-07 A1`)، وأي `Migration 007` مستقبلية (تحتاج قراراً معمارياً مستقلاً).

#### ب. `Phase 3 Frontend Baseline` — `Merged in main (PR #14, PR #16, PR #17 · Step 1: CLOSED WITH DOCUMENTED EXCEPTION)`
* **المنجز والمدمج فعلياً في `main`:** تطبيق `React 19 + TypeScript + Vite` (`Arabic-First RTL SPA`) مقابل عقد `API v2.3.0` (`21` عملية OpenAPI)، مع `.github/workflows/frontend_ci.yml` و**`203` اختبارات `Vitest`** (`26` ملفاً)، وتوكنات التصميم المنفّذة حالياً في الكود (`currently implemented design tokens` في `frontend/src/styles/tokens.css`: `#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316`), ويشمل:
  - تسجيل الدخول وإدارة الجلسات (`access_token` في الذاكرة + `HttpOnly` Refresh Cookie + CSRF + حماية الخروج من سباق `401`).
  - تجربة `ORDURA Restaurant` (مستكشف الطلبات، تفاصيل الطلب، الخط الزمني للحالات، الفروع، التكاملات النشطة، وإدارة `menu_items` وروابط أصناف `Partner A/B`).
  - تجربة `ORDURA Cashier` التأسيسية للقراءة فقط وفصلها عن POS المحلي، وتجربة `ORDURA Platform Admin` المعزولة عن مسارات المستأجرين، وشاشتَي الحجز `/analytics` و`/forecasting` دون أرقام وهمية.
  - إغلاق **`Step 1 (Frontend Re-verification & Live Integration)`** بالحالة **`CLOSED WITH DOCUMENTED EXCEPTION`** (راجع [`PROJECT_STATUS.md`](./PROJECT_STATUS.md) `§5-D`).
* **توسعات المنتج المعتمدة في [`docs/planning/ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`) (`Steps 2–7`):**
  - **`Step 2 — Partner Simulator Contracts & Capability Verification` (`P2-0A`, `S2-1`..`S2-4`):** مراجعة ومواءمة تطبيقي `Partner A` و`Partner B` القائمين في مستودع الشركاء الخارجي المستقل (`CONF-01`)، وتثبيت عقود `Inbound/Outbound` ومصفوفة القدرات ومغلف `Ack/Error` دون تعديل `backend/` أو `REV_006`.
  - **`Steps 3–7` (مشروطة ببوابات القرار المعماري وإصدار قرار معماري تسلسلي جديد يُرقَّم بعد التحقق من `docs/decisions/` عند إعداد طلب الدمج قبل أي تعديل في `backend/` أو إنشاء `Migration 007`):** دورة حياة الطلب الداخلية حتى `Handed Over` (`Step 3`)، الكاشير التشغيلي والطباعة/التصدير PDF من المتصفح (`CONF-06B`) ودور `CASHIER` و`Toggle Permissions` (`Step 4`)، مزامنة الكتالوج الصادرة عبر `Outbox/Retry` بنموذج `Base Price + Partner Override` مع توجيه `external_store_id` (`Step 5` — `CONF-04`)، التسويات المالية الأولية (`Step 6`)، والاختبار الشامل واختبار الحمل `>= 10,000` طلب/يوم (`Step 7`).

---

### المرحلة 4: البيانات الاصطناعية التاريخية والتحليلات وذكاء الأعمال (`Historical Data & Analytics/BI`)
* **الحالة:** `Planned — Not yet merged into main`
* **المخرجات المخططة:**
  - مولّد بيانات تاريخية اصطناعية حتمي لأفق **180 يوماً** بمسار هجين (آخر `24–72` ساعة عبر `HTTP Intake + WorkerRuntime`، والأقدم عبر محمّل تاريخي مضبوط `Fail-Closed` يحترم محولات الشركاء وقواعد `Order Management` و`RLS`).
  - واجهات التحليلات و`BI` عبر استعلامات SQL مباشرة مفهرسة (`ADR-005`) مع شارة واضحة للبيانات الاصطناعية.
  - تفعيل تبويب التحليلات والرسوم البيانية (`ECharts`) في الواجهة الأمامية.

---

### المرحلة 5: التنبؤ بالطلب والتوصيات الترويجية (`ML Forecasting & Rules-First Recommendations`)
* **الحالة:** `Planned — Not yet merged into main`
* **المخرجات المخططة:**
  - التنبؤ بحجم الطلب على مستوى الفرع والأصناف انطلاقاً من خط الأساس `SeasonalNaive(7)` ثم تقييم `StatsForecast` و`Scikit-learn` عند وجود مبرر تجريبي.
  - تقييم زمني ثابت بنوافذ `Expanding Rolling-Origin` (`1–90 -> 91–120`، و`1–120 -> 121–150`، و`1–150 -> 151–180`) دون تسريب بيانات.
  - محرك توصيات ترويجية **`Rules-First v1`** واضح القواعد والتفسير (لا يُسمّى ML إلا بوجود نماذج تعلم فعلية)، وتفعيل تبويبات التنبؤ والتوصيات في الواجهة.

---

### المرحلة 6: النشر السحابي التجريبي واللمسات النهائية (`Cloud Demo Deployment & Final Polish`)
* **الحالة:** `Planned — Not yet merged into main`
* **المخرجات المخططة:**
  - إغلاق اختبارات الجودة والأداء وتجربة الاستخدام.
  - تغليف `Docker` ونشر نسخة **Demo Deployment** سحابية ببيانات اصطناعية فقط مع `HTTPS` وأسرار غير افتراضية و`CORS` صريح و`HttpOnly/Secure` Cookies ودون تفعيل تكاملات شركاء حقيقية.

---

## 3. التصنيف الصريح للعناصر غير المنفذة (`Deferred`, `Future Work`, `Out of Scope`)

### أ. مؤجّل (`Deferred`)
* **`P3-BP-4 — Historical Backfill` (`OAD-04`)** و**`GET /api/v1/catalog/unmapped-items` (`OAD-07 A1`)** وأي **`Migration 007`** مستقبلية: غير منفّذة وتحتاج قراراً معمارياً وتفويضاً مستقلين.
* **`OD-05` — تقييمات ومراجعات العملاء (`Customer Ratings & Reviews`):** خارج مسار التنفيذ الحالي ومؤجّل صراحةً.
* **`Partner C`:** خارج مسار التنفيذ الحالي ومؤجّل صراحةً (مع تغطية الحالات المتخطّاة وإرجاع `NULL` عبر محولات واختبارات `Partner A/B`).

### ب. أعمال مستقبلية لما بعد العرض الأكاديمي (`Future Work`)
* **لوحة وبوابة `PLATFORM_SUPER_ADMIN` والإدارة التشغيلية الكاملة.**
* **أدوات التشغيل اليدوي `TM` (`replay` / `resolve_review`) وخدمة التنظيف الدورية `Purger`.**
* **بروتوكول توقيع الـ Webhook الإنتاجي النهائي (`OD-07`: HMAC + `AES-256-GCM` + `integration_credentials`) وربط شركات توصيل حقيقية.**
* **متطلبات الأمن الإنتاجي المتقدمة (`OD-08`)، ومحددات المعدل الموزعة للتشغيل متعدد النسخ، وتصدير التقارير المتقدمة.**
* **أنظمة الرسائل والطوابير الموزعة (`Kafka`, `RabbitMQ`, `Celery`, `Redis`, `Spark`, `Airflow`, `Kubernetes`) والتجميع المسبق للتحليلات (`ADR-005`).**
* **الاعتماد التلقائي للمطابقة النصية التقريبية للأصناف** (تبقى المطابقة الآلية حتمية فقط، بينما يظل اعتماد أي اقتراحات يدوياً).

### ج. حدود خط الأساس المعماري المجمد الحالي (`Current Frozen ADR-001 Baseline`) مقابل توسعات `Step 3+`
* **على خط الأساس البرمجي المنفذ حالياً (`REV_006` / `ADR-001..006`):** لا يوجد تغيير يدوي لحالة الطلب (`origin = STAFF`) ولا تعديل صادر لقوائم وأسعار الشركاء؛ وتظل وثائق `ADR-001`..`ADR-006` والترحيلات `001–006` مجمدة دون تعديل. وأي تفعيل لانتقالات حالة المطعم حتى `Handed Over` أو مزامنة الكتالوج الصادرة المخطط لها في [`ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) (`v1.1.1`, `Steps 3–5`) مشروط مسبقاً باعتماد قرار معماري تسلسلي جديد (يُحدَّد رقمه بعد التحقق من `docs/decisions/` عند إعداد طلب الدمج) وترحيل `Migration 007` مستقل.
* **خارج النطاق دائماً (`Permanently Out of Scope`):** إدارة السائقين أو التوجيه أو تتبع `GPS` الميداني، وأي متطلبات تجارية لاشتراكات أو فئات مدفوعة أو فوترة أو دورة حياة اشتراكات (ORDURA مصنّفة رسمياً كـ **منصة سحابية متعددة المستأجرين [`Multi-Tenant Cloud-Based Platform`]** ولا تفرض أي متطلبات اشتراكات أو فوترة)، فضلاً عن تأجيل `Branch-Specific Pricing` (`CONF-04`) وتصدير/استيراد كشوف `Excel/CSV` (`CONF-06B` / `v1.1.1 §11`).

---

## 4. السجل التاريخي لخارطة الطريق (`Revision History`)

| الإصدار | التاريخ | الملخص |
| :---: | :---: | :--- |
| `1.0.0` | `2026-11-12` | الخارطة الأولية من 5 مراحل (`Phase 0: Foundation`، `Phase 1: Tenants/RLS`، `Phase 2: Single-Partner Pilot`، `Phase 3: Multi-Partner Adapters`، `Phase 4: Analytics/ML/React`، `Phase 5: Hardening`). نُفّذت قدرات `Partner A` و`Partner B` ومحرك الحالات فعلياً ضمن `Phase 2 (Slices 1–6)`. |
| `2.0.0` | `2026-12-17` | مواءمة البيانات الوصفية والحالة ضمن `Pre-Phase 3 Gate — Slice 4` وفق `Pre-Phase 3 Decision Freeze v1.0`: تثبيت التوصيف الرسمي **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**، وتحديث حالة `Phase 0–2` كمكتملة و`Pre-Phase 3 Gate` كجارية قيد الإغلاق، واعتماد تسلسل `Phase 3–6` (مع `Phase 3 Backend Prep` للكتالوج)، وتصنيف العناصر غير المنفذة صراحةً كـ `Deferred` / `Future Work` / `Out of Scope`. |
| `2.1.0` | `2026-12-18` | `Stage C — Post-Gate Documentation Alignment`: تصحيح حالة `Pre-Phase 3 Gate` إلى `Closed — Completed & Merged (PR #3)`، وإغلاق `Phase 3 Backend Prep` (`P3-BP-1..3`) بحالة `CLOSED — APPROVED — VERIFIED` بعد بوابة التحقق الحي `B0-Template → B0 → B1 → B2` (`PASS`)، وتحديد التسلسل التالي (`Ready for Phase 3 Frontend — Arabic RTL SPA`، غير مصرّح بتنفيذه بعد)، وإبقاء `P3-BP-4` و`/unmapped-items` (`OAD-07 A1`) وأي `Migration 007` مؤجّلة. تحديث توثيقي فقط دون أي تغيير في الشيفرة أو القرارات المعمارية. |
| `2.2.0` | `2026-12-19` | مواءمة ما بعد الدمج (`Post-Merge Documentation Alignment`): توثيق دمج **PR #6** (`1745062`)، و**PR #7** (`e51592c` — شرائح `P3-BP-1..3` واختباراتها `Offline` وعقد الـ API `v2.3.0`)، و**PR #8** (`9e347f8` — حزمة اختبارات PostgreSQL الحية الـ `13`) في `main @ 9e347f8e1914eb2615ebda7a093299aee72a7298`، مع التمييز الصريح بأن نجاح `B1` (`13/13` عبر `AUTH02`/`AUTH03`) سبق PR #8 ولم يُعِد PR #8 تشغيلها، والربط بدليل التشغيل المستقل `docs/development/phase3_live_postgresql_test_runbook.md` دون تغيير أي قرار معماري مجمد. |
| `2.3.0` | `2026-12-19` | تحديث الحالة لخط أساس **PR #11** (`main @ 02546f2`): توثيق دمج **PR #9** (`8066ca7`)، و**PR #10** (`658189f` — حزمة `Frontend Documentation Handoff v1.1` فقط، `Slice F0` لم يبدأ، و`Frontend Live Mode = Not Verified`)، و**PR #11** (`02546f2` — `.gitattributes` و`scripts/run_offline_tests.py` و`docs/development/ordura_test_isolated_setup.md`) دون تعديل أي قرار أو أصل مجمّد. |
| `2.4.0` | `2026-12-21` | مواءمة مع سياسة `Documentation SSOT & Merged-Only Status`: إزالة ربط الحالة الراهنة بـ `main @ <SHA>` المتغيّر، وإضافة معلم **PR #12** (`b0d3396` — مواءمة الوثائق و`Offline CI` وقالب PR)، واعتماد صياغة `Not yet merged into main` بدلاً من افتراض عدم بدء العمل خارج `main`، والإحالة إلى `PROJECT_STATUS.md` كـ `SSOT` للحالة التشغيلية المدمجة. |
| `2.5.0` | `2026-12-26` | مواءمة حوكمة `P2-0A`: توثيق معلم حوكمة التوثيق المستقل `Merged-Only SSOT Governance` (**PR #13** @ `b85c77a`)، ودمج تطبيق الواجهة الأمامية `React 19 RTL SPA` و`Frontend CI` واستقرار الاختبارات والخروج (**PR #14** @ `6a46802`، **PR #16** @ `dc7fcdd`، **PR #17** @ `ddc8539` — `203` اختبارات `Vitest`)، وإغلاق `Step 1` بالحالة `CLOSED WITH DOCUMENTED EXCEPTION`، والربط المرجعي بوثيقة المتطلبات المعتمدة `docs/planning/ordura_requirements_baseline_v1_1.md` (`v1.1.1`) لتسلسل `Steps 2–7` والمسارين الموازيين مع الحفاظ الكامل على تجميد `ADR-001..006` والترحيلات `001–006`. |
