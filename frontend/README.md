# ORDURA Frontend (`frontend/`) — Application Guide, Operations & Deployment

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لتكامل بيانات الطلبات والتحليلات التشغيلية للمطاعم متعددة تطبيقات التوصيل — مخصصة للسوق اليمني (`ar-YE-u-nu-latn`, `Asia/Aden`, `YER` / `ر.ي`).\
> **العقد المرجعي:** Backend API Contract **`v2.4.0`** ([العقد](../docs/api/phase2_backend_api_contract.md)، و[لقطة OpenAPI](./openapi/ordura_api_v2.4.0.json) المولّدة من الكود).\
> **الحالة والأدلة:** [PROJECT_STATUS.md](../docs/project/PROJECT_STATUS.md) و[final_evidence.md](../docs/project/final_evidence.md).

---

## 1. المسارات والأدوار

| التجربة | المسارات | الأدوار |
| :--- | :--- | :--- |
| **الدخول** | `/login`, `/forbidden` | الجميع |
| **المطعم** | `/dashboard`, `/actions`, `/orders`, `/orders/:orderId`, `/catalog/{items,mappings,pricing,promotions,sync}`, `/forecasting`, `/settlements`, `/branches`, `/integrations`, `/settings/users` | `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR`، بحسب الصلاحيات الممنوحة |
| **الكاشير** | `/cashier`, `/cashier/exceptions` | `CASHIER`، ومعه `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR` |
| **إدارة المنصة** | `/platform`, `/platform/{restaurants,apps,audit,health}` | `PLATFORM_SUPER_ADMIN` فقط |

المسار `/analytics` القديم يحوّل إلى الصفحة المقابلة. إخفاء الصفحة في الواجهة للتسهيل فقط، والخادم هو من يفرض الصلاحية.

---

## 2. الهوية البصرية والتعريب اليمني

- **توكنات التصميم المنفّذة حالياً (`src/styles/tokens.css`):** طبقات Primitive → Semantic → Component مبنية على التوكنات المنفّذة حالياً في الكود (`currently implemented design tokens`: `#0B2E3B`, `#0B6670`, `#14B8A6`, `#F97316`) مع دعم **Light** (افتراضي) و**Dark** و**System** دون وميض (`Zero-FOUC`).
- **استقلال ألوان حالات الطلب (`ORDER_STATUS_META`):** للحالات السبع الرسمية في العقد توكنات دلالية ثابتة ومميزة لا تتأثر بتغيير `data-product` بين المطعم والكاشير والإدارة.
- **الخطوط والأرقام:** `IBM Plex Sans Arabic` / `IBM Plex Sans` / `IBM Plex Mono` مستضافة محلياً داخل `public/fonts/` (`12` ملف `.woff2` بإجمالي `340.1 KB` تحت رخصة **`SIL Open Font License 1.1`** — `public/fonts/OFL_LICENSE.txt`)، دون أي اعتماد خارجي على Google Fonts CDN.
- **السياق اليمني:** `ar-YE-u-nu-latn` (أرقام لاتينية ثابتة)، منطقة زمنية `Asia/Aden` (`UTC+3`)، وعملة `YER` (`ر.ي`) بدقة `NUMERIC(14,3)` مع خيار إظهار 3 خانات عشرية في إيصال الكاشير.

---

## 3. متغيرات البيئة وسياسة البناء المغلقة الفشل (`Fail-Closed`)

انسخ [`.env.example`](./.env.example) إلى `.env.local` عند الحاجة محلياً (**لا تلتزم بـ `.env` أو أي أسرار**):

| المتغير | النطاق | السلوك المعتمد |
| :--- | :--- | :--- |
| `VITE_DATA_MODE` | بناء وتشغيل | القيم المسموحة فقط: `live` أو `mock`. **في بناء الإنتاج (`vite build`) يكون إلزامياً ويفشل مغلقاً إذا غاب أو كان غير صالح.** في التطوير المحلي (`npm run dev`) الافتراضي `mock`. |
| `VITE_ALLOW_DEMO_BUILD` | بناء فقط | حارس تأكيد مستقل: **يُرفَض إصدار حزمة `vite build` بوضع `mock` ما لم يُضبط صراحةً `VITE_ALLOW_DEMO_BUILD=true`.** |
| `VITE_API_BASE_URL` | متصفح | أصل Backend فقط (`scheme + host + port` بلا مسار فرعي). يُترك فارغاً خلف **Same-Origin Reverse Proxy** أو Vite Dev Proxy. يرفض البناء `http://` غير المحلي. |
| `VITE_APP_TITLE` | متصفح | عنوان العرض الأساسي (`ORDURA`). |
| `ORDURA_DEV_PROXY_TARGET` | خادم Vite المحلي فقط | هدف التوجيه المحلي (لا يُضمَّن في حزمة المتصفح). |

---

## 4. الأوامر القياسية (`Node.js >= 22.12.0`)

