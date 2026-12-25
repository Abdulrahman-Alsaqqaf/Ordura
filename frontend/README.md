# ORDURA Frontend (`frontend/`) — Application Guide, Operations & Deployment

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لتكامل بيانات الطلبات والتحليلات التشغيلية للمطاعم متعددة تطبيقات التوصيل — مخصصة للسوق اليمني (`ar-YE-u-nu-latn`, `Asia/Aden`, `YER` / `ر.ي`).\
> **العقد المرجعي المعتمد:** Backend API Contract **`v2.3.0`** ([`docs/api/phase2_backend_api_contract.md`](../docs/api/phase2_backend_api_contract.md)) + لقطة OpenAPI `3.1.0` الثابتة [`openapi/ordura_api_v2.3.0.json`](./openapi/ordura_api_v2.3.0.json) (للقراءة والتوليد فقط).\
> **الحالة التشغيلية المدمجة للمستودع (`SSOT`):** راجع [`docs/project/PROJECT_STATUS.md`](../docs/project/PROJECT_STATUS.md).\
> **حالة التحقق الصريحة:** تم التحقق محلياً في **`Mock Mode`** وبناء **`Live` المعزول** فقط · **`Live Backend Integration`: غير متحقق منه (`Not Verified`)** · **`Production Deployment`: غير متحقق منه (`Not Verified`)**.

---

## 1. التجارب الثلاث المستقلة والمسارات (`API Contract v2.3.0`)

تعتمد الواجهة هوية بصرية واحدة (`Warm Gypsum`, `Espresso`, `Carnelian`, `Cardamom`, `Saffron`, `Cobalt`) مع **ثلاث تجارب مستقلة** تختلف في التخطيط والتنقل والكثافة التشغيلية، دون أي خلط في الصلاحيات أو البيانات:

| المنتج / التجربة | المسارات | الصلاحيات المعتمدة | حدود العقد الحالي (`v2.3.0`) |
| :--- | :--- | :--- | :--- |
| **الدخول (`Login`)** | `/login`, `/forbidden`, `*` | جميع السياقات | شاشة دخول نظيفة بلا `Quick Login` أو شارات `Demo` أو إشارات تطوير في أي وضع. |
| **ORDURA Restaurant** (`data-product="restaurant"`) | `/dashboard`, `/orders`, `/orders/:orderId`, `/catalog/items`, `/catalog/items/:menuItemId`, `/catalog/mappings`, `/branches`, `/integrations` | القراءة: `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`<br>الكتابة (الكتالوج والروابط فقط): `RESTAURANT_ADMIN` | المسار الافتراضي `/` يوجّه إلى `/dashboard`. لا توجد عمليات `DELETE` ولا تعديل يدوي لحالات الطلبات (`origin = STAFF`) ولا مؤشرات `BI`/تقييمات (`OD-05`). |
| **ORDURA Cashier** (`data-product="cashier"`) | `/cashier`, `/cashier/exceptions`, `/cashier/settlements` | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` *(لا يوجد دور `CASHIER` في `v2.3.0`)* | شريط أوامر أفقي مستقل (دون قائمة المطعم الجانبية)، Master-Detail، ترقيم خادمي كامل، بحث مؤخّر (`300ms`)، تنقل بلوحة المفاتيح (`grid` + `Arrow/Home/End`)، وفصل صريح عن POS المحلي. المدفوعات/العمولات/التسويات/الورديات/الطباعة غير متاحة في `v2.3.0`. |
| **ORDURA Platform Admin** (`data-product="admin"`) | `/platform-unavailable`, `/platform/tenants`, `/platform/integrations`, `/platform/queue`, `/platform/audit`, `/platform/health` | `PLATFORM_SUPER_ADMIN` فقط | عزل كامل عن جميع Tenant APIs. فحص الصحة الحي عبر `GET /api/v1/health` فقط. لا توجد مسارات `/api/v1/admin/*` في `v2.3.0`، ولا تُعرض بيانات إدارية وهمية. |
| **وحدات مستقبلية** | `/analytics`, `/forecasting` | `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` | شاشات توضيحية فقط (`ModulePlaceholderPage`) دون أرقام وهمية أو استدعاءات API غير موجودة. |

---

## 2. الهوية البصرية والتعريب اليمني

- **الألوان والدلالة (`src/styles/tokens.css`):** طبقات Primitive → Semantic → Component مع دعم **Light** (افتراضي) و**Dark** و**System** دون وميض (`Zero-FOUC`).
- **استقلال ألوان حالات الطلب (`ORDER_STATUS_META`):** للحالات السبع الرسمية ألوان دلالية ثابتة ومختلفة لا تتأثر بتغيير `data-product` بين المطعم والكاشير والإدارة (`info`, `warning`, `carnelian`, `success`, `accent`, `delivered`, `danger`).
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
npm run generate:types   # إعادة توليد src/api/api_schema.generated.ts من لقطة OpenAPI v2.3.0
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
│   └── placeholders/ # ModulePlaceholderPage (/analytics, /forecasting)
├── lib/          # env_config, theme_provider, format_money, format_datetime, rtl_utils, text_validation, query_client
├── mocks/        # Yemeni Demo fixtures & MockApiClient (stripped from Live builds)
└── styles/       # tokens.css (3-layer Light/Dark/Product tokens) & globals.css
```

---

## 7. حدود التحقق والنشر

- **`Mock Mode` & `Isolated Live Build`:** محققة عبر `typecheck` و`Vitest` و`npm audit` وبناء `Fail-Closed` / `Mock` / `Live`.
- **`Live Backend Integration`:** غير متحقق منه (`Not Verified`).
- **`PostgreSQL` الحي و`Production Deployment` وقارئات الشاشة:** غير متحققة (`Not Verified`).
- يتطلب النشر الإنتاجي توجيه **SPA Fallback** إلى `/index.html` وخادم **HTTPS** خلف **Same-Origin Reverse Proxy** لأن كوكيز التحديث و`CSRF` في `v2.3.0` هي من نوع `Host-Only`.
