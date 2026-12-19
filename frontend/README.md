# ORDURA Frontend (`frontend/`) — Quick Start & Handoff Index (`v1.1`)

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لتكامل بيانات الطلبات والتحليلات للمطاعم متعددة تطبيقات التوصيل\
> **الحالة الحالية:** حزمة تسليم وتوثيق موفّقة فقط (**Documentation Handoff Only — v1.1** — لم يبدأ `Slice F0` / React Scaffold بعد)\
> **خط أساس `main` المرجعي:** `main @ 8066ca7082ac76cad6786e42a5d8c94ae658f836` (بعد دمج **PR #6** و**PR #7** [شرائح `P3-BP-1..3` + إصلاح `2db0447` + اختبارات `Offline`] و**PR #8** [حزمة اختبارات PostgreSQL الحية الـ `13`] و**PR #9** [توثيق ما بعد الدمج ودليل الاختبارات الحية])\
> **العقد المرجعي المعتمد:** Backend API Contract **`v2.3.0`** ([`docs/api/phase2_backend_api_contract.md`](../docs/api/phase2_backend_api_contract.md)) + لقطة OpenAPI `3.1.0` الثابتة [`openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json) (دون تعديل يدوي)\
> **وضع التشغيل الافتراضي:** **`Mock Mode`** (`VITE_DATA_MODE=mock`) — **بوابة `Backend Prep Live Gate`: `CLOSED — PASS`** · **حالة `Frontend Live Mode`: غير متحقق منه (`Not Verified`)**

---

## 1. نقطة البداية لمطور الواجهة

1. اقرأ الدليل المرجعي الكامل أولاً: **[`teammate_handoff_v1.1.md`](./teammate_handoff_v1.1.md)**.
2. استخدم اللقطة الثابتة **[`openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json)** كمصدر وحيد لتوليد أنواع TypeScript عبر `openapi-typescript` دون أي تعديل يدوي عليها (ودون الحاجة لتشغيل Python أو PostgreSQL في مرحلة `Mock Mode`).
3. راجع معيار تسمية الملفات في [`docs/standards/naming_conventions.md`](../docs/standards/naming_conventions.md) (`lowercase_snake_case` لملفات التطبيق ومكوناته واختباراته، و`PascalCase` لأسماء مكونات React داخل الكود، مع احترام استثناءات ملفات أدوات البناء القياسية الموثّقة في `teammate_handoff_v1.1.md §7.2`).
4. تحقّق من بيئة `Node.js` و`npm` وسجّل الإصدارات الفعلية قبل تثبيت الحزم (يذكر [`AGENTS.md`](../AGENTS.md) مواصفة تاريخية `Node.js 24.18.0`؛ سجّل دائماً الإصدار الفعلي المثبّت في جهاز التشغيل):

```powershell
node -v
npm -v
```

---

## 2. إعداد Clone مستقل ونظيف وفرع التنفيذ (مباشرةً من أحدث `origin/main`)

- **المرجع الأساسي للتفرّع (بعد دمج PR حزمة `v1.1` في `main`):** أحدث `origin/main` (المبني على `8066ca7082ac76cad6786e42a5d8c94ae658f836` + Commit دمج `v1.1`).
- **فرع التنفيذ الخاص بمطور الواجهة:** `feat/frontend-foundation`.
- **حماية الفروع المرجعية والأرشيفية:** لا تعمل مباشرةً على `main`، ولا تستخدم أو تعدّل فرع الأرشيف القديم `docs/frontend-foundation-handoff` (`v1.0`). ابدأ دائماً من **Clone مستقل ونظيف**:

```powershell
git clone https://github.com/Abdulrahman-Alsaqqaf/Ordura.git ordura-frontend-work
cd ordura-frontend-work
git fetch origin main
git rev-parse --verify origin/main
git checkout -b feat/frontend-foundation origin/main
```

تحقّق قبل بدء `Slice F0` من وجود الملفات الثلاثة التالية داخل `frontend/`:
- `frontend/README.md`
- `frontend/teammate_handoff_v1.1.md`
- `frontend/openapi/ordura_api_v2.3.0.json`

---

## 3. حدود العمل الإلزامية

- **حصر كامل داخل `frontend/**`:** يُمنع تعديل أي ملف خارج `frontend/**` (بما في ذلك `backend/**`، `alembic/**`، `tests/**`، `scripts/**`، `docs/**`، و`.gitignore` الجذري).
- أنشئ **`frontend/.gitignore`** في `Slice F0` لتجاهل مخرجات البناء وملفات البيئة المحلية والأسرار (`.env`, `.env.*` مثل `.env.local`) مع **استثناء `!.env.example` صراحةً** لضمان بقاء `frontend/.env.example` قابلاً للتتبع في Git:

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
- **الأدوار الرسمية الثلاثة فقط:** `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN` (تغطيها 4 حسابات تجريبية في `Mock Mode` مطابقة `1:1` لـ [`scripts/seed_dev_database.py`](../scripts/seed_dev_database.py) + حالة `Vitest Override` لمشرف بلا فروع).
- **المسار الافتراضي `/`:** يعيد توجيه `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR` إلى **`/orders`** (بلا Dashboard بأرقام غير مدعومة)، ويعيد توجيه `PLATFORM_SUPER_ADMIN` إلى `/platform-unavailable`، وغير المصادَق إلى `/login`.
- **استبعادات صارمة:** لا استدعاء لـ `/api/v1/ingest/*` من المتصفح، لا `DELETE` على الكتالوج/الروابط، لا `/api/v1/catalog/unmapped-items` (مؤجّل وفق `OAD-07 A1` — وهو مختلف تماماً عن `OD-07` الخاص بتوقيع Webhook الإنتاجي)، لا `menu_item_id` داخل `OrderItemDTO`، لا تغيير حالة طلب يدوياً (`origin = STAFF`)، لا أرقام وهمية في `/analytics` و`/forecasting`، وتأجيل `ECharts`.
- **الالتزام بالتوصيف الرسمي في ملفات Markdown:** يُستخدم التوصيف الرسمي **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** حصراً دون اشتراكات أو فوترة، ويُحظر إدخال تصنيف البرمجيات كخدمة التجاري البديل في أي ملف `*.md` تحت `frontend/**` (لأن اختبارات الانحدار الآلية في [`tests/test_pre_phase3_slice4_api_and_docs_readiness.py`](../tests/test_pre_phase3_slice4_api_and_docs_readiness.py) تفحص جميع ملفات Markdown في المستودع).
- **سياسة PR والدمج:** يُرفع PR التنفيذ من `feat/frontend-foundation` نحو `main` بعد استيفاء معايير القبول (بما فيها `git diff --check = 0`)؛ لا دمج دون مراجعة واعتماد صريح.

---

## 4. متغيرات البيئة والأوامر المستهدفة (تُفعَّل بدءاً من `Slice F0`)

### متغيرات البيئة (`frontend/.env.example`)
```env
# Fail-closed allowed values: mock | live (default: mock)
VITE_DATA_MODE=mock
# Leave empty in local development to use Vite Dev Proxy (/api -> http://127.0.0.1:8000)
VITE_API_BASE_URL=
```

### أوامر العمل القياسية المتوقعة بعد تهيئة `Slice F0` داخل `frontend/`
```powershell
cd frontend
npm install
npm run generate:types   # openapi-typescript ./openapi/ordura_api_v2.3.0.json -o ./src/types/api_schema.generated.ts
npm run dev              # Vite dev server on http://localhost:5173 (Mock Mode by default)
npm run typecheck        # tsc --noEmit
npm run test             # vitest run (Mock Mode unit & component tests)
npm run build            # vite build
```

---

## 5. تنويه صريح حول `Mock Mode` مقابل `Live Mode`

- **التحقق المطلوب حالياً:** يتم التطوير والتحقق بالكامل على **`Mock Mode`** (`VITE_DATA_MODE=mock`).
- **حالة بوابة التحقق الحي للـ Backend:** بوابة التحقق الحي لـ `Phase 3 Backend Prep` على PostgreSQL (`B0-Template → B0 → B1 [13/13] → B2`) **مغلقة ومكتملة بـ `PASS`** (حدثت قبل **PR #8**؛ راجع دليل تشغيلها المستقل في [`docs/development/phase3_live_postgresql_test_runbook.md`](../docs/development/phase3_live_postgresql_test_runbook.md)).
- **حدود `Frontend Live Mode`:** يظل **`Frontend Live Mode`** (`VITE_DATA_MODE=live`) مصنّفاً صراحةً **`Not Verified`** ولا يجوز ادعاء التحقق منه إلا بعد تنفيذ **اختبار تكامل حي مستقل ومصرّح به بين الواجهة الأمامية والخادم الخلفي** (على قاعدة التطوير `ordura_dev @ 127.0.0.1:5432` وفق [`docs/development/ordura_dev_bootstrap_and_seed.md`](../docs/development/ordura_dev_bootstrap_and_seed.md)، مع حظر الاتصال بقاعدة الاختبار المعزولة `ordura_test:15432`، والتحقق الفعلي من `Vite Dev Proxy` وترويسة HTTP `Origin` و`credentials: "include"` و`Session Bootstrap` و`X-CSRF-Token` و`Single-Flight Refresh`).
