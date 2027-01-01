# فهرس وثائق مشروع ORDURA (Documentation Catalog)
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **دليل التوثيق المرجعي:** يوضح هذا الملف هيكل وثائق مشروع ORDURA ومساراتها ووظيفة كل وثيقة وحالة حمايتها أو تجميدها.\
> **مرجع الحالة التشغيلية الراهنة:** لمعرفة الحالة التشغيلية المدمجة في `main`، راجع [`PROJECT_STATUS.md`](./project/PROJECT_STATUS.md).\
> **تنويه توضيحي:** أي أسماء لشركات توصيل ترد في وثائق المشروع هي **أمثلة توضيحية لنموذج الأعمال** فقط، ولا تعني وجود اتفاق أو تكامل رسمي مسبق.

---

## 1. الهيكل الفعلي للوثائق والحوكمة في المستودع

```text
Ordura/
├── README.md                                          # [نشط] واجهة المستودع، المعمارية، أوامر التشغيل والتحقق
├── AGENTS.md                                          # [نشط] دليل وضوابط وكلاء الذكاء الاصطناعي وحوكمة النطاق
├── .github/
│   ├── PULL_REQUEST_TEMPLATE.md                       # [نشط] قالب Pull Request المختصر والتحقق من الأصول المجمدة
│   └── workflows/
│       ├── offline_ci.yml                             # [نشط] GitHub Actions CI لاختبارات Offline وفحص جرد الـ API
│       └── frontend_ci.yml                            # [نشط] GitHub Actions CI لـ npm ci وفحص TypeScript واختبارات Vitest وبناء Live Mode
│
├── frontend/                                          # مسار الواجهة الأمامية العربية المدمجة (React 19 RTL SPA)
│   ├── README.md                                      # [نشط] دليل تطبيق الواجهة الأمامية والتشغيل وحدود التحقق
│   ├── frontend_status_report.md                      # [مرجع تاريخي] تقرير حالة الواجهة الأمامية حتى 2026-12-26
│   ├── teammate_handoff_v1.1.md                       # [مرجع تاريخي] حزمة تسليم الواجهة الأمامية التأسيسية (v1.1)
│   └── openapi/
│       └── ordura_api_v2.4.0.json                     # [مرجع عقد] لقطة OpenAPI 3.1.0 المطابقة للكود (v2.4.0 — 86 عملية)
│
└── docs/
    ├── README.md                                      # [نشط] هذا الفهرس العام للوثائق
    │
    ├── academic/                                      # التقارير الأكاديمية لمشروع التخرج
    │   └── ordura_graduation_project_report_v6.docx   # [أرشيف ثنائي مجمّد + SHA-256] التقرير الأكاديمي v6 السابق
    │
    ├── api/                                           # الجرد الموحّد وعقد واجهات الـ API
    │   ├── phase2_backend_api_contract.md             # [نشط v2.4.0] 86 عملية OpenAPI (2 صحة + 84 وظيفية) + 4 توثيق
    │   ├── partner_simulator_contract.md              # [نشط] سلوك تطبيقي وصّلي ولقمة وعقد التبادل معهما
    │   └── partner_contracts/                         # [نشط] ملفا OpenAPI للوارد والصادر، مطابقان لنسختي Ordura-Partners
    │
    ├── architecture/                                  # التصميم المعماري والمرجعيات المجمدة
    │   ├── system_design.md                           # [وصفي مبكر — محدّث البيانات الوصفية] التصميم المعماري v2.0
    │   ├── phase1_schema_spec.md                      # [معتمد] مواصفات مخطط المرحلة الأولى
    │   ├── ordura_ingestion_pipeline_v0.3.1.1.docx    # [مجمّد + SHA-256] المرجع النهائي لمسار الاستقبال والطابور
    │   ├── ordura_canonical_order_model_v1.1.docx     # [مجمّد + SHA-256] النموذج الموحّد للطلب وcontent_hash v1
    │   ├── ORDURA – Backend Architecture & Project Structure v0.1.md # [مجمّد + SHA-256] البنية الداخلية v0.1.2 وRLS/T45
    │   ├── ORDURA – Database Design & ERD v0.1.md     # [مجمّد + SHA-256] تصميم قاعدة البيانات ومخطط ERD v0.1.6-draft
    │   ├── ORDURA_MVP_Scope_v0.1.1-draft.md           # [مسودة تاريخية — محدّثة البيانات الوصفية] نطاق النسخة الأولية MVP
    │   └── archive/
    │       └── design_v1_archive.md                   # [مؤرشف] مسودة الإصدار 1.0 التشغيلي الملغي
    │
    ├── decisions/                                     # سجل القرارات المعمارية (ADRs المجمدة + القرارات المفتوحة)
    │   ├── ADR-001-platform-scope-and-core-stack.md           # [مجمّد + SHA-256] نطاق المنصة وModular Monolith
    │   ├── ADR-002-webhook-ingestion-and-polling-deferral.md  # [مجمّد + SHA-256] استقبال Webhooks وتأجيل Polling
    │   ├── ADR-003-partner-api-key-and-branch-mapping.md      # [مجمّد + SHA-256] مفاتيح الشركاء ومطابقة الفروع
    │   ├── ADR-004-out-of-order-events-and-state-resolution.md # [مجمّد + SHA-256] الأحداث المتأخرة وعدم ارتداد الحالات
    │   ├── ADR-005-direct-indexed-analytics-queries.md        # [مجمّد + SHA-256] استعلامات تحليلية مباشرة مفهرسة
    │   ├── ADR-006-durable-pg-queue-and-tenant-integration.md # [مجمّد + SHA-256] طابور PostgreSQL الدائم وكيان Integration
    │   ├── ADR-007-centralized-catalog-pricing-and-promotions.md # [معتمد] الكتالوج والتسعير والعروض والمزامنة الصادرة
    │   ├── ADR-008-cashier-order-operations-and-lifecycle-boundary.md # [معتمد] الكاشير ودورة الطلب داخل المطعم
    │   └── open_decisions.md                                  # [نشط] القرارات المعمارية المفتوحة وOAD-01..07
    │
    ├── development/                                   # أدلة تشغيل التطوير والاختبارات الحية المعزولة
    │   ├── ordura_dev_bootstrap_and_seed.md           # [نشط] تهيئة وبذر ordura_dev @ 127.0.0.1:5432
    │   ├── ordura_test_isolated_setup.md              # [نشط] إنشاء واستعادة ordura_test @ 127.0.0.1:15432
    │   ├── phase3_live_postgresql_test_runbook.md     # [نشط] دليل تشغيل حزمة اختبارات المرحلة 3 الحية (13)
    │   ├── render_supabase_deployment.md              # [نشط] النشر الإنتاجي وإعداداته وتوقيع OD-07
    │   ├── production_operations_runbook.md           # [نشط] تشغيل الإنتاج وفحصه وخطوات الاستعادة
    │   ├── cloud_deployment_guide.md                  # [نشط] دليل النشر المختصر
    │   ├── load_and_isolation_testing.md              # [نشط] قياس الحمل وفحص العزل وأوامر إعادتهما
    │   ├── sanaa_operations_simulation.md             # [نشط] محاكاة 180 يوماً ودقة التوقعات
    │   ├── sanaa_menu_research.md                     # [نشط] مصادر القوائم والأسعار (ومعه sanaa_restaurant_catalog.json)
    │   ├── photo_sources.md                           # [نشط] مصادر صور الأصناف والشعارات وتراخيصها
    │   └── agent_handoff_ar.md                        # [نشط] ملخص تسليم للوكلاء
    │
    ├── planning/                                      # مراجع المتطلبات وخطط التنفيذ الهندسية المعتمدة والمجمدة
    │   ├── ordura_requirements_baseline_v1_1.md       # [نشط v1.1.1] مرجع متطلبات المنتج المعتمد، إغلاق Step 1، نطاق Step 2، وسجل القرارات
    │   ├── ORDURA_Integrated_Development_Roadmap_v1.0.md # [مرجع تخطيطي تاريخي مع إيضاحات حوكمية v1.1.1] خارطة التطوير المدمجة في PR #14
    │   ├── ORDURA_Project_Status_and_Team_Checklist.md # [مرجع تخطيطي مساند] قائمة متابعة مسارات الفريق المدمجة في PR #14
    │   ├── ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md # [مجمّد + SHA-256] خطة Phase 2 (v1.7.0-draft)
    │   └── ordura_phase3_backend_prep_plan_v1.0.3.md  # [مجمّد + SHA-256] خطة Phase 3 Backend Prep المعتمدة (v1.0.3)
    │
    ├── project/                                       # إدارة المشروع والحالة والتعاون
    │   ├── PROJECT_BRIEF.md                           # [نشط] موجز المنصة والنطاق والمكونات الخمسة
    │   ├── final_evidence.md                          # [نشط] سجل الأدلة النهائية وما لم يُثبت بعد
    │   ├── PROJECT_STATUS.md                          # [نشط — SSOT] المصدر الوحيد للحالة التشغيلية المدمجة في main
    │   ├── PROJECT_ROADMAP.md                         # [نشط] خارطة الطريق الشاملة للمراحل والمعالم (Phases 0–6) وتصنيف المؤجلات
    │   ├── TEAM_WORKFLOW.md                           # [نشط] ميثاق عمل الفريق والتعاون ومسار PR (يحيل لقواعد AGENTS.md)
    │   └── INTEGRATION_CONTRACT.md                    # [مسودة أولية] مسودة عقد التكامل الموحد مع الشركاء
    │
    └── standards/                                     # المعايير الهندسية الموحدة
        └── naming_conventions.md                      # [نشط] السياسة الرسمية لتسمية الملفات والمجلدات
```

