# تقرير الحالة الموحد لمسار الواجهة الأمامية (`frontend/`) — بعد الإغلاق البصري النهائي (`Visual Closure`)

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)** لتكامل بيانات الطلبات والتحليلات التشغيلية للمطاعم متعددة تطبيقات التوصيل — مخصصة للسوق اليمني (`ar-YE-u-nu-latn`, `Asia/Aden`, `YER` / `ر.ي`).\
> **تاريخ التحديث:** `2026-12-23`\
> **نطاق الوثيقة ووضعها الحوكمي:** **لقطة حالة محلية غير مدمجة في `main` (`Local Working-Tree Snapshot — Not Yet Merged into main`).** لا تُعد هذه الوثيقة بديلاً عن مصدر الحقيقة الرسمي للحالة المدمجة في `main`؛ راجع [`docs/project/PROJECT_STATUS.md`](../project/PROJECT_STATUS.md) (`Merged-Only SSOT` وفق `AGENTS.md §11`).\
> **حالة التحقق الصريحة:** تم التحقق محلياً عبر `TypeScript` و`Vitest` و`npm audit` وبناءَي `Mock`/`Live` المعزولَين و`Fail-Closed` · **`Browser Visual QA`: ناجح (`PASS`) عبر `Playwright + Google Chrome Headless`** *(بقي `chrome_devtools MCP` متوقفاً بسبب `DevToolsActivePort ENOENT`)* · **`Live Backend Integration`: غير متحقق منه (`Not Verified`)** · **`Production Deployment`: غير متحقق منه (`Not Verified`)**.

---

## 1. ملخص المنجز محلياً (بعد إعادة التصميم وإصلاحات التدقيق والإغلاق البصري)

تضم الواجهة الأمامية الآن ثلاث تجارب مستقلة تحت هوية بصرية موحدة (**`Warm Gypsum`**, **`Espresso`**, **`Carnelian`**, **`Cardamom`**, **`Saffron`**, **`Cobalt`**) وبخطوط `IBM Plex` مستضافة محلياً (`SIL OFL 1.1`):

| المنتج / المسار | المسارات | الحالة الوظيفية ضمن `API Contract v2.3.0` |
| :--- | :--- | :--- |
| **الدخول (`Login`)** | `/login`, `/forbidden`, `*` | شاشة دخول نظيفة متجاوبة حتى `360px`؛ تُزال شارات `Demo` و`Quick Login` تماماً من حزم `Live`. |
| **ORDURA Restaurant** | `/dashboard` *(المسار الافتراضي من `/`)*, `/orders`, `/orders/:orderId`, `/catalog/items`, `/catalog/items/:menuItemId`, `/catalog/mappings`, `/branches`, `/integrations` | مكتمل مقابل `v2.3.0`: مؤشرات مشتقة فقط من API، ألوان دلالية موحدة للحالات السبع، إظهار أخطاء الفروع والقنوات بصراحة، بحث مؤخّر، وحماية صلاحيات `BRANCH_SUPERVISOR` للقراءة فقط. |
| **ORDURA Cashier** | `/cashier`, `/cashier/exceptions`, `/cashier/settlements` | شريط أوامر أفقي مستقل، `ThemeToggle surface="rail"` بتباين موثّق بصرياً في `Light` و`Dark`، ترقيم صفحات خادمي حقيقي (`20`/صفحة)، فلاتر مضغوطة في صف واحد على سطح المكتب، كسر Master-Detail عند `xl` (`1280px+`) لحماية الجدول عند `1024px`، معالجة `0` طلبات والعملات المتعددة، بحث مؤخّر (`300ms`)، `role="grid"` مع نقل تركيز DOM، عرض `options` و`cancelled_at` و`status_origin` وتنبيهات الجودة، وفصل صريح عن POS المحلي. المدفوعات والعمولات والتسويات والورديات والطباعة المخصصة خارج `v2.3.0`. |
| **ORDURA Platform Admin** | `/platform-unavailable`, `/platform/tenants`, `/platform/integrations`, `/platform/queue`, `/platform/audit`, `/platform/health` | عزل كامل عن Tenant APIs؛ بطاقات متجاوبة على الهواتف (`< 640px`) لمنع قص شارة حالة API؛ فحص الصحة عبر `GET /api/v1/health` باستخدام `TanStack Query` (`AbortSignal` وعرض `ApiError`) ومواءمة BiDi صحيحة؛ فصل `platform_domain_specs.ts` لإلغاء تحذير التقسيم؛ دون استدعاء `/api/v1/admin/*` أو بيانات وهمية. |
| **وحدات مستقبلية** | `/analytics`, `/forecasting` | شاشات توضيحية فقط (`ModulePlaceholderPage`). |

---

## 2. الإصلاحات المطبقة في دفعتَي `Remediation` و`Final Visual Closure`

