# فهرس وثائق مشروع ORDURA (Documentation Catalog)
> **دليل التوثيق المرجعي:** يوضح هذا الملف الهيكل التنظيمي لوثائق مشروع ORDURA ومسؤولية كل مسار وفق أفضل ممارسات `documentation-and-adrs` و `code-review-and-quality`.
>
> **تنويه توضيحي:** أي أسماء لشركات توصيل ترد في وثائق المشروع هي **أمثلة توضيحية لنموذج الأعمال** فقط، ولا تعني وجود اتفاق أو تكامل رسمي مسبق.

---

## 1. الهيكل التنظيمي المعتمد للمشروع والوثائق

```text
Ordura/
├── AGENTS.md                                      # [المرجع السيادي للذكاء الاصطناعي] تعليمات وقواعد عمل وكلاء AI
│
├── docs/
│   ├── README.md                                  # الفهرس العام ودليل الملاحة في التوثيق
│   │
│   ├── project/                                   # [حزمة تسليم المشروع وإدارة التعاون الخماسي]
│   │   ├── PROJECT_BRIEF.md                       # ملخص المنصة، المشكلة، الأهداف، الحدود، وتطبيقات الشركاء
│   │   ├── PROJECT_STATUS.md                      # الحالة الفعلية الدقيقة ونقاط التوقف والتالي (5 تصنيفات)
│   │   ├── PROJECT_ROADMAP.md                     # خارطة الطريق الشاملة من Phase 0 إلى الإطلاق مع ML
│   │   ├── TEAM_WORKFLOW.md                       # ميثاق عمل الفريق الخماسي، استراتيجية الفروع، والمراجعات
│   │   └── INTEGRATION_CONTRACT.md                # مسودة عقد التكامل الأولي الموحد مع تطبيقات التوصيل
│   │
│   ├── architecture/                              # التصميم المعماري والبنية الفنية
│   │   ├── system_design.md                       # [المرجع النشط] وثيقة التصميم المعماري الشاملة (الإصدار 2.0)
│   │   ├── phase1_schema_spec.md                  # [معتمد] مواصفات مخطط قاعدة البيانات للمرحلة الأولى
│   │   ├── ordura_ingestion_pipeline_v0.3.1.1.docx # [معتمد نهائياً] المرجع المعماري لاستقبال البيانات، الطابور، والـ Replay
│   │   ├── ordura_canonical_order_model_v1.1.docx # [معتمد v1.1] النموذج الموحّد للطلب (Canonical Order Model)
│   │   ├── ORDURA – Backend Architecture & Project Structure v0.1.md # [معتمد v0.1.2] البنية الداخلية للـ Backend وبروتوكول RLS
│   │   └── archive/                               # الأرشيف التاريخي للوثائق المستبدلة
│   │       └── design_v1_archive.md               # مسودة الإصدار 1.0 التشغيلي الملغي
│   │
│   ├── decisions/                                 # سجل القرارات المعمارية (Architecture Decision Records)
│   │   ├── ADR-001-platform-scope-and-core-stack.md     # [معتمد] نطاق المنصة واعتماد Modular Monolith
│   │   ├── ADR-002-webhook-ingestion-and-polling-deferral.md # [معتمد] استقبال البيانات عبر Webhooks فقط
│   │   ├── ADR-003-partner-api-key-and-branch-mapping.md     # [معتمد] مفاتيح الشركاء ومطابقة الفروع وأقل الصلاحيات
│   │   ├── ADR-004-out-of-order-events-and-state-resolution.md # [معتمد] معالجة الأحداث المتأخرة وحفظ الطوابع
│   │   ├── ADR-005-direct-indexed-analytics-queries.md   # [معتمد] استعلامات تحليلية مباشرة وتأجيل التجميع المسبق
│   │   ├── ADR-006-durable-pg-queue-and-tenant-integration.md # [معتمد] طابور PostgreSQL الدائم وكيان Integration المؤسسي
│   │   └── open_decisions.md                      # [سجل متابعة] القرارات المعلقة المطروحة للمراحل القادمة
│   │
│   ├── academic/                                  # الوثائق والتقارير الأكاديمية لمشروع التخرج
│   │   └── ordura_graduation_project_report_v6.docx # التقرير الأكاديمي لمشروع التخرج (الإصدار v6)
│   ├── standards/                                 # المعايير التنظيمية والسياسات الهندسية الموحدة
│   │   └── naming_conventions.md                  # [معيار نشط] السياسة الرسمية الموحدة لتسمية الملفات والمجلدات
│   ├── api/                                       # عقود واجهات الـ API وتكاملات الشركاء (عقد المرحلة 2 والعقود المستقبلية)
│   │   └── phase2_backend_api_contract.md         # [معتمد v2.0.0] عقد واجهات الـ API للمرحلة الثانية (11 مساراً — OpenAPI 3.1)
│   └── planning/                                  # خطط التنفيذ الهندسية التراكمية (المرجع الشامل في PROJECT_ROADMAP.md)
│       └── ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md # [معتمدة للتنفيذ — Phase 2 مكتملة] النسخة المرجعية v1.7.0-draft (ترويسة المسودة التاريخية محفوظة دون تعديل الوثيقة المجمدة)
```