```powershell
cd frontend
npm install              # تثبيت الاعتماديات المعتمدة
npm run generate:types   # إعادة توليد src/api/api_schema.generated.ts من لقطة OpenAPI v2.4.0
npm run dev              # خادم التطوير المحلي http://localhost:5173 (Mock افتراضياً)
npm run typecheck        # tsc --noEmit && tsc --noEmit -p tsconfig.node.json
npm run test             # كامل اختبارات Vitest + React Testing Library
```

- **بناء إنتاج حي (`Live` — خالٍ تماماً من `Mock`):**
  ```powershell
  $env:VITE_DATA_MODE = "live"
  $env:VITE_API_BASE_URL = ""
  npm run build
  ```
- **بناء عرض تجريبي معزول (`Demo` — يتطلب موافقة صريحة مزدوجة):**
  ```powershell
  $env:VITE_DATA_MODE = "mock"
  $env:VITE_ALLOW_DEMO_BUILD = "true"
  npm run build
  ```

---

## 5. الضوابط الأمنية الرئيسية

- **عزل `Mock`/`Live`:** يضبط `vite.config.ts` الثابت `__ORDURA_ENABLE_MOCK__ = false` عند بناء `Live`، فيحذف Vite/Rolldown كامل `src/mocks/**` بما فيه `MockApiClient` و`seed_fixtures`. كما أُزيلت لوحة `Quick Login` وشارات `Demo` من جميع واجهات المستخدم نهائياً؛ وتُوثَّق حسابات الاختبار المحلية في `frontend/demo_accounts.local.md` (مستثنى عبر `.gitignore`).
- **إدارة الجلسات (`HttpClient`):** حفظ `access_token` في الذاكرة فقط (`src/api/token_store.ts`)، `credentials: "include"`، قفل `Single-Flight Refresh` مع `sessionEpoch`، `X-CSRF-Token`، وحارس محلي محصّن ضد الترميز النسبي ومسارات التجاوز لحجب `/api/v1/ingest/*`.
- **تخزين محلي محدود:** يُستخدم `localStorage` لتفضيل المظهر (`ordura_theme`) وحالة طي الشريط الجانبي (`ordura_sidebar_collapsed`) فقط — صفر بيانات مصادقة.

---

## 6. بنية المجلدات (`src/`)

```text
frontend/src/
├── api/          # OrduraApiClient, LiveApiClient, HttpClient, CSRF, memory TokenStore, generated OpenAPI types
├── app/          # AppProviders, ApiClientContext, lazy-loaded AppRouter
├── components/   # brand (OrduraLogo, PartnerMonogram, ThemeToggle), ui, feedback, layout (AppShell)
├── features/
│   ├── auth/         # LoginPage, AuthContext, RouteGuards, role_utils
│   ├── restaurant/   # RestaurantDashboardPage, BranchesPage, IntegrationsPage
│   ├── orders/       # OrdersListPage, OrdersTable, OrdersCardGrid, OrderDetailPage, Timeline, shared status metadata
│   ├── catalog/      # CatalogItems pages/dialogs & PartnerMappings (Option A)
│   ├── cashier/      # CashierShell, CashierInvoicesPage, CashierExceptionsPage, CashierSettlementsPage
│   ├── platform/     # PlatformAdminShell, PlatformOverviewPage, PlatformDomainPage, platform_domain_specs, PlatformHealthPage
│   ├── actions/      # مركز القرار
│   ├── forecasting/  # التوقعات والهدف الشهري والأداء
│   └── placeholders/ # صفحات بديلة للمسارات غير المتاحة
├── lib/          # env_config, theme_provider, format_money, format_datetime, rtl_utils, text_validation, query_client
├── mocks/        # Yemeni Demo fixtures & MockApiClient (stripped from Live builds)
└── styles/       # tokens.css (3-layer Light/Dark/Product tokens) & globals.css
```

---

## 7. حدود التحقق والنشر

- **فحوص `Frontend CI` الآلية ([`.github/workflows/frontend_ci.yml`](../.github/workflows/frontend_ci.yml)):** ينفّذ سير العمل تلقائياً `npm ci` (شاملاً تقرير تدقيق الاعتماديات الافتراضي أثناء التثبيت دون خطوة `npm audit` مستقلة)، وفحص `TypeScript` الصارم (`npm run typecheck`)، ومجموعة **`Vitest` الكاملة**، وبناء الإنتاج في وضع **`Live Mode` فقط** (`VITE_DATA_MODE=live`).
- **التحقق المحلي المعزول (`Mock Mode`, `Fail-Closed Guards` & `npm audit`):** تم التحقق محلياً من بناء العرض التجريبي `Mock` (بشرط `VITE_ALLOW_DEMO_BUILD=true`) وحراس البناء `Fail-Closed` وفحص `npm audit` المستقل (راجع [`frontend_status_report.md`](./frontend_status_report.md)).
- **النشر الإنتاجي:** منشورة على Vercel من `main` في وضع `Live`. لم تُختبر بقارئات الشاشة.
- يتطلب النشر الإنتاجي توجيه **SPA Fallback** إلى `/index.html` وخادم **HTTPS** خلف **Same-Origin Reverse Proxy** لأن كوكيز التحديث و`CSRF` هي من نوع `Host-Only`.
