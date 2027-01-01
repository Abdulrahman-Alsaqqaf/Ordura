# ميثاق عمل وتعاون الفريق (Team Workflow & Git Collaboration)
> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **دليل التعاون الهندسي ومسار التطوير الجماعي**\
> **الإصدار:** `2.1.0` | **تاريخ التحديث:** `2027-01-01` | **الفرع المستهدف:** `main` | **نظام إدارة العمل:** GitHub Issues & Pull Requests

---

## 1. السياسة التشغيلية العامة وحوكمة النطاق

يعتمد الفريق — سواء المطورون أو وكلاء الذكاء الاصطناعي — مبدأً واضحاً وموحداً:

> **مرونة في التحليل والاقتراح، وانضباط في التنفيذ، وموافقة معمارية قبل توسيع النطاق.**

1. **وضوح ملكية المهمة ونطاقها:** تبدأ كل مهمة بنطاق محدد ومسؤول واضح ومخرجات قابلة للتحقق.
2. **التحليل والاقتراح بحرية:** يُشجَّع التحليل واكتشاف الأخطاء واقتراح التحسينات حتى خارج نطاق المهمة الحالية، بشرط توثيق السبب والحل المقترح والمخاطر والاختبارات المطلوبة.
3. **لا تنفيذ تلقائياً خارج النطاق:** أي تعديل يتجاوز نطاق المهمة أو يمسّ المعمارية أو المخطط أو العقود لا يُنفَّذ قبل الموافقة المعمارية الصريحة.
4. **حماية الأصول المجمدة:** يُمنع تعديل أي أصل محمي ببصمة `SHA-256` (`13` ملف توثيق + `alembic/env.py` + `tests/db_guard.py` + `Migrations 001–006`) خارج مسار موافقة معمارية مستقلة.

---

## 2. توزيع الملكيات الفنية على المكونات

يُوزَّع العمل بين الفريق على المكونات الخمسة وفق المسارات الفعلية في المستودع:

| المجال | المسؤولية الرئيسية | المسارات الفعلية المعنية |
| :--- | :--- | :--- |
| **1. التكامل والاستقبال (`Integration & Adapters`)** | بوابة استقبال الـ Webhooks (`POST /api/v1/ingest/{source_code}`), محوّلات الشركاء النقية, وسجل المحوّلات المغلق الفشل. | `backend/app/api/v1/ingest.py`<br>`backend/app/adapters/`<br>`backend/app/services/intake_service.py` |
| **2. قاعدة البيانات والأمان (`Database, IAM & RLS`)** | نماذج SQLAlchemy 2.0 (`50` جدولاً تطبيقياً), سلسلة ترحيلات Alembic الخطية (`001–017`), الأدوار الثمانية, `FORCE RLS`, والمصادقة والجلسات. | `backend/app/models/`<br>`alembic/`<br>`backend/app/core/`<br>`backend/app/api/v1/auth.py` |
| **3. خط المعالجة والكتالوج والتنبؤ (`Pipeline, Workers & ML`)** | العامل الدائم (`WorkerRuntime`), مراحل `PARSE_RAW` و`APPLY_EVENT`, إدارة الطلبات والكتالوج, ثم التنبؤ والتوصيات في `Phase 5`. | `backend/app/workers/`<br>`backend/app/services/`<br>`backend/app/api/v1/orders.py`<br>`backend/app/api/v1/catalog.py` |
| **4. الواجهة الأمامية والتحليلات (`Frontend & Analytics`)** | حزمة تسليم الواجهة الأمامية (`frontend/`) وتنفيذ الـ Arabic RTL SPA في `Phase 3 Frontend`، ثم التحليلات في `Phase 4`. | `frontend/`<br>`docs/api/phase2_backend_api_contract.md` |
| **5. الجودة والاختبارات وCI (`QA, Testing & CI`)** | منظومة اختبارات `Offline` (`200` دالة) و`Live` (`98` دالة) و`PoC` (`9` دوال)، وفحص جرد الـ API، وسير عمل GitHub Actions. | `tests/`<br>`scripts/run_offline_tests.py`<br>`scripts/check_api_inventory.py`<br>`.github/workflows/` |

---

## 3. دورة العمل المعتمدة (`Branch → Commit → Push → PR → Review`)

1. **سياسة عدم الدفع المباشر إلى `main` (`Team Policy`):** يُحظر الدفع المباشر (`Direct Push`) أو الالتزام المباشر على `main` كسياسة عمل إلزامية للفريق والوكلاء، وليست حماية تقنية مفعّلة حالياً في إعدادات GitHub (`main.protected = false` ولا توجد Rulesets مفعّلة). كما يُحظر استخدام `git reset --hard` أو حذف فروع مرجعية أو `Force Push`.
2. **إنشاء فرع من أحدث `origin/main`:**
   - الميزات: `feat/<component>-<short-description>`
   - الإصلاحات: `fix/<topic-or-issue>`
   - التوثيق: `docs/<topic>`
   - الاختبارات: `test/<topic>`
   - إعادة الهيكلة: `refactor/<target>`