---

## 2. خريطة الوصول السريع للوثائق المعتمدة والنشطة

| المجال | الوثيقة المرجعية | الحالة | الوصف الموجز |
| :--- | :--- | :---: | :--- |
| **دليل وكلاء الذكاء الاصطناعي** | [`AGENTS.md`](../AGENTS.md) | نشط (Active) | القواعد الإلزامية الصارمة لكافة وكلاء الذكاء الاصطناعي، الأمان، RLS، والترحيلات. |
| **معيار تسمية الملفات والمجلدات** | [`docs/standards/naming_conventions.md`](./standards/naming_conventions.md) | نشط (Active) | السياسة الرسمية الموحدة للتسمية (`lowercase_snake_case`) والاستثناءات وحماية الملفات القائمة. |
| **ملخص ونطاق المشروع** | [`docs/project/PROJECT_BRIEF.md`](./project/PROJECT_BRIEF.md) | نشط (Active) | فكرة المنصة، المشكلة، الأهداف، الحدود، المكونات الخمسة، وتطبيقات التوصيل. |
| **الحالة التشغيلية الفعلية** | [`docs/project/PROJECT_STATUS.md`](./project/PROJECT_STATUS.md) | نشط (Active) | الحالة الواقعية المفحوصة، تصنيف القرارات المعتمدة والمعلقة، ونقطة التوقف. |
| **خارطة طريق المشروع** | [`docs/project/PROJECT_ROADMAP.md`](./project/PROJECT_ROADMAP.md) | نشط (Active) | المراحل من Phase 0 حتى الإطلاق التجريبي شاملاً نموذج الـ ML وواجهة React. |
| **ميثاق عمل الفريق الخماسي** | [`docs/project/TEAM_WORKFLOW.md`](./project/TEAM_WORKFLOW.md) | نشط (Active) | توزيع المهام على المكونات الخمسة، استراتيجية الفروع، وحل التعارضات. |
| **مسودة عقد التكامل الموحد** | [`docs/project/INTEGRATION_CONTRACT.md`](./project/INTEGRATION_CONTRACT.md) | مسودة أولية | المبادئ الفنية لاستقبال الـ Webhooks، توحيد البيانات، وتفادي التكرار. |
| **عقد واجهات الـ API للمرحلة 2** | [`docs/api/phase2_backend_api_contract.md`](./api/phase2_backend_api_contract.md) | معتمد (Approved — v2.0.0) | العقد المرجعي لمسارات المرحلة الثانية الـ11، التوثيق، عزل RLS، وتطابق OpenAPI 3.1. |
| **خطة تنفيذ المرحلة 2** | [`docs/planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md`](./planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md) | معتمدة للتنفيذ — Phase 2 مكتملة (`v1.7.0-draft`) | خطة التنفيذ الهندسية المحكومة لشرائح المرحلة الثانية (`Slices 1–6` مغلقة ومعتمدة) وقرارات `UD-P2-01..07`؛ النسخة المرجعية `v1.7.0-draft` مع الإبقاء على ترويسة المسودة التاريخية داخل الوثيقة المجمدة دون تعديلها. |
| **التصميم المعماري الشامل** | [`docs/architecture/system_design.md`](./architecture/system_design.md) | نشط (Active) | المرجع الشامل لهيكلية المنصة، تدفق البيانات، تصميم قاعدة البيانات، ودورة حياة الطلب. |
| **مواصفات مخطط المرحلة 1** | [`docs/architecture/phase1_schema_spec.md`](./architecture/phase1_schema_spec.md) | معتمد (Approved) | مواصفات الجداول الثمانية الأساسية، القيود المركبة، وعزل RLS للمرحلة الأولى. |
| **مرجع مسار الاستقبال (Ingestion Pipeline)** | [`docs/architecture/ordura_ingestion_pipeline_v0.3.1.1.docx`](./architecture/ordura_ingestion_pipeline_v0.3.1.1.docx) | معتمد نهائياً (Final) | المرجع الحاكم لاستقبال Webhooks، الطابور الدائم في PostgreSQL، والـ Replay، والاحتفاظ. |
| **النموذج الموحّد للطلب (Canonical Order Model)** | [`docs/architecture/ordura_canonical_order_model_v1.1.docx`](./architecture/ordura_canonical_order_model_v1.1.docx) | معتمد (Approved — v1.1) | المرجع المعتمد لبنية الطلب الموحّد، العناصر، الحسابات المالية، وحساب `content_hash v1`. |
| **معمارية الواجهة الخلفية وهيكل المشروع** | [`ORDURA – Backend Architecture & Project Structure v0.1.md`](./architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md) | معتمد (Approved — v0.1.2) | حدود الوحدات، تخطيط المشروع، معاملات `T1/T1r/T2`، ترتيب `SET LOCAL -> AU-5`، وضمان `T45`. |
| **ADR-001** | [`ADR-001: نطاق المنصة والتقنيات`](./decisions/ADR-001-platform-scope-and-core-stack.md) | معتمد (Accepted) | اعتماد ORDURA كمنصة تكامل بيانات وتحليلات واستخدام FastAPI + PostgreSQL. |
| **ADR-002** | [`ADR-002: نمط الـ Webhooks`](./decisions/ADR-002-webhook-ingestion-and-polling-deferral.md) | معتمد (Accepted) | استقبال البيانات عبر Webhooks فقط في MVP، مع عزل المحولات لدعم Polling مستقبلاً. |
| **ADR-003** | [`ADR-003: مفاتيح الشركاء والفروع`](./decisions/ADR-003-partner-api-key-and-branch-mapping.md) | معتمد (Accepted) | مفتاح تكامل مخصص لكل شركة توصيل مع التحقق عبر `branch_partner_mappings` وتطبيق أقل الصلاحيات. |
| **ADR-004** | [`ADR-004: تسوية حالات الأحداث`](./decisions/ADR-004-out-of-order-events-and-state-resolution.md) | معتمد (Accepted) | تسجيل الأحداث في سجل تاريخي، وفصل `event_timestamp` و `received_at`، ومنع ارتداد الحالات. |
| **ADR-005** | [`ADR-005: الاستعلامات التحليلية`](./decisions/ADR-005-direct-indexed-analytics-queries.md) | معتمد (Accepted) | استعلامات تحليلية مباشرة مفهرسة في MVP، وتأجيل التجميع المسبق إلى حين ثبوت الحاجة بقياسات الأداء. |
| **ADR-006** | [`ADR-006: الطابور الدائم وكيان Integration`](./decisions/ADR-006-durable-pg-queue-and-tenant-integration.md) | معتمد (Accepted) | استبدال `BackgroundTasks` بطابور PostgreSQL الدائم وتحديث `ADR-003` لكيان `Integration` المؤسسي وحدود `T45`. |
| **القرارات المعلقة القادمة** | [`docs/decisions/open_decisions.md`](./decisions/open_decisions.md) | قيد المتابعة | سجل حصر المسائل التقنية المطروحة للمراحل اللاحقة. |
| **الأرشيف التاريخي** | [`docs/architecture/archive/design_v1_archive.md`](./architecture/archive/design_v1_archive.md) | مؤرشف (Archived) | المسودة السابقة للمنصة كمنصة تشغيلية للسائقين (محفوظة للأغراض المرجعية التاريخية). |
| **التقرير الأكاديمي لمشروع التخرج** | [`docs/academic/ordura_graduation_project_report_v6.docx`](./academic/ordura_graduation_project_report_v6.docx) | إصدار v6 | التقرير الأكاديمي الشامل لمشروع التخرج ORDURA. |

---

## 3. مبادئ الحفاظ على جودة ونزاهة التوثيق (Documentation Integrity)
1. **منع التكرار (Single Source of Truth):** لا يتم نسخ محتوى نصي كامل بين عدة ملفات؛ يُشار دائماً للوثيقة المرجعية بالرابط المباشر.
2. **فصل المعتمد عن المقترح والمعلق:** كل قرار حاسم يوثق في ملف `ADR` مستقل، بينما يُخصص `open_decisions.md` للمسائل التي لا تزال قيد النقاش، ويوثق `PROJECT_STATUS.md` الحالة التنفيذية بدقة.
3. **التوثيق الحي:** يتم تحديث وثائق الـ API والمخططات بالتزامن مع كتابة الكود عبر أدوات التوثيق الآلي (`FastAPI OpenAPI / Swagger`).