### أ. دفعة `Consolidated Frontend Remediation`
- **`M-1`:** إصلاح تباين `ThemeToggle` في `CashierShell` بإضافة `surface="rail"` وتوكنات `--color-rail-*` (تحقق فعلي في المتصفح: `11.59 / 7.07 / 10.77` في `Light` و`12.86 / 6.59 / 12.53` في `Dark`).
- **`M-2`:** تنفيذ Pagination خادمي حقيقي (`OrdersPagination`) في `CashierInvoicesPage` و`CashierExceptionsPage` مع تنبيه واضح عند عرض صفحة جزئية.
- **`M-3`:** فصل حالة `0` طلبات (`"—"`) عن حالة تعدد العملات (`"عملات متعددة"`) وحالة العملة الواحدة في `CashierInvoicesPage`.
- **`M-4`:** إضافة توكنات دلالية مستقلة عن `data-product` (`carnelian`, `delivered`) وتوحيد ألوان الحالات السبع عبر `ORDER_STATUS_META` (`7` خلفيات مميزة في `Light` و`Dark`، دون استخدام `brand`).
- **`m-1`:** إزالة جميع متغيرات CSS غير المعرّفة (`UNDEFINED CSS VARS: 7 → 0`) وإصلاح حلقة التركيز `--color-focus-ring` في `<summary>`.
- **`m-2`:** تحويل جدول `CashierInvoicesPage` إلى `role="grid"` مع `roving tabIndex` ونقل تركيز DOM فعلياً عبر `ArrowDown`/`ArrowUp`/`Home`/`End`.
- **`m-3`:** إضافة `debounce` (`300ms`) على بحث الكاشير واستبدال بادئة البحث `WSL-`/`MPA-` بـ `ORD-2026-1001` المحايدة.
- **`m-4`:** إظهار أخطاء `branchesQuery` و`integrationsQuery` صراحةً في `RestaurantDashboardPage` و`CashierInvoicesPage` بدلاً من أرقام صفرية مضللة.
- **`m-5`:** استكمال إيصال الكاشير بـ `item.options` و`cancelled_at` و`status_origin` و`OrderFlagsBadges` وحالة البنود الفارغة ورابط `/orders/:id`، وإضافة رابط عرض الطلب في `CashierExceptionsPage`.
- **`m-6`:** فصل `PLATFORM_DOMAIN_SPECS` إلى `platform_domain_specs.ts` لإزالة تحذير `[INEFFECTIVE_DYNAMIC_IMPORT]`.
- **`m-7`:** تحويل `PlatformHealthPage` إلى `useQuery` (`AbortSignal` تلقائي + عرض `ApiError.userMessageAr`).
- **`m-8`:** إضافة حارس تأكيد مستقل `VITE_ALLOW_DEMO_BUILD=true` لمنع إصدار حزمة `Mock` بالخطأ عند `vite build`.
- **`m-9`:** تحصين `assert_browser_allowed_path` في `HttpClient` ضد الترميز النسبي المزدوج (`%69`, `%2569`), `%00`, وترميز غير صالح.
- **`m-10`:** تحديث `frontend/README.md` و`.env.example` وهذا التقرير.
- **بيانات `Demo` (`seed_fixtures.ts`):** تصحيح `clock_skew_ms` وفق `received_at - event_time`، ومواءمة `updated_at` مع `history`، وتضمين `price_delta` لإضافة `خبز ملوج إضافي` (`6,900 ر.ي` لـ `MPA-2026-1001`) مع الحفاظ التام على `MOCK_IDS`.

### ب. دفعة `Final Visual Closure`
- **توحيد المسار الافتراضي `/` → `/dashboard`:** تعديل `get_default_route_for_role` و`resolve_post_login_redirect` في `src/features/auth/role_utils.ts` وتحديث الاختبارات والتوثيق؛ تحقق فعلياً لكل من `RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR` مع توجيه غير المصادق إلى `/login`.
- **الاستضافة المحلية لخطوط `IBM Plex` (`SIL Open Font License 1.1`):** إضافة `12` ملف `.woff2` (`arabic` و`latin`، بإجمالي `348,220` بايت / `340.1 KB`) وملف الرخصة `public/fonts/OFL_LICENSE.txt` (`4,549` بايت) مع `src/styles/fonts.css`، وإزالة جميع روابط Google Fonts CDN من `index.html` (`external_font_requests: []`, `LIVE_EXT_FONT_REFS=0`).
- **إصلاح `5` عيوب بصرية مكتشفة عبر المعاينة الفعلية بالمتصفح (جولة 1 → جولة 2):**
  1. `login_page.tsx`: إزالة تجاوز العرض الأفقي عند `360px` (`377px → 360px`) عبر `flex-wrap` وحشوات متجاوبة.
  2. `cashier_invoices_page.tsx`: تجميع قوائم التصفية الثلاث في صف مضغوط (`wrapperClassName="w-auto min-w-..."`) ورفع نقطة انقسام Master-Detail من `lg` إلى `xl` لمنع قص الجدول عند `1024px`، مع `whitespace-nowrap` لوسم `API v2.3.0`.
  3. `cashier_shell.tsx`: ضبط الارتفاعات والحشوات المتجاوبة لشريط التبويبات على الهواتف.
  4. `platform_unavailable_page.tsx`: إضافة عرض بطاقات مكدّس للهواتف (`sm:hidden`) بدلاً من الجدول الأفقي لمنع قص شارة حالة API عند `390px`.
  5. `platform_health_page.tsx`: إصلاح محاذاة BiDi لقيمة البيئة (`mock`) وإزالة النقطة المعلقة بجانب `GET /api/v1/health`.

