# ADR-007: الكتالوج المركزي والتسعير والعروض وإدارة التوفر (حدود S5 مقابل S6)

## الحالة (Status)
**مقبول (Accepted) — مسار `S5` (فرع `feat/product-s0-s2-permissions-lifecycle`)**

## التاريخ (Date)
2026-12-26

## السياق (Context)
توسّع وثيقة المتطلبات [`ordura_requirements_baseline_v1_1.md`](../planning/ordura_requirements_baseline_v1_1.md) نطاق **ORDURA** لإدارة الكتالوج والأسعار والعروض وتوفر الأصناف، مع الحفاظ على استقلالية تطبيقات شركات التوصيل (`Ordura-Partners` خارج مستودع ORDURA)، وبقاء [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md) إلى [`ADR-006`](./ADR-006-durable-pg-queue-and-tenant-integration.md) و`Migrations 001–006` مجمّدة دون تعديل، مع اعتماد [`ADR-008`](./ADR-008-cashier-order-operations-and-lifecycle-boundary.md) مسبقاً لعمليات الكاشير والصلاحيات الديناميكية (`S0–S2`).

> **تحقق الترقيم:** الرقم **`ADR-007`** هو الرقم المحجوز مسبقاً لمسار **`Centralized Catalog, Promotions & Outbound Partner Synchronization`** في [`ORDURA_Integrated_Development_Roadmap_v1.0.md`](../planning/ORDURA_Integrated_Development_Roadmap_v1.0.md) و`ADR-008`، ولا يوجد تعارض معه في المستودع.
> كما أن سلسلة الترحيلات الفعلية هي `001 → 006` (مجمّدة) ثم `007` (الصلاحيات الديناميكية)، `008` (دورة الطلب التشغيلية)، `009` (دفتر التسويات الأولية)، وتُضاف **`Migration 010`** لتوسعة الكتالوج/الأسعار/العروض في `S5` (**ولا يُحجز رقم `Migration 011` مسبقاً لـ `S6`** — يُلتزم بالتسلسل الفعلي عند بدء `S6`).

## القرار (Decision)

### 1. الفصل الصارم بين `S5` (المحلي) و`S6` (المزامنة الخارجية)
- **`S5` (هذا القرار):** تدير **الحالة المطلوبة المحلية (`Desired State`)** للكتالوج، الأقسام المنظمة (`menu_categories`)، السعر الأساسي (`base_price`)، العملة (`currency`, الافتراضي `'YER'` مع دعم رموز ISO الصريحة)، الأسعار المخصصة لكل شريك (`menu_item_partner_prices`)، التطبيق الجماعي (`Apply to All`) مع خيار الفرض الصريح (`Force Override` معطّل افتراضياً)، معاينة التغييرات، ربط الأصناف القائم (`partner_menu_item_mappings` / `Option A`)، العروض الموجهة (`promotions`)، فصل التوفر التشغيلي (`is_available`) عن الأرشفة الإدارية (`is_active`)، الصلاحيات الديناميكية، وسجل التدقيق غير القابل للتعديل (`catalog_audit_events`).
- **`S6` (لاحقاً):** تختص وحدها بطابور **`Outbox/Retry`**، مصفوفة قدرات الشركاء (`Partner Capability Matrix`)، عامل المزامنة الصادرة الفعلي، وإرسال تحديثات الكتالوج/الحالات إلى `Ordura-Partners`.
- **حالة المزامنة في `S5`:** يُمنع عرض أو تسجيل أي تعديل محلي بوصفه `SYNCED`؛ الحالات المسموحة في `S5` فقط هي: `LOCAL_SAVED` («محفوظ محلياً») و`UNMAPPED` («غير مربوط» للشريك الذي لا يملك صفاً فعالاً في `partner_menu_item_mappings`).

### 2. قواعد البيانات والمحافظة على التوافق الخلفي
- توسيع `menu_items` (دون كسر قراءة `ordura_worker_apply` أو عمود `category` النصي):
  - `description_ar`, `description_en` (اختياريان).
  - `category_id` (`Composite FK` إلى `menu_categories(tenant_id, id)` اختياري مع بقاء `category` متوافقاً خلفياً).
  - `base_price NUMERIC(14,3) NOT NULL DEFAULT 0.000 CHECK (base_price >= 0)`.
  - `currency CHAR(3) NOT NULL DEFAULT 'YER' CHECK (currency ~ '^[A-Z]{3}$')`.
  - `is_available BOOLEAN NOT NULL DEFAULT true` (توفر تشغيلي/نفاد منفصل عن `is_active` الأرشفة).
  - `catalog_version BIGINT NOT NULL DEFAULT 1 CHECK (catalog_version >= 1)`.
