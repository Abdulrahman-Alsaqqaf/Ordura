# ORDURA Frontend (`frontend/`) — Quick Start & Handoff Index

> **الحالة الحالية:** حزمة تسليم وتوثيق فقط (**Documentation Handoff Only** — لم يبدأ `Slice F0` / Scaffold بعد)  
> **العقد المرجعي المعتمد:** Backend API Contract **`v2.3.0`** ([`docs/api/phase2_backend_api_contract.md`](../docs/api/phase2_backend_api_contract.md)) + لقطة OpenAPI `3.1.0` الثابتة [`openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json)  
> **وضع التشغيل الافتراضي:** **`Mock Mode`** (`VITE_DATA_MODE=mock`) — **حالة `Live Mode`: غير متحقق منه (`Not Verified`)**

---

## 1. نقطة البداية لمطور الواجهة

1. اقرأ الدليل المرجعي الكامل أولاً: **[`teammate_handoff_v1.0.md`](./teammate_handoff_v1.0.md)**.
2. استخدم اللقطة الثابتة **[`openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json)** كمصدر وحيد لتوليد أنواع TypeScript عبر `openapi-typescript` (دون الحاجة لتشغيل Python أو PostgreSQL في مرحلة `Mock Mode`).
3. راجع معيار تسمية الملفات في [`docs/standards/naming_conventions.md`](../docs/standards/naming_conventions.md) (`lowercase_snake_case` لملفات التطبيق ومكوناته واختباراته، و`PascalCase` لأسماء مكونات React داخل الكود، مع احترام استثناءات ملفات أدوات البناء القياسية الموثّقة في `teammate_handoff_v1.0.md §7.2`).

---

## 2. إعداد Clone مستقل ونظيف وفرع العمل

- **فرع حزمة التسليم (للقراءة والتفرّع فقط — لا تعمل عليه مباشرةً):** `docs/frontend-foundation-handoff` (مبني فوق `6e375a30e2e0ed64afee523638a6860b996edd07` ويحوي `<HANDOFF_COMMIT_SHA>`).
- **فرع التنفيذ الخاص بمطور الواجهة:** `feat/frontend-foundation`.
- **حظر مهم:** لا تعمل داخل مساحة عمل تحتوي على تعديلات `Stage A` غير الملتزم بها؛ ابدأ دائماً من **Clone مستقل ونظيف**:

```powershell
git clone https://github.com/Abdulrahman-Alsaqqaf/Ordura.git ordura-frontend-work
cd ordura-frontend-work
git fetch origin docs/frontend-foundation-handoff
git rev-parse --verify <HANDOFF_COMMIT_SHA>
git checkout -b feat/frontend-foundation <HANDOFF_COMMIT_SHA>
```

---

## 3. حدود العمل الإلزامية

- **حصر كامل داخل `frontend/**`:** يُمنع تعديل أي ملف خارج `frontend/**` (بما في ذلك `backend/**`، `alembic/**`، `tests/**`، `scripts/**`، `docs/**`، و`.gitignore` الجذري).
- أنشئ **`frontend/.gitignore`** في `Slice F0` لتجاهل `node_modules/`, `dist/`, `.vite/`, `coverage/`, `*.tsbuildinfo`, `.env*`.
- **الأدوار الرسمية الثلاثة فقط:** `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN` (تغطيها 4 حسابات تجريبية في `Mock Mode` مطابقة 1:1 لـ `scripts/seed_dev_database.py` + حالة `Vitest Override` لمشرف بلا فروع).
- **المسار الافتراضي `/`:** يعيد توجيه `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR` إلى **`/orders`** (بلا Dashboard بأرقام غير مدعومة)، ويعيد توجيه `PLATFORM_SUPER_ADMIN` إلى `/platform-unavailable`، وغير المصادَق إلى `/login`.
- **استبعادات صارمة:** لا استدعاء لـ `/api/v1/ingest/*` من المتصفح، لا `DELETE` على الكتالوج/الروابط، لا `/api/v1/catalog/unmapped-items`، لا `menu_item_id` داخل `OrderItemDTO`، لا تغيير حالة طلب يدوياً (`origin = STAFF`)، لا أرقام وهمية في `/analytics` و`/forecasting`، وتأجيل `ECharts`.
- **سياسة PR والدمج:** يُرفع PR التنفيذ من `feat/frontend-foundation` إلى الهدف الذي يُحدَّد بعد المراجعة؛ لا دمج دون مراجعة واعتماد صريح.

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
- **حدود `Live Mode`:** يظل **`Live Mode`** (`VITE_DATA_MODE=live`) مصنّفاً صراحةً **`Not Verified`** ولا يجوز ادعاء التحقق منه إلا بعد اجتياز اختبارات PostgreSQL الحية المطلوبة وإجراء اختبار تكامل حي مصرّح به بشكل منفصل (مع تفعيل Vite Dev Proxy و`credentials: "include"` و`Session Bootstrap` و`X-CSRF-Token` و`Single-Flight Refresh`).