3. **شرائح صغيرة وواضحة (`Commit`):** استخدم رسائل `Conventional Commits` (`feat:`, `fix:`, `docs:`, `test:`, `chore:`) واحرص على نظافة الـ diff عبر `git diff --check`.
4. **الدفع وفتح Pull Request (`Push → PR`):** افتح PR نحو `main` باستخدام القالب المختصر في [`.github/PULL_REQUEST_TEMPLATE.md`](../../.github/PULL_REQUEST_TEMPLATE.md)، مع توضيح النطاق، الاختبارات المنفذة، وتأكيد عدم المساس بالأصول المجمدة، واستيفاء قائمة تحقق `Documentation & Parallel Work Hygiene`.
5. **المراجعة والاعتماد قبل الدمج (`Review`):** لا يُدمج أي PR قبل مراجعته واعتماده صراحةً واجتياز فحوصات CI المطلوبة.

---

## 4. تشغيل الاختبارات الملائمة لنوع التغيير

| نوع التغيير | الفحوصات الإلزامية قبل فتح PR |
| :--- | :--- |
| **توثيق أو حوكمة أو كود `Backend` / منطق وحدوي** | `python scripts/run_offline_tests.py` (`200` دالة أساسية — يعمل آلياً في GitHub Actions)<br>`python scripts/check_api_inventory.py` (`operational=2, functional=84, openapi_total=86`)<br>`git diff --check` |
| **تعديلات تمسّ قاعدة البيانات أو `RLS` أو `Migrations` (بتفويض مستقل)** | بالإضافة إلى فحوصات `Offline` أعلاه: تشغيل الاختبارات الحية الملائمة على مثيل PostgreSQL المعزول **`127.0.0.1:15432 / ordura_test`** وفق [`ordura_test_isolated_setup.md`](../development/ordura_test_isolated_setup.md) و[`phase3_live_postgresql_test_runbook.md`](../development/phase3_live_postgresql_test_runbook.md) (مع حظر الخلط مع `ordura_dev:5432`). |
| **تعديلات `Frontend` (بدءاً من `Slice F0` عند تفويضه)** | أوامر التحقق الخاصة بـ `frontend/` (`typecheck`, `test`, `build`) مع عدم تعديل ملفات خارج `frontend/**`، إضافةً إلى مرور Offline CI. |

> **قواعد إلزامية:**
> - لا تستخدم `pytest` العام كبديل عن `python scripts/run_offline_tests.py`.
> - لا تشغّل PostgreSQL أو `Migrations` أو اختبارات `Live` / `PoC` لمجرد التحقق من مهمة توثيقية.
> - لا تضع بيانات `ordura_test:15432` في `.env` ولا تلتزم بأي أسرار أو مفاتيح.

---

## 5. إدارة الترحيلات وتحديث الفروع

1. **تحديث فرع العمل من `main`:**
   ```powershell
   git fetch origin
   git merge origin/main
   ```
2. **الحفاظ على السلسلة الخطية لترحيلات Alembic (`001 → 017`):**
   - يُحظر إنشاء أي ترحيل جديد (`007+`) أو تعديل ترحيل قائم دون تصميم وموافقة معمارية صريحة.
   - **يُحظر تشغيل `alembic merge heads` تلقائياً أو دون مبرر معماري وموافقة صريحة**؛ عند وجود ترحيلين متنافسين، يُنسَّق تسلسلهما خطياً عبر المراجعة المعمارية.
   - يجب أن يمر أي ترحيل معتمد عبر `ordura_migrator` (`ALEMBIC_DATABASE_URL`) مع `downgrade()` مختبَرة ومغلقة الفشل.

---

## 6. العمل المشترك مع وكلاء الذكاء الاصطناعي، مرجعية التوثيق، ومعيار التسمية

- **المرجع الإلزامي لقواعد التوثيق والعمل المتوازي:** القواعد التفصيلية الخاصة بالحالة المدمجة فقط (`Merged-Only Status`)، ومصدر الحقيقة الواحد (`PROJECT_STATUS.md` كـ `SSOT`)، ومنع تثبيت `Floating SHAs`، وحدود العمل المتوازي، وعدم افتراض تفويض التنفيذ، موثّقة إلزامياً في [`AGENTS.md`](../../AGENTS.md) (القسم `11: Documentation SSOT, Merged-Only Status & Parallel Work Boundaries`). يوضّح هذا الملف تطبيق تلك القواعد على تعاون الفريق ومسار العمل دون نسخها، وعند وجود أي تعارض في شرح القواعد يُرجَع إلى [`AGENTS.md`](../../AGENTS.md) بوصفه المرجع الإلزامي الحاكم.
- يلتزم أي وكيل ذكاء اصطناعي بالتوجيهات الكاملة في [`AGENTS.md`](../../AGENTS.md) وقراءة [`docs/project/PROJECT_STATUS.md`](./PROJECT_STATUS.md) قبل التنفيذ.
- يلتزم جميع المساهمين والوكلاء بمعيار تسمية الملفات والمجلدات الموحّد في [`docs/standards/naming_conventions.md`](../standards/naming_conventions.md) (`lowercase_snake_case` للجديد مع احترام الاستثناءات وحماية الملفات القائمة والمجمدة).