- جداول جديدة جميعها بـ `ENABLE + FORCE RLS` و`Composite Foreign Keys` تشمل `tenant_id`:
  1. `menu_categories`: تصنيفات منظمة لكل مطعم.
  2. `menu_item_partner_prices`: تخصيص سعر/توفر لكل `(tenant_id, menu_item_id, integration_id)` مع `is_override_locked` و`sync_status IN ('LOCAL_SAVED', 'UNMAPPED')`.
  3. `promotions` + `promotion_items` + `promotion_integrations`: عروض موجهة بأصناف وشركاء ونوافذ زمنية UTC، **دون أي عمود أو افتراض لتحديد الجهة المتحملة لقيمة الخصم** (قرار تجاري مؤجّل).
  4. `catalog_audit_events`: سجل تدقيق `append-only` (`trg_cae_append_only`، `SELECT, INSERT` فقط لـ `ordura_app`).

### 3. نموذج الأسعار والتطبيق الجماعي (`Apply to All` & `Force Override`)
- كل حساب مالي يجري بـ `Decimal` (`NUMERIC(14,3)`) فقط (ممنوع `float`).
- **`Apply to All`** يمر إلزامياً بمعاينة (`Preview`) توضّح لكل شريك مستهدف: السعر الحالي، السعر الجديد، سبب التخطي (`LOCKED_OVERRIDE` أو `UNMAPPED`)، أو الاستبدال.
- إذا كان الشريك يملك سعراً مخصصاً (`is_override_locked = true`) وكانت قيمة `force_override = false` (الافتراضي)، **لا يُكتب فوق السعر المخصص**.
- إذا كان الصنف غير مربوط للشريك في `partner_menu_item_mappings` (صف فعّال)، يُتخطى الشريك لهذا الصنف ويوسم `UNMAPPED` دون تعطيل بقية الشركاء.
- لا تتأثر لقطات الطلبات التاريخية (`orders`, `order_items`) بأي تعديل في جدول الأسعار.

### 4. الصلاحيات الديناميكية والتدقيق (`S1` + `S5`)
- `catalog.manage_prices`: تعديل السعر الأساسي، الأسعار المخصصة، و`Apply to All` / `Force Override`.
- `catalog.manage_inventory`: إيقاف وإعادة توفر الصنف (`is_available`) للكاشير والمشرف المخوّل دون تمكينه من تعديل الأسعار أو العروض.
- `catalog.manage_promotions`: إنشاء وتعديل وإيقاف العروض الموجهة.
- **ملاحظة:** يبقى دور `RESTAURANT_ADMIN` حاملاً لجميع الصلاحيات افتراضياً، ويرفض `PLATFORM_SUPER_ADMIN` دائماً (`403`).

### 5. القرارات المجمّدة والمؤجّلة
- يبقى `Branch-Specific Price` (تخصيص السعر لكل فرع) مؤجلاً وفق `v1.1 §4.1` و`§11`.
- يبقى تحديد الجهة المتحملة للخصم، والعمولات، والرسوم مؤجلاً.
- تبقى الطباعة في الكاشير **يدوية عند الطلب من المتصفح والتصدير إلى PDF فقط** (بلا طباعة تلقائية أو طابعات حرارية).
- تبقى نهاية مسؤولية ORDURA التشغيلية عند `HANDED_TO_COURIER` (`Handed Over`).

## الآثار والنتائج (Consequences)
- تملك ORDURA الآن مصدراً مركزياً للأسعار والأقسام والعروض والتوفر مع تدقيق كامل وعزل `FORCE RLS`.
- لا يُخلط بين «الحفظ المحلي» و«المزامنة المؤكدة لدى الشريك» قبل بناء `S6`.
- مسار المستخدمين وإضافة دور `CASHIER` و`Toggle Permissions` يسير بالتوازي ضمن ترحيل تسلسلي مستقل دون حجز مسبق لرقم `S6`.