---

## 2. خريطة الوصول السريع للوثائق النشطة والمرجعية

| المجال | الوثيقة | الحالة / الحماية | الوصف الموجز |
| :--- | :--- | :---: | :--- |
| **واجهة المستودع** | [`README.md`](../README.md) | نشط (`Active`) | نظرة عامة، المعمارية، أوامر `Offline` و`API Inventory`، وروابط الحزم والأدلة. |
| **دليل وكلاء الذكاء الاصطناعي** | [`AGENTS.md`](../AGENTS.md) | نشط (`Active`) | المرجع الإلزامي لقواعد الوكلاء، حوكمة النطاق، `Documentation SSOT`، العمل المتوازي، وحماية الأصول المجمدة. |
| **الحالة التشغيلية الفعلية** | [`docs/project/PROJECT_STATUS.md`](./project/PROJECT_STATUS.md) | نشط (`SSOT`) | **المصدر الوحيد للحالة التشغيلية المدمجة في `main` (`Merged-Only`)** وسجل الـ `PRs` والأدلة الموثّقة وحدود التفويض. |
| **مرجع متطلبات المنتج المعتمد (`v1.1.1`)** | [`docs/planning/ordura_requirements_baseline_v1_1.md`](./planning/ordura_requirements_baseline_v1_1.md) | نشط (`Active v1.1.1`) | المرجع الموحّد لمتطلبات المنتج المتسارعة، وإغلاق `Step 1` بالاستثناء الموثّق، ونطاق `Step 2` (عقود محاكاة الشركاء في المستودع الخارجي المستقل)، وسجل القرارات المحسومة والمفتوحة وحدود الدمج (حُفظ نصه حرفياً ببصمته المعتمدة؛ لذا تعكس عبارة `Pending Governance PR` داخله حالة إصداره في `2026-12-26` قبل دمج `P2-0A` بينما تحكم [`PROJECT_STATUS.md`](./project/PROJECT_STATUS.md) حالته المدمجة النشطة)؛ وتبقى `ADR-001..006` والترحيلات `001–006` مجمدة حتى اعتماد قرار معماري تسلسلي جديد في `Step 3+`. |
| **خارطة التطوير المتكاملة (`PR #14`)** | [`docs/planning/ORDURA_Integrated_Development_Roadmap_v1.0.md`](./planning/ORDURA_Integrated_Development_Roadmap_v1.0.md) | مرجع تخطيطي تاريخي مع إيضاحات حوكمية | وثيقة التخطيط المدمجة في `PR #14` محفوظة بمحتواها التاريخي مع ملاحظات إيضاح حوكمية تعكس القرارات المعدّلة في `v1.1.1` (`CONF-01`, `CONF-04`, `CONF-06B`) والقرارات المفتوحة (`CONF-02/03`, `CONF-05`, `CONF-06A`, `SEQ-02`, `CONF-07`). |
| **خارطة الطريق الشاملة** | [`docs/project/PROJECT_ROADMAP.md`](./project/PROJECT_ROADMAP.md) | نشط (`Active`) | تسلسل المراحل (`Phases 0–6`) والمعالم والتبعيات وتصنيف `Deferred` / `Future Work` / `Out of Scope`. |
| **موجز ونطاق المشروع** | [`docs/project/PROJECT_BRIEF.md`](./project/PROJECT_BRIEF.md) | نشط (`Active`) | التوصيف الرسمي (`Multi-Tenant Cloud-Based Platform`) والمكونات الخمسة وحدود الأعمال. |
| **ميثاق عمل الفريق** | [`docs/project/TEAM_WORKFLOW.md`](./project/TEAM_WORKFLOW.md) | نشط (`Active`) | ملكية المهام، `Branch → Commit → Push → PR → Review`، والاختبارات الملائمة (مع الإحالة لقواعد `AGENTS.md`). |
| **مسودة عقد التكامل الموحد** | [`docs/project/INTEGRATION_CONTRACT.md`](./project/INTEGRATION_CONTRACT.md) | مسودة تاريخية | المبادئ الأولية لاستقبال الـ Webhooks، توحيد البيانات، وتفادي التكرار. |
| **الجرد الموحّد وعقد الـ API** | [`docs/api/phase2_backend_api_contract.md`](./api/phase2_backend_api_contract.md) | نشط (`v2.4.0`) | `operational=2` و`functional=84` و`openapi_total=86`، ومعها `4` مسارات توثيق منفصلة. يتحقق منها `scripts/check_api_inventory.py` و`scripts/check_openapi_contract.py`. |
| **عقد تطبيقي التوصيل** | [`docs/api/partner_simulator_contract.md`](./api/partner_simulator_contract.md) | نشط (`Active`) | سلوك وصّلي ولقمة، ومصفوفة القدرات، والتوقيع، وإعادة المحاولة. |
| **الأدلة النهائية** | [`docs/project/final_evidence.md`](./project/final_evidence.md) | نشط (`Active`) | نتائج الفحوص وأوامر إعادتها، وما لم يُثبت بعد. |
| **النشر والتشغيل** | [`render_supabase_deployment.md`](./development/render_supabase_deployment.md) · [`production_operations_runbook.md`](./development/production_operations_runbook.md) | نشط (`Active`) | نشر المنصة على Render وVercel وSupabase وتشغيلها. |
| **الحمل والعزل** | [`load_and_isolation_testing.md`](./development/load_and_isolation_testing.md) | نشط (`Active`) | أرقام القياس المحلي وشروطها وأوامر إعادتها. |
| **المحاكاة ودقة التوقعات** | [`sanaa_operations_simulation.md`](./development/sanaa_operations_simulation.md) | نشط (`Active`) | كيف بُني سجل 180 يوماً المحاكى، ونتائج النماذج عليه. |
| **معيار التسمية الرسمي** | [`docs/standards/naming_conventions.md`](./standards/naming_conventions.md) | نشط (`Active`) | قواعد `lowercase_snake_case` والاستثناءات وحماية الملفات القائمة. |
| **تهيئة قاعدة التطوير (`5432`)** | [`docs/development/ordura_dev_bootstrap_and_seed.md`](./development/ordura_dev_bootstrap_and_seed.md) | نشط (`Active`) | خطوات تهيئة وبذر `ordura_dev @ 127.0.0.1:5432` بالأدوار الثمانية، ثم `alembic upgrade head`. |
| **إنشاء قاعدة الاختبار المعزولة (`15432`)** | [`docs/development/ordura_test_isolated_setup.md`](./development/ordura_test_isolated_setup.md) | نشط (`Active`) | بناء مثيل PostgreSQL `18.4` المعزول على `127.0.0.1:15432 / ordura_test` وقالب `ordura_test_rev006_template` والاستعادة النظيفة. |
| **تشغيل اختبارات المرحلة 3 الحية** | [`docs/development/phase3_live_postgresql_test_runbook.md`](./development/phase3_live_postgresql_test_runbook.md) | نشط (`Active`) | دليل تشغيل حزمة اختبارات PostgreSQL الحية الـ `13` على `ordura_test:15432` وأمر `scripts/run_offline_tests.py`. |
| **التصميم المعماري الوصفي** | [`docs/architecture/system_design.md`](./architecture/system_design.md) | وصفي مبكر (`v2.0` — محدّث البيانات الوصفية) | نظرة معمارية وصفية مبكرة مع إحالات إلى المرجعيات المجمدة والمعمارية المعتمدة. |
| **مواصفات مخطط المرحلة 1** | [`docs/architecture/phase1_schema_spec.md`](./architecture/phase1_schema_spec.md) | معتمد (`Approved`) | مواصفات الجداول الأساسية الثمانية والقيود المركبة وعزل RLS في المرحلة 1. |
| **نطاق النسخة الأولية MVP** | [`docs/architecture/ORDURA_MVP_Scope_v0.1.1-draft.md`](./architecture/ORDURA_MVP_Scope_v0.1.1-draft.md) | مسودة تاريخية | نطاق MVP الأولي مع مواءمة البيانات الوصفية. |
| **القرارات المعمارية المفتوحة** | [`docs/decisions/open_decisions.md`](./decisions/open_decisions.md) | نشط (`Active`) | تتبع القرارات المحسومة (`ADR-001..008`, `OAD-01..07`) والمؤجلات والمسائل المفتوحة. |
| **الواجهة الأمامية العربية** | [`frontend/README.md`](../frontend/README.md) · [`frontend_status_report.md`](../frontend/frontend_status_report.md) · [`teammate_handoff_v1.1.md`](../frontend/teammate_handoff_v1.1.md) | نشط، ومعه مرجعان تاريخيان | دليل الواجهة ومساراتها وأوامرها. التقرير وحزمة التسليم محفوظان كما كُتبا. |
| **الأرشيف التاريخي** | [`docs/architecture/archive/design_v1_archive.md`](./architecture/archive/design_v1_archive.md) | مؤرشف (`Archived`) | مسودة الإصدار 1.0 التشغيلي الملغاة (محفوظة للقراءة التاريخية فقط). |