---

## 3. نتائج التحقق الفعلية

| البوابة | النتيجة |
| :--- | :--- |
| **`TypeScript Strict Typecheck`** | **`PASS` (`TC_EXIT=0`)** |
| **مجموعة `Vitest` الكاملة** | **`26/26` ملفات — `200/200 PASS` (`40.25s`, `CLEAN_TEST_EXIT=0`)** |
| **`Fail-Closed #1` (`VITE_DATA_MODE` غير مضبوط)** | **`PASS` (`FC_UNSET_EXIT=1`)** |
| **`Fail-Closed #2` (`VITE_DATA_MODE=mock` بدون `VITE_ALLOW_DEMO_BUILD=true`)** | **`PASS` (`FC_MOCK_NO_OPTIN_EXIT=1`)** |
| **`Mock Demo Build` مع `VITE_ALLOW_DEMO_BUILD=true`** | **`PASS` (`MOCK_BUILD_EXIT=0`, `MOCK_FONTS_WOFF2=12`)** |
| **`Live Production Build` معزول** | **`PASS` (`LIVE_BUILD_EXIT=0`, `62` ملف `.js` بإجمالي `978,586` بايت + CSS `89,289` بايت، `LIVE_MOCK_CHUNKS=0`, `LIVE_LEAKS=0`, `LIVE_FONTS_WOFF2=12`, `LIVE_OFL_PRESENT=True`, `LIVE_EXT_FONT_REFS=0`)** |
| **`Visual QA` (`Playwright + Google Chrome Headless` — `360/390/768/1024/1440px`, `Light`/`Dark`, `RTL`)** | **`PASS` (`overflows: []`, `console_errors: []`, `page_errors: []`, `failed_requests: []`, `external_font_requests: []`, تحميل `11` ملف `.woff2` بحالة `200`، `cashier_arrow_down_focus: MPA-2026-1002 → MPA-2026-1003`, `cashier_receipt_has_6900: true`, `cashier_receipt_has_option: true`, `order_detail_summary_focus.matchesFocusVisible: true`)** |
| **`npm audit --omit=dev --audit-level=moderate`** | **`found 0 vulnerabilities` (`AUDIT_EXIT=0`)** |
| **`OpenAPI v2.3.0` (`SHA-256`)** | **`8A5C927C51EF677175449AE8D09817A7880502C223D5FC3FC8CBA21F23478A7F` (ثابت)** |
| **التحليل الساكن (من دفعة `Remediation`)** | **`UNDEFINED_CSS_VARS=0` · `SEED_MISMATCHES=0` · `runtime_circular_sccs=0`** |
| **نظافة `git diff --check -- frontend/`** | **`DIFF_CHECK_EXIT=0`** |

---

## 4. ما لم يُتحقَّق منه أو خارج النطاق (`Not Verified` / `Out of Scope`)

- **`chrome_devtools MCP`:** بقي متعذّر الاتصال (`DevToolsActivePort ENOENT`)، فاستُبدل في الإغلاق البصري بتشغيل فعلي لـ **`Playwright + Google Chrome Headless`** دون تعديل ملف تعريف المستخدم في Chrome.
- **ملاحظتا لقطتَي معاينة (`Visual QA`):**
  - لقطة `branches_light_1440.png` التُقطت لحظة انتقال المسار قبل استبدال جدول `/catalog/mappings` بجدول `/branches` (بسبب `wait_for_selector("table")`)، لذا فهي تُظهر صفحة روابط الشركاء لا صفوف الفروع.
  - لقطة `platform_tenants_light_1440.png` التُقطت أثناء انتقال لون `NavLink` النشط (`end: true` مفعّل في `platform_admin_shell.tsx` لرابط `نظرة عامة`).
- **معاينة الطباعة (`@media print`):** التُقطت بمعاينة المتصفح الافتراضية فقط؛ لا يوجد زر طباعة مخصص ولا أنماط `@media print` خاصة التزاماً بعدم اختراع وظيفة طباعة رسمية خارج `v2.3.0`.
- **`Live Backend Integration` و`PostgreSQL` الحي و`Production Deployment` وقارئات الشاشة:** غير متحققة (`Not Verified`).
- **متطلبات Backend مستقبلية:** دور `CASHIER` مستقل، جداول ومسارات المدفوعات/العمولات/التسويات/الورديات، مسارات `/api/v1/admin/*`، ووظيفة طباعة الفواتير الرسمية.