---

## 3. جرد الوثائق المجمدة والمحمية ببصمات `SHA-256` (`13` ملفاً)

تتحقق اختبارات `Offline` (`python scripts/run_offline_tests.py`) آلياً من عدم تغيّر البصمة الثنائية لهذه الملفات الـ `13` (إضافةً إلى `8` ملفات برمجية/ترحيلات محمية هي `alembic/env.py` و`tests/db_guard.py` وترحيلات `001–006`). **يُمنع تعديلها أو إعادة تنسيقها أو تغيير أسمائها دون موافقة معمارية مستقلة:**

| الفئة | الوثيقة المجمدة | آلية الحماية |
| :--- | :--- | :--- |
| **Architecture (`4`)** | [`ordura_ingestion_pipeline_v0.3.1.1.docx`](./architecture/ordura_ingestion_pipeline_v0.3.1.1.docx) | `FROZEN_FILES_SHA256` (مرجع نهائي مجمّد) |
| **Architecture** | [`ordura_canonical_order_model_v1.1.docx`](./architecture/ordura_canonical_order_model_v1.1.docx) | `FROZEN_FILES_SHA256` (مرجع `v1.1` مجمّد) |
| **Architecture** | [`ORDURA – Backend Architecture & Project Structure v0.1.md`](./architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md) | `FROZEN_FILES_SHA256` (مرجع `v0.1.2` مجمّد) |
| **Architecture** | [`ORDURA – Database Design & ERD v0.1.md`](./architecture/ORDURA%20%E2%80%93%20Database%20Design%20%26%20ERD%20v0.1.md) | `FROZEN_FILES_SHA256` (مرجع `v0.1.6-draft` مجمّد) |
| **Decisions (`6`)** | [`ADR-001-platform-scope-and-core-stack.md`](./decisions/ADR-001-platform-scope-and-core-stack.md) | `FROZEN_FILES_SHA256` (`Accepted`) |
| **Decisions** | [`ADR-002-webhook-ingestion-and-polling-deferral.md`](./decisions/ADR-002-webhook-ingestion-and-polling-deferral.md) | `FROZEN_FILES_SHA256` (`Accepted`) |
| **Decisions** | [`ADR-003-partner-api-key-and-branch-mapping.md`](./decisions/ADR-003-partner-api-key-and-branch-mapping.md) | `FROZEN_FILES_SHA256` (`Accepted`) |
| **Decisions** | [`ADR-004-out-of-order-events-and-state-resolution.md`](./decisions/ADR-004-out-of-order-events-and-state-resolution.md) | `FROZEN_FILES_SHA256` (`Accepted`) |
| **Decisions** | [`ADR-005-direct-indexed-analytics-queries.md`](./decisions/ADR-005-direct-indexed-analytics-queries.md) | `FROZEN_FILES_SHA256` (`Accepted`) |
| **Decisions** | [`ADR-006-durable-pg-queue-and-tenant-integration.md`](./decisions/ADR-006-durable-pg-queue-and-tenant-integration.md) | `FROZEN_FILES_SHA256` (`Accepted`) |
| **Planning (`2`)** | [`ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md`](./planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md) | `FROZEN_FILES_SHA256` (خطة `v1.7.0-draft` مجمّدة) |
| **Planning** | [`ordura_phase3_backend_prep_plan_v1.0.3.md`](./planning/ordura_phase3_backend_prep_plan_v1.0.3.md) | `APPROVED_PLAN_SHA256` (خطة `v1.0.3` معتمدة ومجمّدة) |
| **Academic (`1`)** | [`ordura_graduation_project_report_v6.docx`](./academic/ordura_graduation_project_report_v6.docx) | `FROZEN_FILES_SHA256` (`Legacy / Superseded Binary`) |

---

## 4. مبادئ الحفاظ على نزاهة التوثيق

1. **مصدر حقيقة واحد (`Single Source of Truth`):** تُربط الوثائق النشطة بالروابط النسبية إلى المرجع المعتمد دون نسخ النصوص الكاملة بين الملفات.
2. **فصل المعتمد عن المؤجّل والمفتوح:** تُحفظ القرارات الحاسمة في `docs/decisions/ADR-*.md`، وتُتابع المسائل المفتوحة في `open_decisions.md`، وتُسجَّل الحالة التشغيلية المدمجة في `main` حصراً في `PROJECT_STATUS.md` (`Merged-Only SSOT`)، وتُحكم قواعد التوثيق والعمل المتوازي إلزامياً عبر [`AGENTS.md`](../AGENTS.md).
3. **التحقق الآلي المستمر:** تُفحص مطابقة جرد الـ API وبصمات الملفات المجمدة وتصنيف المنصة في كل PR عبر `python scripts/run_offline_tests.py` و`python scripts/check_api_inventory.py`.
